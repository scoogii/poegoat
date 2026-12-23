"""Local bridge inside the running PoeGoat: lets poegoat-mcp.exe (and so the Claude app) call PoeGoat's tools.

Listens on 127.0.0.1 only, on a random port, and every request must carry a random token. Both are written to
``<data dir>/mcp-bridge.json``, which only this Windows user can read. The tools are the same read-only ones
Ask Claude uses: nothing here buys, travels, changes settings or touches the game client.
"""
from __future__ import annotations

import hmac
import json
import os
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional

from .. import __version__, applog

BRIDGE_FILE = "mcp-bridge.json"
MAX_BODY = 2 * 1024 * 1024

INSTRUCTIONS = """\
PoeGoat is the user's Path of Exile 2 companion app, running on their PC. Its tools read their current \
character (gear on both weapon sets, skills, passive tree, stats), run Path of Building for exact DPS/EHP \
changes, price-check items, search the official trade site through the user's own signed-in session, and \
simulate passive respecs. Call get_poegoat_context first in a conversation about their character: it gives \
their build summary, league and how to use the tools well.
Rules: PoeGoat never buys anything and never controls the game. To buy, give the user the trade link; travelling \
to the seller's hideout is their click. Trade searches share the trade site's rate limit, so search with intent. \
Never write a Path of Building code into a tool argument: use "me", "ref:<name>", "snapshot:<id>" or "paste:<id>"."""

CONTEXT_TOOL = {
    "name": "get_poegoat_context",
    "description": "Start here for questions about the user's PoE2 character. Returns their build summary "
                   "(class, ascendancy, level, main skills, key stats, weak spots), the league, today's date, and "
                   "guidance on using PoeGoat's other tools.",
    "input_schema": {"type": "object", "properties": {}},
}


def bridge_path(data_dir: Path) -> Path:
    return Path(data_dir) / BRIDGE_FILE


class Bridge:
    def __init__(self, ctx: Any, data_dir: Path, runner: Any = None):
        self.ctx = ctx
        self.path = bridge_path(data_dir)
        self.token = secrets.token_urlsafe(32)
        self._runner = runner
        self._server: Optional[ThreadingHTTPServer] = None
        self._lock = threading.Lock()          # one tool at a time: PoB and the trade limiter aren't re-entrant
        self.calls = 0
        self.last_call: Optional[str] = None

    # ------------------------------------------------------------------ tools
    def runner(self):
        if self._runner is None:
            from ..assistant.tools import ToolRunner
            self._runner = ToolRunner(self.ctx)
        return self._runner

    def tools(self) -> List[Dict[str, Any]]:
        from ..assistant.tools import TOOL_DEFS
        return [CONTEXT_TOOL] + [{"name": t["name"], "description": t["description"],
                                  "input_schema": t["input_schema"]} for t in TOOL_DEFS]

    def context_text(self) -> str:
        from ..assistant import chat
        import datetime as _dt
        s = self.ctx.storage.get_settings()
        return chat.SYSTEM_TEMPLATE.format(today=_dt.date.today().isoformat(), league=s.get("league"),
                                           max_searches=chat.MAX_SEARCHES, profile=chat.profile_summary(self.ctx.trade))

    def call(self, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            self.calls += 1
            self.last_call = name
            applog.log.info("Claude app connector: %s", name)
            if name == CONTEXT_TOOL["name"]:
                return {"text": self.context_text(), "is_error": False}
            runner = self.runner()
            if hasattr(runner, "begin_question"):
                runner.begin_question()
            text, is_error, _card = runner.run(name, args or {})
            return {"text": text, "is_error": bool(is_error)}

    # ------------------------------------------------------------------ server
    def start(self, port: int = 0) -> int:
        bridge = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):          # quiet: the app log gets one line per tool call instead
                pass

            def _send(self, code: int, obj: Any) -> None:
                body = json.dumps(obj, default=str, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                tok = self.headers.get("X-PoeGoat-Token", "")
                if not hmac.compare_digest(tok, bridge.token):
                    return self._send(403, {"error": "bad token"})
                if self.headers.get("Origin"):        # browsers send Origin; poegoat-mcp.exe doesn't
                    return self._send(403, {"error": "browser requests are not allowed"})
                n = int(self.headers.get("Content-Length") or 0)
                if n > MAX_BODY:
                    return self._send(413, {"error": "request too large"})
                try:
                    req = json.loads(self.rfile.read(n) or b"{}")
                except ValueError:
                    return self._send(400, {"error": "bad json"})
                try:
                    if self.path == "/tools/list":
                        return self._send(200, {"tools": bridge.tools(), "instructions": INSTRUCTIONS,
                                                "version": __version__})
                    if self.path == "/tools/call":
                        return self._send(200, bridge.call(str(req.get("name") or ""), req.get("arguments") or {}))
                    return self._send(404, {"error": "unknown path"})
                except Exception as e:       # report, keep serving
                    applog.log.warning("Claude app connector error: %s", e)
                    return self._send(500, {"error": f"{e.__class__.__name__}: {e}"})

            def do_GET(self):
                return self._send(405, {"error": "POST only"})

        self._server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self._server.daemon_threads = True
        threading.Thread(target=self._server.serve_forever, name="mcp-bridge", daemon=True).start()
        real_port = self._server.server_address[1]
        self._write_file(real_port)
        applog.log.info("Claude app connector bridge on 127.0.0.1:%s", real_port)
        return real_port

    def _write_file(self, port: int) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"port": port, "token": self.token, "pid": os.getpid(), "version": __version__}),
                       encoding="utf-8")
        os.replace(tmp, self.path)
        try:     # tool list for poegoat-mcp.exe to show while PoeGoat is closed
            cache = self.path.with_name("mcp-tools.json")
            cache.write_text(json.dumps({"tools": self.tools(), "instructions": INSTRUCTIONS, "version": __version__}),
                             encoding="utf-8")
        except Exception as e:
            applog.log.warning("couldn't write the connector tool list: %s", e)

    def stop(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if data.get("token") == self.token:      # don't delete a newer instance's file
                self.path.unlink()
        except (OSError, ValueError):
            pass

    def status(self) -> Dict[str, Any]:
        return {"running": self._server is not None, "calls": self.calls, "last_call": self.last_call}
