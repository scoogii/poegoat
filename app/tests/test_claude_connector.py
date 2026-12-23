"""Claude desktop app connector (v0.5.0): bridge, stdio MCP server, and the Claude app config writer."""
import io
import json
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

import helpers  # noqa: F401
from tradefinder_app.mcp import desktop_config
from tradefinder_app.mcp.bridge import Bridge
from tradefinder_app.mcp.stdio_server import BridgeClient, Server, serve
from test_character_api import build_demo_context


def rpc(lines):
    out = io.StringIO()
    return out, "\n".join(json.dumps(x) for x in lines) + "\n"


class BridgeAndServer(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.ctx = build_demo_context(self.tmp / "app")
        self.bridge = Bridge(self.ctx, self.tmp)
        self.port = self.bridge.start()

    def tearDown(self):
        self.bridge.stop()
        self.ctx.close()

    def post(self, path, body, token=None, headers=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=json.dumps(body).encode(),
                                     method="POST", headers={"X-PoeGoat-Token": token or self.bridge.token,
                                                             **(headers or {})})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=60) as r:
            return json.loads(r.read())

    def test_bridge_file_and_security(self):
        info = json.loads((self.tmp / "mcp-bridge.json").read_text())
        self.assertEqual(info["port"], self.port)
        self.assertTrue((self.tmp / "mcp-tools.json").is_file())
        with self.assertRaises(urllib.error.HTTPError) as e:
            self.post("/tools/list", {}, token="wrong")
        self.assertEqual(e.exception.code, 403)
        with self.assertRaises(urllib.error.HTTPError) as e:     # a web page can't call it even with the token
            self.post("/tools/list", {}, headers={"Origin": "https://evil.example"})
        self.assertEqual(e.exception.code, 403)

    def test_end_to_end_over_stdio(self):
        srv_in = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "get_poegoat_context", "arguments": {}}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "get_build_summary", "arguments": {}}},
            {"jsonrpc": "2.0", "id": 5, "method": "nope"},
        ]
        out, inp = rpc(srv_in)
        serve(io.StringIO(inp), out, BridgeClient(self.tmp, launcher=lambda: False))
        replies = {r["id"]: r for r in map(json.loads, out.getvalue().splitlines())}
        self.assertEqual(sorted(replies), [1, 2, 3, 4, 5])        # no reply to the notification
        init = replies[1]["result"]
        self.assertEqual(init["protocolVersion"], "2025-06-18")
        self.assertEqual(init["serverInfo"]["name"], "poegoat")
        self.assertIn("never buys", init["instructions"])
        names = [t["name"] for t in replies[2]["result"]["tools"]]
        self.assertEqual(names[0], "get_poegoat_context")
        for n in ("get_build_summary", "pob_compare_item", "search_trade", "price_check", "diff_builds"):
            self.assertIn(n, names)
        self.assertTrue(all("inputSchema" in t for t in replies[2]["result"]["tools"]))
        ctxt = replies[3]["result"]["content"][0]["text"]
        self.assertIn("PoE2", ctxt.replace("Path of Exile 2", "PoE2"))
        self.assertFalse(replies[4]["result"]["isError"])
        self.assertIn("level", replies[4]["result"]["content"][0]["text"].lower())
        self.assertEqual(replies[5]["error"]["code"], -32601)
        self.assertEqual(self.bridge.status()["calls"], 2)

    def test_tools_list_uses_cache_when_poegoat_is_closed(self):
        self.bridge.stop()
        self.assertFalse((self.tmp / "mcp-bridge.json").exists())
        srv = Server(BridgeClient(self.tmp, launcher=lambda: False))
        names = [t["name"] for t in srv.dispatch("tools/list", {})["tools"]]
        self.assertIn("search_trade", names)                     # from mcp-tools.json
        r = srv.dispatch("tools/call", {"name": "get_build_summary", "arguments": {}})
        self.assertTrue(r["isError"]); self.assertIn("isn't running", r["content"][0]["text"])

    def test_never_opened(self):
        srv = Server(BridgeClient(Path(tempfile.mkdtemp()), launcher=lambda: False))
        self.assertEqual([t["name"] for t in srv.dispatch("tools/list", {})["tools"]], ["get_poegoat_context"])
        self.assertEqual(srv.dispatch("initialize", {"protocolVersion": "1999-01-01"})["protocolVersion"], "2025-06-18")


class DesktopConfig(unittest.TestCase):
    def test_add_keeps_other_settings_and_remove(self):
        d = Path(tempfile.mkdtemp()) / "Claude"
        d.mkdir()
        cfg = d / "claude_desktop_config.json"
        cfg.write_text(json.dumps({"mcpServers": {"other": {"command": "x"}}, "globalShortcut": "Ctrl+Space"}))
        st = desktop_config.add([cfg])
        data = json.loads(cfg.read_text())
        self.assertEqual(data["mcpServers"]["other"], {"command": "x"})
        self.assertEqual(data["globalShortcut"], "Ctrl+Space")
        self.assertIn("mcp_main.py", " ".join(data["mcpServers"]["poegoat"]["args"]))
        self.assertTrue(st["added"] and st["current"])
        self.assertTrue((d / "claude_desktop_config.json.poegoat-backup").is_file())
        st = desktop_config.remove([cfg])
        self.assertNotIn("poegoat", json.loads(cfg.read_text())["mcpServers"])
        self.assertFalse(st["added"])

    def test_new_file_and_broken_file(self):
        d = Path(tempfile.mkdtemp()) / "Claude"
        d.mkdir()
        cfg = d / "claude_desktop_config.json"
        desktop_config.add([cfg])
        self.assertIn("poegoat", json.loads(cfg.read_text())["mcpServers"])
        cfg.write_text("{ not json")
        with self.assertRaises(ValueError):
            desktop_config.add([cfg])
        self.assertEqual(cfg.read_text(), "{ not json")           # never overwrite a file we can't read
        self.assertIn("error", desktop_config.status([cfg])["configs"][0])

    def test_no_claude_app(self):
        with self.assertRaises(RuntimeError):
            desktop_config.add([])
        self.assertFalse(desktop_config.status([])["claude_found"])


if __name__ == "__main__":
    unittest.main()
