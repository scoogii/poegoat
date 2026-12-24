"""PoeGoat in the Claude desktop app (v0.7.0), and searching for a character that isn't loaded."""
import io
import json
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401
from tradefinder_app.assistant.tools import build_request
from tradefinder_app.mcp import connector, desktop_config
from tradefinder_app.mcp.stdio_server import BridgeClient, serve
from tradefinder_app.trade.query import SearchRequest, build_query
from tradefinder_app.trade.stats import resolve_stat
from tradefinder_app.ui.api import Api
from tradefinder_app.ui.demo_server import build_demo_context


def talk(client, *reqs):
    out = io.StringIO()
    serve(io.StringIO("\n".join(json.dumps({"jsonrpc": "2.0", "id": i, "method": m, "params": p})
                                for i, (m, p) in enumerate(reqs))), out, client)
    return [json.loads(x)["result"] for x in out.getvalue().splitlines()]


def call(name, **args):
    return "tools/call", {"name": name, "arguments": args}


class Connector(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.ctx = build_demo_context(self.tmp / "app", claude=False)
        self.ctx.trade.transport._429, self.ctx.trade.transport.latency = False, 0
        self.data = self.ctx.connector.data_dir
        self.cfg = self.tmp / "Claude" / desktop_config.CONFIG_NAME
        self.cfg.parent.mkdir()
        self.cfg.write_text(json.dumps({"mcpServers": {"other": {"command": "x"}}, "keep": 1}))
        p = mock.patch.object(desktop_config, "config_files", lambda: [self.cfg])
        p.start(); self.addCleanup(p.stop); self.addCleanup(self.ctx.close)
        self.api = Api(self.ctx)

    def turn(self, on):
        r = self.api.call("connector_set", {"on": on})
        self.assertTrue(r["ok"], r)
        return r["data"]

    def test_off_by_default(self):
        self.ctx.connector.start_if_enabled()
        self.assertFalse((self.data / "mcp-desktop.json").exists())
        st = self.api.call("connector_status", {})["data"]
        self.assertFalse(st["enabled"] or st["running"] or st["added"])

    def test_turn_on_use_and_off(self):
        st = self.turn(True)
        self.assertTrue(st["enabled"] and st["running"] and st["current"])
        d = json.loads(self.cfg.read_text())
        self.assertEqual((d["keep"], d["mcpServers"]["other"]), (1, {"command": "x"}))
        self.assertEqual(d["mcpServers"]["poegoat"]["args"][-1], "--desktop")
        client = BridgeClient(self.data, desktop=True)
        init, tools, ctx, found = talk(client, ("initialize", {}), ("tools/list", {}), call("get_poegoat_context"),
                                       call("search_trade", slot="ring", sort="cheapest", for_other_character=True))
        self.assertEqual(init["serverInfo"]["name"], "poegoat")
        self.assertEqual(tools["tools"][0]["name"], "get_poegoat_context")
        self.assertIn("for_other_character", ctx["content"][0]["text"])
        self.assertFalse(found["isError"], found)
        rows = json.loads(found["content"][0]["text"])["results"]
        self.assertTrue(rows)
        self.assertTrue(all(r["score"] is None and r["price"] and r["mods"] for r in rows))
        st = self.turn(False)
        self.assertFalse(st["enabled"] or st["running"] or st["added"])
        self.assertEqual(json.loads(self.cfg.read_text()), {"mcpServers": {"other": {"command": "x"}}, "keep": 1})
        self.assertFalse((self.data / "mcp-desktop.json").exists())

    def test_starts_with_poegoat_once_enabled(self):
        self.turn(True)
        self.ctx.connector.shutdown()                       # PoeGoat closes and opens again
        client = BridgeClient(self.data, desktop=True)
        tools, r = talk(client, ("tools/list", {}), call("get_build_summary"))
        self.assertIn("search_trade", [t["name"] for t in tools["tools"]])   # listed even while PoeGoat is closed
        self.assertTrue(r["isError"]); self.assertIn("open PoeGoat", r["content"][0]["text"])
        self.ctx.connector.start_if_enabled()
        self.assertFalse(talk(client, call("get_poegoat_context"))[0]["isError"])

    def test_stop_in_poegoats_chat_does_not_cancel_the_claude_app(self):
        self.turn(True)
        self.ctx.claude._cancel.set()
        r = talk(BridgeClient(self.data, desktop=True),
                 *[call("search_trade", slot="ring", sort="cheapest")] * 6)      # and no per-question budget
        self.assertFalse(any(x["isError"] for x in r), r)

    def test_refuses_strangers(self):
        self.turn(True)
        info = json.loads((self.data / "mcp-desktop.json").read_text())
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        for h in ({"X-PoeGoat-Token": "wrong"}, {"X-PoeGoat-Token": info["token"], "Origin": "https://evil.example"}):
            with self.assertRaises(urllib.error.HTTPError) as e:
                opener.open(urllib.request.Request(f"http://127.0.0.1:{info['port']}/tools/list", data=b"{}",
                                                   headers=h), timeout=10)
            self.assertEqual(e.exception.code, 403)
            e.exception.close()

    def test_unreadable_claude_settings_are_never_overwritten(self):
        self.cfg.write_text("{ not json")
        self.assertFalse(self.api.call("connector_set", {"on": True})["ok"])
        self.assertEqual(self.cfg.read_text(), "{ not json")
        self.assertFalse(self.ctx.storage.get_settings()[connector.SETTING])

    def test_no_claude_app(self):
        with mock.patch.object(desktop_config, "config_files", lambda: []):
            r = self.api.call("connector_set", {"on": True})
        self.assertFalse(r["ok"]); self.assertIn("claude.ai/download", json.dumps(r))


class OtherCharacter(unittest.TestCase):
    def q(self, **k):
        return build_query(SearchRequest.from_dict(build_request(k)))

    def test_dagger_query(self):
        q = self.q(slot="dagger", stats={"added physical": 6, "melee levels": 1}, max_req_level=16, min_pdps=35,
                   for_other_character=True, max_price_ex=10)
        f = q["query"]["filters"]
        self.assertEqual(f["type_filters"]["filters"]["category"]["option"], "weapon.dagger")
        self.assertEqual(f["req_filters"]["filters"]["lvl"], {"max": 16})
        self.assertEqual(f["equipment_filters"]["filters"]["pdps"], {"min": 35})
        self.assertEqual([x["id"] for x in q["query"]["stats"][0]["filters"]],
                         ["explicit.stat_1940865751", "explicit.stat_9187492"])      # the local mod on a weapon
        self.assertEqual(q["sort"], {"price": "asc"})
        self.assertEqual(self.q(slot="trap")["query"]["filters"]["type_filters"]["filters"]["category"]["option"],
                         "weapon.trap")

    def test_rings_use_the_to_attacks_mod(self):
        self.assertEqual(resolve_stat("added_phys_attacks", "ring"), "added_phys_attacks")
        q = self.q(slot="ring", stats={"added_phys_attacks": 2}, sort="cheapest")
        self.assertEqual(q["query"]["stats"][0]["filters"][0]["id"], "explicit.stat_3032590688")

    def test_loaded_build_is_left_out(self):
        ctx = build_demo_context(Path(tempfile.mkdtemp()), claude=False)
        self.addCleanup(ctx.close)
        ctx.trade.transport._429, ctx.trade.transport.latency = False, 0
        t = ctx.trade
        t.run_search({"slot": "belt", "stats": []})
        before = t.settings()["last_request"]
        req = build_request({"slot": "ring", "for_other_character": True, "target_slot": "Ring 2", "keep_res_capped": True})
        r = t.run_search(req)
        self.assertTrue(r["rows"]); self.assertEqual(r["caps_added"], [])
        self.assertTrue(all(x["score"] is None and x["replaces"] is None for x in r["rows"]))
        self.assertEqual(t.settings()["last_request"], before)
        w = t.run_search(build_request({"slot": "ring", "for_other_character": True, "weights": {"life": 2}}))
        self.assertEqual([x["key"] for x in w["weights"]["weights"]], ["life"])     # only the weights that were given


if __name__ == "__main__":
    unittest.main()
