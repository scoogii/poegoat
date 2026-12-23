"""Ask Claude on the user's own Claude plan, through Claude Code (v0.6.0).

PoeGoat starts the user's own, unmodified ``claude`` program for each question (``claude -p``, stream-json on
stdin/stdout) and shows what it prints. The user installs Claude Code and signs in to it themselves, in Claude
Code's own window: PoeGoat never sees, stores, asks for or forwards a login or token. It only asks
``claude auth status`` whether someone is signed in.

What the process may do is locked down with flags: no shell, no file tools, no settings, hooks, plugins or other
MCP servers from the user's setup. It gets web search, reading web pages, and PoeGoat's own read-only tools
(through poegoat-mcp.exe and the local bridge, see tradefinder_app/mcp).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional

from .. import applog
from .claude_api import ClaudeApiError

MODELS = [
    {"id": "sonnet", "label": "Claude Sonnet (latest)", "note": "recommended"},
    {"id": "opus", "label": "Claude Opus (latest)", "note": "most capable, uses your plan limits faster"},
    {"id": "haiku", "label": "Claude Haiku (latest)", "note": "fastest, uses the least"},
]
MODEL_IDS = {m["id"] for m in MODELS}
DEFAULT_MODEL = "sonnet"
WEB_TOOLS = "WebSearch,WebFetch"
SERVER = "poegoat"
TOOL_PREFIX = f"mcp__{SERVER}__"
INSTALL_CMD = "irm https://claude.ai/install.ps1 | iex"
MIN_VERSION = (2, 1, 259)              # --permission-prompts none, --system-prompt-snapshot off
UUID = re.compile(r"^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$")
MAX_TURNS = 40                         # tool rounds per question: a backstop against a runaway loop
CREATE_NO_WINDOW, CREATE_NEW_CONSOLE = 0x08000000, 0x00000010

# Would switch Claude Code from the signed-in plan to an API key or another provider (and bill for it), or leak
# the settings of a Claude Code session PoeGoat happens to be started from.
_ENV_DROP = re.compile(r"^(ANTHROPIC_|CLAUDE_CODE_|CLAUDECODE$|CLAUDE_AGENT_)", re.I)


def clean_env(extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    env = {k: v for k, v in os.environ.items()
           if not _ENV_DROP.match(k) or k.upper() == "CLAUDE_CODE_GIT_BASH_PATH"}
    env["MCP_TIMEOUT"] = "30000"             # poegoat-mcp.exe start (a cold start can be scanned by Defender)
    env["MCP_TOOL_TIMEOUT"] = "600000"       # Path of Building and rate-limited searches can take a while
    env.update(extra or {})
    return env


def find_claude() -> Optional[str]:
    """The installed Claude Code. The known folders come first: right after installing, PoeGoat's PATH is old."""
    home = Path.home()
    names = [home / ".local" / "bin" / ("claude.exe" if os.name == "nt" else "claude")]
    if os.name == "nt":
        local, roaming = os.environ.get("LOCALAPPDATA"), os.environ.get("APPDATA")
        if local:
            names.append(Path(local) / "Microsoft" / "WinGet" / "Links" / "claude.exe")
        if roaming:
            names.append(Path(roaming) / "npm" / "node_modules" / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe")
    for p in names:
        if p.is_file():
            return str(p)
    found = shutil.which("claude")
    # Only a real program: a .cmd/.bat shim would put our arguments through cmd.exe's quoting.
    if found and os.name == "nt" and not found.lower().endswith(".exe"):
        return None
    return found


def parse_version(text: str) -> Optional[tuple]:
    m = re.match(r"\s*(\d+)\.(\d+)\.(\d+)", text or "")
    return tuple(int(x) for x in m.groups()) if m else None


class ClaudeCode:
    def __init__(self, work_dir: Path, finder: Callable[[], Optional[str]] = find_claude,
                 env_extra: Optional[Dict[str, str]] = None):
        self.work_dir = Path(work_dir)          # fixed: Claude Code files its saved sessions by folder
        self.finder = finder
        self.env_extra = env_extra or {}
        self._proc: Optional[subprocess.Popen] = None
        self._lock = threading.Lock()
        self._status: Optional[Dict[str, Any]] = None
        self._status_at = 0.0
        self._logged = ""

    # ------------------------------------------------------------------ status
    def _capture(self, args: List[str], timeout: float = 30) -> subprocess.CompletedProcess:
        self.work_dir.mkdir(parents=True, exist_ok=True)
        return subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=timeout, env=clean_env(self.env_extra), cwd=str(self.work_dir),
                              stdin=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0)

    def status(self, refresh: bool = False) -> Dict[str, Any]:
        """{installed, version, outdated, logged_in, ready, plan, email, problem}. Cached for a minute."""
        if self._status and not refresh and time.monotonic() - self._status_at < 60:
            return dict(self._status)
        st: Dict[str, Any] = {"installed": False, "version": None, "outdated": False, "logged_in": False,
                              "ready": False, "plan": None, "email": None, "problem": None, "config_dir": None}
        exe = self.finder()
        if exe:
            st["installed"] = True
            try:
                v = parse_version(self._capture([exe, "--version"]).stdout)
                st["version"] = ".".join(map(str, v)) if v else None
                st["outdated"] = bool(v and v < MIN_VERSION)
                a = json.loads(self._capture([exe, "auth", "status"]).stdout or "{}")
                method = a.get("authMethod")
                st["logged_in"] = bool(a.get("loggedIn"))
                st["email"], st["plan"] = a.get("email"), a.get("subscriptionType")
                st["config_dir"] = a.get("configDirectory")
                if st["logged_in"] and method not in ("claude.ai", "oauth_token"):
                    st["logged_in"] = False
                    st["problem"] = ("Claude Code is set up with an API key or another provider, not a Claude plan. "
                                     "Sign in to it with your Claude account.")
                if st["outdated"]:
                    st["problem"] = f"Claude Code {st['version']} is too old for PoeGoat. Run: claude update"
            except (OSError, ValueError, subprocess.SubprocessError) as e:
                st["problem"] = f"Claude Code didn't answer ({e.__class__.__name__}). Try Check again."
        line = f"installed={st['installed']} version={st['version']} logged_in={st['logged_in']} problem={st['problem']}"
        if line != self._logged:
            self._logged = line
            applog.log.info("Claude Code status: %s", line)
        st["ready"] = bool(st["installed"] and st["logged_in"] and not st["outdated"])
        self._status, self._status_at = st, time.monotonic()
        return dict(st)

    def open_sign_in(self) -> None:
        """Open Claude Code's own sign-in in its own window. The user does the rest there and in their browser."""
        exe = self.finder()
        if not exe:
            raise ClaudeApiError("not_installed", "Claude Code isn't installed yet.")
        if os.name != "nt":
            raise ClaudeApiError("unsupported", "Run 'claude auth login' in a terminal.")
        subprocess.Popen([exe, "auth", "login"], env=clean_env(self.env_extra), cwd=str(Path.home()),
                         creationflags=CREATE_NEW_CONSOLE)
        self._status = None

    # ------------------------------------------------------------------ one question
    def command(self, exe: str, model: str, system_file: Path, mcp_file: Path, session: Optional[str],
                save: bool) -> List[str]:
        cmd = [exe, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
               "--include-partial-messages", "--model", model if model in MODEL_IDS else DEFAULT_MODEL,
               "--system-prompt-file", str(system_file), "--system-prompt-snapshot", "off",
               "--mcp-config", str(mcp_file), "--strict-mcp-config",
               "--tools", WEB_TOOLS, "--allowedTools", f"mcp__{SERVER},{WEB_TOOLS}",
               "--permission-mode", "default", "--permission-prompts", "none",
               "--setting-sources", "", "--disable-slash-commands", "--no-chrome",
               "--max-turns", str(MAX_TURNS)]
        if not save:
            cmd.append("--no-session-persistence")
        elif session and UUID.match(session):
            cmd += ["--resume", session]
        return cmd

    def stream(self, content: Any, system: str, mcp_server: Dict[str, Any], model: str,
               session: Optional[str] = None, save: bool = True,
               cancel: Optional[threading.Event] = None) -> Iterator[Dict[str, Any]]:
        """Ask one question; yields Claude Code's stream-json events. Raises ClaudeApiError("stopped") on cancel."""
        exe = self.finder()
        if not exe:
            raise ClaudeApiError("not_installed", "Claude Code isn't installed. Set it up in Settings → Ask Claude.")
        self.work_dir.mkdir(parents=True, exist_ok=True)
        sysf, mcpf = self.work_dir / "system-prompt.txt", self.work_dir / "mcp.json"
        sysf.write_text(system, encoding="utf-8")
        mcpf.write_text(json.dumps({"mcpServers": {SERVER: mcp_server}}), encoding="utf-8")
        cancel = cancel or threading.Event()
        try:
            proc = subprocess.Popen(self.command(exe, model, sysf, mcpf, session, save), stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=str(self.work_dir),
                                    env=clean_env(self.env_extra), text=True, encoding="utf-8", errors="replace",
                                    creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0)
        except OSError as e:
            raise ClaudeApiError("not_installed", f"Couldn't start Claude Code ({e.__class__.__name__}).")
        with self._lock:
            self._proc = proc
        err: List[str] = []
        threading.Thread(target=lambda: err.extend(proc.stderr), daemon=True).start()

        def watch():
            while proc.poll() is None:
                if cancel.wait(0.2):
                    kill_tree(proc)
                    return
        threading.Thread(target=watch, daemon=True).start()
        got_result = False
        try:
            try:
                proc.stdin.write(json.dumps({"type": "user", "message": {"role": "user", "content": content}}) + "\n")
                proc.stdin.close()
            except OSError:
                pass                                        # it exited at once: stderr says why
            for line in proc.stdout:
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if isinstance(ev, dict):
                    got_result = got_result or ev.get("type") == "result"
                    yield ev
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            pass
        finally:
            kill_tree(proc)
            with self._lock:
                self._proc = None
        if cancel.is_set():
            raise ClaudeApiError("stopped", "Stopped.")
        if not got_result:
            time.sleep(0.1)
            why = " ".join("".join(err).split())[-300:]
            applog.log.warning("Claude Code exited with %s: %s", proc.returncode, why)
            raise ClaudeApiError("claude_code", "Claude Code stopped before answering"
                                 + (f": {why}" if why else ". Try again."))

    def kill(self) -> None:
        """PoeGoat is closing: don't leave a question running."""
        with self._lock:
            p = self._proc
        if p:
            kill_tree(p)

    # ------------------------------------------------------------------ saved sessions
    def forget(self, session: Optional[str]) -> None:
        """Delete Claude Code's own copy of a chat when the user deletes the chat in PoeGoat."""
        if not session or not UUID.match(session):
            return
        base = (self._status or {}).get("config_dir") or self.env_extra.get("CLAUDE_CONFIG_DIR") \
            or os.environ.get("CLAUDE_CONFIG_DIR") or str(Path.home() / ".claude")
        try:
            for p in (Path(base) / "projects").glob(f"*/{session}*"):
                if p.name == f"{session}.jsonl" and p.is_file():
                    p.unlink()
                elif p.name == session and p.is_dir():
                    shutil.rmtree(p, ignore_errors=True)
        except OSError as e:
            applog.log.warning("Couldn't delete Claude Code's copy of a chat: %s", e.__class__.__name__)


def kill_tree(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        if os.name == "nt":          # claude.exe and the poegoat-mcp.exe it started
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, timeout=10,
                           creationflags=CREATE_NO_WINDOW)
        else:
            proc.terminate()
            proc.wait(timeout=5)
    except (OSError, subprocess.SubprocessError):
        pass
    if proc.poll() is None:
        try:
            proc.kill()
        except OSError:
            pass


def server_command(data_dir: Path) -> Optional[Dict[str, Any]]:
    """How Claude Code starts PoeGoat's tool server: poegoat-mcp.exe next to PoeGoat.exe, or the source file."""
    env = {"TRADEFINDER_DATA": str(data_dir)}
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable).with_name("poegoat-mcp.exe" if os.name == "nt" else "poegoat-mcp")
        return {"type": "stdio", "command": str(exe), "args": [], "env": env} if exe.is_file() else None
    main = Path(__file__).resolve().parents[2] / "mcp_main.py"
    return {"type": "stdio", "command": sys.executable, "args": [str(main)], "env": env}


def explain_error(text: str) -> ClaudeApiError:
    """Claude Code's own error line -> a kind the page knows, with a next step."""
    t = " ".join(str(text or "").split())[:400]
    low = t.lower()
    if any(x in low for x in ("not logged in", "/login", "authentication", "oauth token", "invalid api key", "401")):
        return ClaudeApiError("signin", "Claude Code isn't signed in any more. Sign in again in Settings → Ask Claude.")
    if "max turns" in low or "maximum number of turns" in low or "max_turns" in low:
        return ClaudeApiError("claude_code", f"Claude used {MAX_TURNS} rounds of tools without finishing. Ask it to "
                                             "continue, or ask something narrower.")
    if "limit" in low and any(x in low for x in ("usage", "hit your", "reached", "session", "weekly", "reset")):
        return ClaudeApiError("plan_limit", f"Your Claude plan's usage limit is reached. {t}")
    return ClaudeApiError("claude_code", t or "Claude Code reported an error. Try again.")
