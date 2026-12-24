"""Local bridge inside the running PoeGoat: lets poegoat-mcp.exe call PoeGoat's tools.

Two can run, each with its own file: Ask Claude on a Claude plan (mcp-bridge.json, started with the first question)
and the Claude desktop app connector (mcp-desktop.json, only while it's turned on in Settings). Each listens on 127.0.0.1 only, on a random port, and every
request must carry a random token. Both are written to that file in the user's own profile.
The tools are Ask Claude's read-only ones: nothing here buys, travels, changes settings or touches the game client.
"""
from __future__ import annotations

import hmac
import json
import os
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from .. import __version__, applog

BRIDGE_FILE = "mcp-bridge.json"
DESKTOP_FILE = "mcp-desktop.json"
MAX_BODY = 2 * 1024 * 1024


class Bridge:
    """`tools()` lists the tools; `call(name, args)` runs one and returns (text, is_error)."""

    def __init__(self, data_dir: Path, tools: Callable[[], List[Dict[str, Any]]],
                 call: Callable[[str, Dict[str, Any]], Tuple[str, bool]], file: str = BRIDGE_FILE):
        self.path = Path(data_dir) / file
        self.token = secrets.token_urlsafe(32)
        self._tools, self._call = tools, call
        self._server: Optional[ThreadingHTTPServer] = None
        self._lock = threading.Lock()          # one tool at a time: PoB and the trade limiter aren't re-entrant

    def running(self) -> bool:
        return self._server is not None

    def start(self) -> int:
        bridge = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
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
                if not hmac.compare_digest(tok.encode("utf-8", "replace"), bridge.token.encode("ascii")):
                    return self._send(403, {"error": "bad token"})
                if self.headers.get("Origin"):        # browsers send Origin; poegoat-mcp.exe doesn't
                    return self._send(403, {"error": "browser requests are not allowed"})
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                    if not 0 <= n <= MAX_BODY:
                        return self._send(413, {"error": "request too large"})
                    req = json.loads(self.rfile.read(n) or b"{}")
                except ValueError:
                    return self._send(400, {"error": "bad request"})
                try:
                    if self.path == "/tools/list":
                        return self._send(200, {"tools": bridge._tools(), "version": __version__})
                    if self.path == "/tools/call":
                        with bridge._lock:
                            text, is_error = bridge._call(str(req.get("name") or ""), req.get("arguments") or {})
                        return self._send(200, {"text": text, "is_error": bool(is_error)})
                    return self._send(404, {"error": "unknown path"})
                except Exception as e:       # report, keep serving
                    applog.log.warning("Claude tool bridge error: %s", e.__class__.__name__)
                    return self._send(500, {"error": f"{e.__class__.__name__}: {e}"})

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        threading.Thread(target=self._server.serve_forever, name="mcp-bridge", daemon=True).start()
        port = self._server.server_address[1]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.touch(mode=0o600)
        tmp.write_text(json.dumps({"port": port, "token": self.token, "pid": os.getpid()}), encoding="utf-8")
        os.replace(tmp, self.path)
        return port

    def stop(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        try:
            if json.loads(self.path.read_text(encoding="utf-8")).get("token") == self.token:
                self.path.unlink()             # never a newer instance's file
        except (OSError, ValueError):
            pass
