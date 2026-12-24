"""poegoat-mcp.exe: the MCP server for PoeGoat's tools (stdio, newline-delimited JSON-RPC 2.0).

Started by Claude Code for Ask Claude, or with --desktop by the Claude desktop app (mcp/connector.py).

Stateless: every call goes to the running PoeGoat through its local bridge (bridge.py). Standard library only, so
the exe stays small and starts fast. Only protocol messages go to stdout; logging goes to stderr.
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional

from .. import __version__, paths

SUPPORTED_PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
NOT_RUNNING = "PoeGoat isn't running, so its tools aren't available."
NOT_RUNNING_DESKTOP = ("PoeGoat isn't open, or its Claude app connector is off. Ask the user to open PoeGoat (and check "
                       "Settings → Use PoeGoat in the Claude app), then try again.")


def log(msg: str) -> None:
    print(f"[poegoat-mcp] {msg}", file=sys.stderr, flush=True)


class BridgeClient:
    def __init__(self, data_dir: Optional[Path] = None, desktop: bool = False):
        self.data_dir = Path(data_dir) if data_dir else paths.data_dir()
        self.desktop = desktop
        self.file = "mcp-desktop.json" if desktop else "mcp-bridge.json"

    def cached_tools(self) -> Dict[str, Any]:
        """The Claude app often starts before PoeGoat and asks for the tools only once."""
        if not self.desktop:
            return {}
        try:
            return json.loads((self.data_dir / "mcp-tools.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def request(self, path: str, body: Dict[str, Any], timeout: float = 600) -> Optional[Dict[str, Any]]:
        """The bridge's answer, {"error": …}, or None when PoeGoat isn't running."""
        try:
            info = json.loads((self.data_dir / self.file).read_text(encoding="utf-8"))
            req = urllib.request.Request(f"http://127.0.0.1:{int(info['port'])}{path}",
                                         data=json.dumps(body).encode("utf-8"), method="POST",
                                         headers={"Content-Type": "application/json",
                                                  "X-PoeGoat-Token": str(info["token"])})
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))      # never via a proxy
            with opener.open(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            try:
                return {"error": json.loads(e.read().decode("utf-8")).get("error", str(e))}
            except ValueError:
                return {"error": str(e)}
        except (OSError, ValueError, KeyError):
            return None


class _RpcError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code, self.message = code, message


class Server:
    def __init__(self, client: BridgeClient):
        self.client = client

    def handle(self, msg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        mid = msg.get("id")
        if mid is None:                       # notification: no reply
            return None
        try:
            return {"jsonrpc": "2.0", "id": mid, "result": self.dispatch(msg.get("method"), msg.get("params") or {})}
        except _RpcError as e:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": e.code, "message": e.message}}
        except Exception as e:                # never die on one bad request
            log(f"error in {msg.get('method')}: {e!r}")
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": str(e)}}

    def dispatch(self, method: Optional[str], params: Dict[str, Any]) -> Dict[str, Any]:
        if method == "initialize":
            want = params.get("protocolVersion")
            return {"protocolVersion": want if want in SUPPORTED_PROTOCOLS else SUPPORTED_PROTOCOLS[1],
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "poegoat", "title": "PoeGoat", "version": __version__}}
        if method == "ping":
            return {}
        if method == "tools/list":
            raw = self.client.request("/tools/list", {}, timeout=20) or self.client.cached_tools()
            return {"tools": [{"name": t["name"], "description": t["description"], "inputSchema": t["input_schema"]}
                              for t in raw.get("tools", [])]}
        if method == "tools/call":
            r = self.client.request("/tools/call", {"name": params.get("name"),
                                                    "arguments": params.get("arguments") or {}})
            if r is None:
                r = {"text": NOT_RUNNING_DESKTOP if self.client.desktop else NOT_RUNNING, "is_error": True}
            elif "text" not in r:
                r = {"text": f"PoeGoat error: {r.get('error')}", "is_error": True}
            return {"content": [{"type": "text", "text": r["text"]}], "isError": bool(r.get("is_error"))}
        raise _RpcError(-32601, f"method not found: {method}")


def serve(stdin=None, stdout=None, client: Optional[BridgeClient] = None) -> int:
    stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
    srv = Server(client or BridgeClient())
    for line in stdin:
        if not line.strip():
            continue
        try:
            msg = json.loads(line)
            reply = srv.handle(msg) if isinstance(msg, dict) else None
        except ValueError:
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
        if reply is not None:
            stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
            stdout.flush()
    return 0


def main() -> int:
    try:                                       # UTF-8 both ways regardless of the Windows code page
        sys.stdin.reconfigure(encoding="utf-8")
        sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    except (AttributeError, ValueError):
        pass
    return serve(client=BridgeClient(desktop="--desktop" in sys.argv[1:]))
