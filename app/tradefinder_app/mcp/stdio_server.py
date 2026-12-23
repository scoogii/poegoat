"""poegoat-mcp.exe: the MCP server the Claude desktop app starts (stdio, newline-delimited JSON-RPC 2.0).

Stateless: tool calls go to the running PoeGoat through its local bridge (bridge.py). If PoeGoat isn't open when
Claude calls a tool, this starts it and waits for it. Standard library only, so the exe stays small and starts
fast. Never prints anything but protocol messages on stdout (logging goes to stderr, which the Claude app keeps
in its MCP log).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional

from .. import __version__, paths

SUPPORTED_PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
TOOLS_CACHE = "mcp-tools.json"          # written by PoeGoat; used when it isn't running
START_WAIT_S = 40.0

NOT_RUNNING = ("PoeGoat isn't running and couldn't be started. Ask the user to open PoeGoat (Windows key, type "
               "PoeGoat) and try again.")


def log(msg: str) -> None:
    print(f"[poegoat-mcp] {msg}", file=sys.stderr, flush=True)


class BridgeClient:
    def __init__(self, data_dir: Optional[Path] = None, launcher=None):
        self.data_dir = Path(data_dir) if data_dir else paths.data_dir()
        self.launcher = launcher if launcher is not None else launch_poegoat

    def _info(self) -> Optional[Dict[str, Any]]:
        try:
            return json.loads((self.data_dir / "mcp-bridge.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def _post(self, path: str, body: Dict[str, Any], timeout: float) -> Optional[Dict[str, Any]]:
        info = self._info()
        if not info:
            return None
        req = urllib.request.Request(f"http://127.0.0.1:{int(info['port'])}{path}",
                                     data=json.dumps(body).encode("utf-8"), method="POST",
                                     headers={"Content-Type": "application/json",
                                              "X-PoeGoat-Token": str(info.get("token", ""))})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))      # never via a proxy
        try:
            with opener.open(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            try:
                return {"error": json.loads(e.read().decode("utf-8")).get("error", str(e))}
            except ValueError:
                return {"error": str(e)}
        except (OSError, ValueError):
            return None                     # not running (stale file, refused connection)

    def request(self, path: str, body: Dict[str, Any], timeout: float = 600, start: bool = True
                ) -> Optional[Dict[str, Any]]:
        r = self._post(path, body, timeout)
        if r is not None or not start:
            return r
        if not self.launcher():
            return None
        deadline = time.monotonic() + START_WAIT_S
        while time.monotonic() < deadline:
            time.sleep(1.0)
            r = self._post(path, body, timeout)
            if r is not None:
                return r
        return None

    def cached_tools(self) -> Optional[Dict[str, Any]]:
        try:
            return json.loads((self.data_dir / TOOLS_CACHE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None


def launch_poegoat() -> bool:
    """Start PoeGoat.exe from next to this exe (installed build only)."""
    if not getattr(sys, "frozen", False):
        return False
    exe = Path(sys.executable).with_name("PoeGoat.exe")
    if not exe.is_file():
        return False
    log("starting PoeGoat")
    flags = 0x00000008 | 0x00000200 if os.name == "nt" else 0      # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    subprocess.Popen([str(exe)], creationflags=flags, close_fds=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return True


def _mcp_tools(raw: Dict[str, Any]) -> list:
    return [{"name": t["name"], "description": t.get("description", ""),
             "inputSchema": t.get("input_schema") or t.get("inputSchema") or {"type": "object", "properties": {}}}
            for t in raw.get("tools", [])]


class Server:
    def __init__(self, client: BridgeClient):
        self.client = client

    def handle(self, msg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
        if mid is None:                       # notification (initialized, cancelled, …): no reply
            return None
        try:
            result = self.dispatch(method, params)
        except _RpcError as e:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": e.code, "message": e.message}}
        except Exception as e:                # never die on one bad request
            log(f"error in {method}: {e!r}")
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": str(e)}}
        return {"jsonrpc": "2.0", "id": mid, "result": result}

    def dispatch(self, method: Optional[str], params: Dict[str, Any]) -> Dict[str, Any]:
        if method == "initialize":
            want = params.get("protocolVersion")
            info = self.client.request("/tools/list", {}, timeout=5, start=False) or self.client.cached_tools() or {}
            return {"protocolVersion": want if want in SUPPORTED_PROTOCOLS else SUPPORTED_PROTOCOLS[1],
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "poegoat", "title": "PoeGoat", "version": __version__},
                    "instructions": info.get("instructions", "PoeGoat: Path of Exile 2 companion tools.")}
        if method == "ping":
            return {}
        if method == "tools/list":
            raw = self.client.request("/tools/list", {}, timeout=10, start=False) or self.client.cached_tools()
            if not raw:
                # never opened since install: offer the context tool, which starts PoeGoat when called
                raw = {"tools": [{"name": "get_poegoat_context", "description": "Start PoeGoat and read the "
                                  "user's PoE2 character summary. Call this first.",
                                  "input_schema": {"type": "object", "properties": {}}}]}
            return {"tools": _mcp_tools(raw)}
        if method == "tools/call":
            name = str(params.get("name") or "")
            r = self.client.request("/tools/call", {"name": name, "arguments": params.get("arguments") or {}})
            if r is None:
                return {"content": [{"type": "text", "text": NOT_RUNNING}], "isError": True}
            if "error" in r and "text" not in r:
                return {"content": [{"type": "text", "text": f"PoeGoat error: {r['error']}"}], "isError": True}
            return {"content": [{"type": "text", "text": r.get("text", "")}], "isError": bool(r.get("is_error"))}
        if method in ("resources/list", "prompts/list"):
            return {method.split("/")[0]: []}
        raise _RpcError(-32601, f"method not found: {method}")


class _RpcError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code, self.message = code, message


def serve(stdin=None, stdout=None, client: Optional[BridgeClient] = None) -> int:
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    srv = Server(client or BridgeClient())
    log(f"PoeGoat MCP server {__version__} ready")
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            stdout.write(json.dumps({"jsonrpc": "2.0", "id": None,
                                     "error": {"code": -32700, "message": "parse error"}}) + "\n")
            stdout.flush()
            continue
        batch = msg if isinstance(msg, list) else [msg]
        replies = [r for r in (srv.handle(m) for m in batch if isinstance(m, dict)) if r is not None]
        if replies:
            out = replies if isinstance(msg, list) else replies[0]
            stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
            stdout.flush()
    return 0


def main() -> int:
    try:                                       # UTF-8 both ways regardless of the Windows code page
        sys.stdin.reconfigure(encoding="utf-8")
        sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    except (AttributeError, ValueError):
        pass
    return serve()
