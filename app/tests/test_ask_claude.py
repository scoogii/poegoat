"""Ask Claude with a mocked HTTP layer: request shape, tool loop, plan rule, errors, key storage, no key leaks."""
import base64
import json
import logging
import tempfile
import threading
import unittest
import urllib.error
from pathlib import Path

import helpers  # noqa: F401
from tradefinder_app import applog
from tradefinder_app.assistant import claude_api
from tradefinder_app.assistant.chat import MAX_STEPS, ChatSession
from tradefinder_app.assistant.claude_api import ClaudeApiError, ClaudeClient, iter_sse
from tradefinder_app.assistant.keystore import KeyFormatError, KeyStore, MemoryKeyStore, mask, redact
from tradefinder_app.demo.fake_anthropic import FakeAnthropic, demo_conversation, http_error, turn
from tradefinder_app.ui.api import Api
from tradefinder_app.ui.demo_server import build_demo_context

KEY = "sk-ant-api03-TESTKEY-abcdefghijklmnop-1234"


def demo(handler, signed_in=True, key=KEY):
    ctx = build_demo_context(Path(tempfile.mkdtemp(prefix="tf-claude-")), claude=False)
    ctx.trade.transport._429 = False
    ctx.trade.transport.latency = 0
    ctx.shell.signed_out = not signed_in
    fake = FakeAnthropic(handler)
    ctx.keys = MemoryKeyStore(key)
    ctx.claude = ChatSession(ctx, ClaudeClient(ctx.keys.get, opener=fake), ctx.keys.get, run_async=False,
                             today=lambda: "2026-12-21")
    return ctx, fake


def texts(ui):
    return "".join(p.get("text", "") for m in ui if m["role"] == "assistant" for p in m["parts"] if p["type"] == "text")


class RequestShapeTests(unittest.TestCase):
    def test_headers_body_and_system_prompt(self):
        ctx, fake = demo(lambda body, n: turn("Hello!"))
        st = Api(ctx).call("chat_send", {"text": "hi"})
        self.assertTrue(st["ok"], st)
        r = fake.requests[0]
        self.assertEqual(r["url"], "https://api.anthropic.com/v1/messages")
        self.assertEqual(r["method"], "POST")
        self.assertEqual(r["headers"]["x-api-key"], KEY)
        self.assertEqual(r["headers"]["anthropic-version"], "2023-06-01")
        self.assertEqual(r["headers"]["content-type"], "application/json")
        b = r["body"]
        self.assertEqual(b["model"], "claude-sonnet-5-5")
        self.assertTrue(b["stream"])
        self.assertGreater(b["max_tokens"], 1000)
        self.assertEqual(b["messages"], [{"role": "user", "content": "hi"}])
        self.assertEqual({t["name"] for t in b["tools"]},
                         {"get_build_summary", "get_slot_needs", "search_trade", "make_trade_link", "price_check",
                          "simulate_plan", "get_character_detail", "pob_compare_item", "get_tree", "diff_builds",
                      "simulate_respec", "find_path", "suggest_respec", "fix_attributes"})
        for t in b["tools"]:
            self.assertEqual(t["input_schema"]["type"], "object")
        sysp = b["system"]
        for needle in ("PoeGoat", "2026-12-21", "Gemling Legionnaire", "Spirit", "simulate_plan", "MUST",
                       "never do resistance", "Buying is", "Open on trade site", "pob_compare_item",
                       "Never invent, estimate or extrapolate DPS", "get_character_detail", "Weapon 1 Swap",
                       "Weapon set 2: Weapon 1 Swap: Redemption (Trarthan Cannon)", "Gloom Core"):
            self.assertIn(needle.lower(), sysp.lower(), needle)
        self.assertNotIn("tool_choice", b)
        self.assertEqual(texts(ctx.claude.poll()["messages"]), "Hello!")

    def test_model_setting_is_used(self):
        ctx, fake = demo(lambda body, n: turn("ok"))
        api = Api(ctx)
        self.assertTrue(api.call("claude_set_model", {"model": "claude-opus-5-5"})["ok"])
        self.assertFalse(api.call("claude_set_model", {"model": "gpt-9"})["ok"])
        api.call("chat_send", {"text": "x"})
        self.assertEqual(fake.requests[0]["body"]["model"], "claude-opus-5-5")

    def test_key_only_goes_to_anthropic(self):
        c = ClaudeClient(lambda: KEY, opener=lambda req, t: None)
        with self.assertRaises(ClaudeApiError):
            c._request("https://evil.example.com/v1/messages", {})
        self.assertIsNone(claude_api._NoRedirect().redirect_request(None, None, 302, "", {}, "https://x"))

    def test_sse_parser(self):
        raw = b"event: ping\ndata: {\"type\": \"ping\"}\n\n: comment\nevent: x\ndata: {\"a\":\ndata: 1}\n\n"
        self.assertEqual(list(iter_sse(raw.splitlines(keepends=True))), [("ping", {"type": "ping"}), ("x", {"a": 1})])


class ToolLoopTests(unittest.TestCase):
    def test_search_then_simulate_then_answer(self):
        ctx, fake = demo(demo_conversation)
        Api(ctx).call("chat_send", {"text": "Find a ring that fixes my chaos res under 100 ex"})
        reqs = [r["body"] for r in fake.requests]
        self.assertEqual(len(reqs), 3)
        # 2nd request: assistant tool_use sent back unchanged + a matching tool_result
        a, u = reqs[1]["messages"][-2], reqs[1]["messages"][-1]
        self.assertEqual(a["role"], "assistant")
        tu = [b for b in a["content"] if b["type"] == "tool_use"][0]
        self.assertEqual(tu["name"], "search_trade")
        self.assertEqual(tu["input"]["stats"], {"life": 60, "chaos_res": 15})
        self.assertEqual(u["content"][0]["tool_use_id"], tu["id"])
        search = json.loads(u["content"][0]["content"])
        self.assertGreater(search["shown"], 0)
        self.assertTrue(all("score" in r and "listing_id" in r and "open_link" in r for r in search["results"]))
        # 3rd request: the plan was simulated with the listing from the search (expanded server-side)
        plan_res = json.loads(reqs[2]["messages"][-1]["content"][0]["content"])
        self.assertIn("ok", plan_res)
        self.assertIn("light_res", plan_res["sheet"])
        # the final answer quotes the simulator's numbers
        ui = ctx.claude.poll()["messages"]
        final = texts(ui)
        li = plan_res["sheet"]["light_res"]
        self.assertIn(f"lightning **{li['before']}% → {li['after']}%**", final)
        tools = [p for p in ui[-1]["parts"] if p["type"] == "tool"]
        self.assertEqual([t["name"] for t in tools], ["search_trade", "simulate_plan"])
        self.assertEqual(tools[0]["card"]["type"], "listings")
        self.assertTrue(tools[0]["card"]["rows"][0]["open_link"].startswith("https://www.pathofexile.com/trade2/"))
        self.assertEqual(tools[1]["card"]["type"], "plan")
        self.assertFalse(ctx.claude.poll()["busy"])
        # history for the next question: user, assistant(tool_use), user(results) x2, assistant(answer)
        self.assertEqual([m["role"] for m in ctx.claude.api_messages],
                         ["user", "assistant", "user", "assistant", "user", "assistant"])

    def test_plan_rule_simulate_before_recommending_res_changes(self):
        """Claude proposes two swaps; the loop runs simulate_plan on BOTH together and Claude quotes it."""
        ring = ("Item Class: Rings\nRarity: Rare\nStorm Loop\nTopaz Ring\n--------\n+130 to maximum Life\n"
                "+45% to Lightning Resistance\n+10% to Cold Resistance\n+7% to Fire Resistance")
        belt = ("Item Class: Belts\nRarity: Rare\nFrost Cord\nRawhide Belt\n--------\n+120 to maximum Life\n"
                "+20% to Fire Resistance\n+40% to Cold Resistance\n+15% to Lightning Resistance")
        seen = {}

        def handler(body, n):
            sysp = body["system"]
            assert "MUST" in sysp and "simulate_plan" in sysp
            if n == 1:
                return turn("Two swaps could work; checking them together.", thinking="plan both",
                            tools=[{"id": "toolu_p", "name": "simulate_plan",
                                    "input": {"changes": [{"slot": "Ring 1", "item": ring}, {"slot": "Belt", "item": belt}]}}])
            res = json.loads(body["messages"][-1]["content"][0]["content"])
            seen["res"] = res
            seen["assistant"] = body["messages"][-2]["content"]
            cold = res["sheet"]["cold_res"]
            return turn(f"Together: cold {cold['before']}% → {cold['after']}%, ok={res['ok']}.")
        ctx, fake = demo(handler)
        Api(ctx).call("chat_send", {"text": "swap ring and belt?"})
        res = seen["res"]
        self.assertTrue(res["ok"], res["violations"])
        self.assertEqual(res["sheet"]["cold_res"]["after"], 98)
        self.assertEqual(res["sheet"]["light_res"]["after"], 75)
        self.assertEqual(len(res["changes"]), 2)
        # thinking block (with signature) went back to the API unchanged
        th = seen["assistant"][0]
        self.assertEqual((th["type"], th["thinking"], th["signature"]), ("thinking", "plan both", "sig-0"))
        self.assertIn("cold 80% → 98%, ok=True", texts(ctx.claude.poll()["messages"]))

    def test_not_signed_in(self):
        calls = []

        def handler(body, n):
            if n == 1:
                return turn(tools=[{"id": "t1", "name": "search_trade", "input": {"slot": "belt", "stats": {"chaos_res": 20}}}])
            calls.append(body["messages"][-1]["content"][0])
            return turn("Please sign in first.")
        ctx, fake = demo(handler, signed_in=False)
        searches = len(ctx.trade.transport.calls)
        Api(ctx).call("chat_send", {"text": "belt"})
        self.assertTrue(calls[0]["is_error"])
        self.assertEqual(json.loads(calls[0]["content"])["error"], "not_signed_in")
        self.assertEqual(len(ctx.trade.transport.calls), searches)       # nothing was sent to the trade site

    def test_step_cap_ends_with_a_final_answer(self):
        """v0.4.0 ended after the last tool card with no text. Now a last call with tools off writes the answer."""
        def handler(body, n):
            if body.get("tool_choice") == {"type": "none"} and "PoeGoat:" in json.dumps(body["messages"][-1]):
                return turn("**Upgrade your helmet first**: it has the most life to gain.")
            # even a tool_choice "none" call answers with a tool call (what the user's Opus run did)
            return turn(tools=[{"id": f"t{n}", "name": "get_build_summary", "input": {}}])
        ctx, fake = demo(handler)
        Api(ctx).call("chat_send", {"text": "loop forever"})
        self.assertEqual(MAX_STEPS, 12)
        self.assertEqual(len(fake.requests), MAX_STEPS + 1)
        self.assertEqual(fake.requests[MAX_STEPS - 1]["body"]["tool_choice"], {"type": "none"})
        self.assertNotIn("tool_choice", fake.requests[0]["body"])
        final = fake.requests[-1]["body"]
        self.assertEqual(final["tool_choice"], {"type": "none"})
        self.assertIn("step limit", json.dumps(final["messages"][-1]))
        ui = ctx.claude.poll()
        self.assertFalse(ui["busy"])
        self.assertIn("Upgrade your helmet first", texts(ui["messages"]))
        # history stays valid: every tool_use has its tool_result, roles alternate
        roles = [m["role"] for m in ctx.claude.api_messages]
        self.assertTrue(all(a != b for a, b in zip(roles, roles[1:])), roles)
        last_assistant = ctx.claude.api_messages[-1]["content"]
        self.assertFalse(any(b.get("type") == "tool_use" for b in last_assistant))

    def test_turn_without_text_says_stopped_early(self):
        ctx, fake = demo(lambda body, n: turn("") if n > 1 else turn(tools=[
            {"id": "a", "name": "get_build_summary", "input": {}}]))
        Api(ctx).call("chat_send", {"text": "what now?"})
        parts = ctx.claude.poll()["messages"][-1]["parts"]
        self.assertEqual(len(fake.requests), 3)                # answer was empty -> one final call, also empty
        self.assertTrue(any(p["type"] == "note" and "stopped early" in p["text"] for p in parts))

    def test_search_budget_per_question(self):
        def handler(body, n):
            if n <= 6:
                return turn(tools=[{"id": f"s{n}", "name": "search_trade",
                                    "input": {"slot": "ring", "stats": {"life": 40 + n}}}])
            return turn("Done.")
        ctx, fake = demo(handler)
        self.assertIn("at most 4 search_trade calls per question", ctx.claude.system_prompt())
        Api(ctx).call("chat_send", {"text": "find rings"})
        results = [json.loads(r["body"]["messages"][-1]["content"][0]["content"]) for r in fake.requests[1:7]]
        self.assertEqual([r.get("searches_left") for r in results[:4]], [3, 2, 1, 0])
        self.assertEqual([r.get("error") for r in results[4:]], ["search_budget_used"] * 2)
        sent = [p for m, p in ctx.trade.transport.calls if "/search/" in p]
        self.assertEqual(len(sent), 4)                         # the 5th and 6th never reached the site
        Api(ctx).call("chat_send", {"text": "and amulets?"})   # a new question gets a new budget
        self.assertNotIn("search_budget_used", json.dumps(fake.requests[-1]["body"]["messages"][-1]))

    def test_zero_results_names_the_restrictive_filter_and_ring_replaced(self):
        def handler(body, n):
            if n == 1:
                return turn(tools=[{"id": "z", "name": "search_trade", "input": {
                    "slot": "crossbow", "stats": {"proj_levels": 9, "added_fire_attacks": 150}, "max_price_ex": 500}}])
            if n == 2:
                return turn(tools=[{"id": "r", "name": "search_trade", "input": {"slot": "ring", "stats": {"life": 40}}}])
            return turn("ok")
        ctx, fake = demo(handler)
        Api(ctx).call("chat_send", {"text": "weapon?"})
        z = json.loads(fake.requests[1]["body"]["messages"][-1]["content"][0]["content"])
        self.assertEqual(z["total_on_site"], 0)
        hints = z["zero_results"]["most_restrictive"]
        self.assertTrue(hints[0].startswith("+Level of all Projectile Skills ≥ 9: a rare mod"), hints)
        self.assertIn("Adds Fire Damage (weapon, avg) ≥ 150", " ".join(hints))   # the local weapon mod
        r = json.loads(fake.requests[2]["body"]["messages"][-1]["content"][0]["content"])
        self.assertTrue(all(x["replaces"].startswith(("Ring 1: ", "Ring 2: ")) for x in r["results"]))

    def test_price_check_and_link_tools(self):
        def handler(body, n):
            if n == 1:
                return turn(tools=[{"id": "a", "name": "price_check", "input": {"item_name": "Divine Orb"}},
                                   {"id": "b", "name": "make_trade_link", "input": {"query": {"slot": "ring", "stats": {"life": 50}}}}])
            res = {b["tool_use_id"]: json.loads(b["content"]) for b in body["messages"][-1]["content"]}
            self.assertGreater(res["a"]["ex"], 0)
            self.assertTrue(res["b"]["link"].startswith("https://www.pathofexile.com/trade2/search/"))
            return turn("done")
        ctx, fake = demo(handler)
        Api(ctx).call("chat_send", {"text": "price"})
        self.assertEqual(len(fake.requests), 2)


class ErrorTests(unittest.TestCase):
    def run_err(self, exc):
        ctx, fake = demo(lambda body, n: exc)
        ctx.claude.api_messages = [{"role": "user", "content": "earlier"}, {"role": "assistant", "content": "ok"}]
        Api(ctx).call("chat_send", {"text": "q"})
        part = ctx.claude.poll()["messages"][-1]["parts"][-1]
        self.assertEqual(part["type"], "error")
        self.assertEqual(len(ctx.claude.api_messages), 2)         # failed question rolled back
        return part

    def test_401(self):
        p = self.run_err(http_error(claude_api.MESSAGES_URL, 401, "authentication_error", "invalid x-api-key"))
        self.assertEqual(p["kind"], "auth")
        self.assertIn("rejected the API key", p["text"])

    def test_429(self):
        p = self.run_err(http_error(claude_api.MESSAGES_URL, 429, "rate_limit_error", "slow down", {"retry-after": "30"}))
        self.assertEqual(p["kind"], "rate_limit")
        self.assertIn("30 s", p["text"])

    def test_529_and_midstream_overload(self):
        p = self.run_err(http_error(claude_api.MESSAGES_URL, 529, "overloaded_error", "Overloaded"))
        self.assertEqual(p["kind"], "overloaded")
        stream = b'event: message_start\ndata: {"type":"message_start","message":{"usage":{}}}\n\n' \
                 b'event: error\ndata: {"type":"error","error":{"type":"overloaded_error","message":"Overloaded"}}\n\n'
        p = self.run_err(stream)
        self.assertEqual(p["kind"], "overloaded")

    def test_network_error(self):
        p = self.run_err(urllib.error.URLError("getaddrinfo failed"))
        self.assertEqual(p["kind"], "network")

    def test_stop(self):
        ev = threading.Event()

        def handler(body, n):
            ctx.claude.stop()                       # the user presses Stop while the answer streams
            return turn("partial answer that goes on and on")
        ctx, fake = demo(handler)
        Api(ctx).call("chat_send", {"text": "q"})
        st = ctx.claude.poll()
        self.assertFalse(st["busy"])
        self.assertEqual(st["messages"][-1]["parts"][-1], {"type": "note", "text": "Stopped."})
        self.assertEqual(ctx.claude.api_messages[-1]["role"], "assistant")
        Api(ctx).call("chat_clear")
        self.assertEqual(ctx.claude.poll()["messages"], [])


class FakeKeyring:
    def __init__(self):
        self.store = {}

    def get_password(self, s, u):
        return self.store.get((s, u))

    def set_password(self, s, u, p):
        self.store[(s, u)] = p

    def delete_password(self, s, u):
        self.store.pop((s, u), None)


class FakeDpapi:
    def protect(self, b):
        return bytes(x ^ 0x5A for x in b)[::-1]

    def unprotect(self, b):
        return bytes(x ^ 0x5A for x in b[::-1])


class KeyStorageTests(unittest.TestCase):
    def test_keyring_backend(self):
        d = Path(tempfile.mkdtemp())
        kr = FakeKeyring()
        ks = KeyStore(d, keyring_mod=kr, dpapi=FakeDpapi())
        ks.set(KEY)
        self.assertEqual(kr.store[("PoeGoat", "anthropic-api-key")], KEY)
        self.assertFalse((d / "claude_key.dpapi").exists())
        self.assertEqual(KeyStore(d, keyring_mod=kr, dpapi=None).get(), KEY)       # survives a restart
        self.assertEqual(ks.status(), {"has_key": True, "masked": "sk-ant-…1234", "backend": ks.backend})
        ks.delete()
        self.assertIsNone(KeyStore(d, keyring_mod=kr, dpapi=None).get())

    def test_dpapi_fallback_is_not_plaintext(self):
        d = Path(tempfile.mkdtemp())
        ks = KeyStore(d, keyring_mod=None, dpapi=FakeDpapi())
        self.assertEqual(ks.backend, "DPAPI-encrypted file")
        ks.set(KEY)
        raw = (d / "claude_key.dpapi").read_bytes()
        self.assertNotIn(KEY.encode(), raw)
        self.assertNotIn(KEY.encode(), base64.b64decode(raw))
        self.assertEqual(KeyStore(d, keyring_mod=None, dpapi=FakeDpapi()).get(), KEY)
        ks.delete()
        self.assertFalse((d / "claude_key.dpapi").exists())

    def test_broken_keyring_falls_back(self):
        class Broken(FakeKeyring):
            def set_password(self, *a):
                raise RuntimeError("no backend")
        d = Path(tempfile.mkdtemp())
        ks = KeyStore(d, keyring_mod=Broken(), dpapi=FakeDpapi())
        ks.set(KEY)
        self.assertTrue((d / "claude_key.dpapi").exists())
        self.assertEqual(KeyStore(d, keyring_mod=None, dpapi=FakeDpapi()).get(), KEY)

    def test_validation_and_mask(self):
        for bad in ("", "hello", "sk-ant-x", "sk-ant-has space in it 1234567890"):
            with self.assertRaises(KeyFormatError):
                KeyStore(Path(tempfile.mkdtemp()), keyring_mod=None, dpapi=None).set(bad)
        self.assertEqual(mask(KEY), "sk-ant-…1234")
        self.assertNotIn("TESTKEY", redact(f"oops {KEY} and sk-ant-other-secretsecret", KEY))

    def test_save_key_api_tests_first_and_never_stores_in_sqlite(self):
        ctx, fake = demo(lambda b, n: turn("x"), key=None)
        fake.models = lambda url, h: None if h["x-api-key"] == KEY else http_error(url, 401, "authentication_error")
        kr = FakeKeyring()
        ctx.keys = KeyStore(Path(tempfile.mkdtemp()), keyring_mod=kr, dpapi=None)
        ctx.claude.client.get_key = ctx.keys.get
        api = Api(ctx)
        r = api.call("claude_save_key", {"key": "sk-ant-api03-WRONGWRONGWRONGWRONG"})
        self.assertFalse(r["ok"])
        self.assertEqual(r["kind"], "auth")
        self.assertIsNone(ctx.keys.get())
        r = api.call("claude_save_key", {"key": KEY})
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["data"]["masked"], "sk-ant-…1234")
        self.assertNotIn(KEY, json.dumps(r))
        self.assertTrue(fake.requests[-1]["url"].endswith("/v1/models/claude-sonnet-5-5"))
        self.assertEqual(fake.requests[-1]["method"], "GET")
        st = api.call("get_state")["data"]
        self.assertNotIn(KEY, json.dumps(st))
        self.assertTrue(st["claude"]["has_key"])
        ctx.storage.db.commit()
        db_bytes = Path(ctx.storage.path).read_bytes() + (Path(ctx.storage.path + "-wal").read_bytes()
                                                         if Path(ctx.storage.path + "-wal").exists() else b"")
        self.assertNotIn(KEY.encode(), db_bytes)
        self.assertNotIn(KEY, json.dumps(ctx.storage.get_settings()))
        r = api.call("claude_remove_key")
        self.assertFalse(r["data"]["has_key"])
        self.assertEqual(kr.store, {})

    def test_key_never_in_logs_or_errors(self):
        def handler(body, n):     # a server that echoes the key back in its error message
            return http_error(claude_api.MESSAGES_URL, 400, "invalid_request_error", f"bad header {KEY}")
        ctx, fake = demo(handler)
        root = logging.getLogger()
        cap = []

        class H(logging.Handler):
            def emit(self, rec):
                cap.append(self.format(rec))
        h = H()
        root.addHandler(h)
        root.setLevel(logging.DEBUG)
        try:
            api = Api(ctx)
            api.call("chat_send", {"text": "q"})
            api._m_boom = lambda: (_ for _ in ()).throw(RuntimeError(f"boom {KEY}"))
            r = api.call("boom")
            ctx.claude.client.opener = lambda req, t: (_ for _ in ()).throw(urllib.error.URLError(f"proxy said {KEY}"))
            r2 = api.call("claude_test", {})
        finally:
            root.removeHandler(h)
        everything = json.dumps(ctx.claude.poll()) + json.dumps(r) + json.dumps(r2) + "\n".join(cap)
        everything += (applog.logs_dir() / "poegoat.log").read_text(encoding="utf-8")
        self.assertNotIn("TESTKEY", everything)
        self.assertIn("sk-ant-…", everything)


if __name__ == "__main__":
    unittest.main()


class SearchTradeUniques(unittest.TestCase):
    """Ask Claude can search one unique by name and compare rolls (it told a user it couldn't, v0.4.4)."""

    def test_unique_name_query(self):
        from tradefinder_app.assistant.tools import build_request, TOOL_DEFS
        from tradefinder_app.trade.query import SearchRequest, build_query
        r = build_request({"slot": "crossbow", "unique_name": "Redemption", "base_type": "Trarthan Cannon",
                           "stats": {"phys_local": {"min": 355}}, "max_price_ex": 60})
        self.assertEqual(r["rarity"], "unique")
        q = build_query(SearchRequest.from_dict(r))["query"]
        self.assertEqual((q["name"], q["type"]), ("Redemption", "Trarthan Cannon"))
        self.assertEqual(q["filters"]["type_filters"]["filters"]["rarity"]["option"], "unique")
        self.assertEqual(q["stats"][0]["filters"][0], {"id": "explicit.stat_1509134228", "value": {"min": 355}})
        props = next(t for t in TOOL_DEFS if t["name"] == "search_trade")["input_schema"]["properties"]
        self.assertIn("unique_name", props)

    def test_min_max_and_rarity(self):
        from tradefinder_app.assistant.tools import build_request
        r = build_request({"slot": "ring", "stats": {"life": {"min": 80, "max": 120}, "chaos_res": 10}})
        self.assertEqual(r["rarity"], "nonunique")
        self.assertEqual(r["stats"][0], {"key": "life", "min": 80.0, "max": 120.0})
        self.assertEqual(r["stats"][1], {"key": "chaos_res", "min": 10.0, "max": None})

    def test_base_filled_from_poe_ninja(self):
        from types import SimpleNamespace
        from tradefinder_app.assistant.tools import ToolRunner
        db = SimpleNamespace(find_unique=lambda n, b: {"name": n, "base": "Trarthan Cannon"})
        tr = ToolRunner(SimpleNamespace(prices=SimpleNamespace(db=db)))
        req = tr._unique_base({"slot": "crossbow", "name": "Redemption"})
        self.assertEqual(req["base_type"], "Trarthan Cannon")


PNG_1PX = base64.b64encode(bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")).decode()


class PastedImages(unittest.TestCase):
    """Screenshots pasted into Ask Claude (v0.4.9)."""

    def test_image_goes_first_then_text(self):
        ctx, fake = demo(lambda body, n: turn("That's a Brood Core."))
        st = Api(ctx).call("chat_send", {"text": "what is this worth?",
                                         "images": [{"media_type": "image/png", "data": PNG_1PX}]})
        self.assertTrue(st["ok"], st)
        content = fake.requests[0]["body"]["messages"][0]["content"]
        self.assertEqual(content[0], {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                                                  "data": PNG_1PX}})
        self.assertEqual(content[1], {"type": "text", "text": "what is this worth?"})
        user = st["data"]["messages"][0]
        self.assertEqual([p["type"] for p in user["parts"]], ["image", "text"])
        # the next question resends the screenshot as part of the history
        Api(ctx).call("chat_send", {"text": "and now?"})
        self.assertEqual(fake.requests[1]["body"]["messages"][0]["content"][0]["type"], "image")
        ctx.close()

    def test_image_only_and_data_url(self):
        ctx, fake = demo(lambda body, n: turn("ok"))
        st = Api(ctx).call("chat_send", {"images": [{"data": "data:image/png;base64," + PNG_1PX}]})
        self.assertTrue(st["ok"], st)
        content = fake.requests[0]["body"]["messages"][0]["content"]
        self.assertEqual(content[0]["source"]["media_type"], "image/png")
        self.assertEqual(content[1]["type"], "text")
        self.assertEqual(st["data"]["title"], "Screenshot")
        chats = Api(ctx).call("chat_list")["data"]["chats"]
        opened = Api(ctx).call("chat_open", {"chat_id": chats[0]["id"]})["data"]
        self.assertEqual(opened["messages"][0]["parts"][0]["data"], PNG_1PX)   # saved chats keep the screenshot
        ctx.close()

    def test_bad_images_are_refused(self):
        ctx, fake = demo(lambda body, n: turn("ok"))
        api = Api(ctx)
        for imgs in ([{"media_type": "image/bmp", "data": PNG_1PX}], [{"media_type": "image/png", "data": "!!notb64"}],
                     [{"media_type": "image/png", "data": PNG_1PX}] * 6):
            r = api.call("chat_send", {"text": "x", "images": imgs})
            self.assertFalse(r["ok"]); self.assertEqual(r["kind"], "input")
        self.assertEqual(fake.requests, [])
        self.assertFalse(api.call("chat_send", {"text": "", "images": []})["ok"])
        ctx.close()


def _demo_code():
    import base64 as b64, zlib
    xml = ('<PathOfBuilding2><Build level="95" className="Mercenary" ascendClassName="Gemling Legionnaire"/>'
           '<Skills><Skill enabled="true"><Gem nameSpec="Oil Grenade"/></Skill></Skills>' + "<x/>" * 400 +
           ''.join(f'<n i="{i}" v="{i*7919 % 104729}"/>' for i in range(400)) + '</PathOfBuilding2>')
    return b64.urlsafe_b64encode(zlib.compress(xml.encode(), 9)).decode().rstrip("=")


class PastedPobCodes(unittest.TestCase):
    """v0.4.11: a pasted PoB code never goes to Claude as text (it used to make every answer come back empty)."""

    def test_code_is_shelved_and_resolvable(self):
        code = _demo_code()
        self.assertGreater(len(code), 300)
        ctx, fake = demo(lambda body, n: turn("ok"))
        st = Api(ctx).call("chat_send", {"text": code + " this is their live character"})
        self.assertTrue(st["ok"], st)
        sent = json.dumps(fake.requests[0]["body"]["messages"])
        self.assertNotIn(code, sent)
        self.assertIn("paste:", sent); self.assertIn("Gemling Legionnaire L95", sent)
        self.assertIn(code, st["data"]["messages"][0]["parts"][0]["text"])     # the user still sees what they pasted
        sess = ctx.claude
        pid = next(iter(sess.pastes))
        xml, label = sess.tools._treesvc().load_build(pid)
        self.assertIn("Oil Grenade", xml); self.assertEqual(label, "Pasted build")
        # reopening the saved chat restores the paste for the tools, and history stays shelved
        cid = Api(ctx).call("chat_list")["data"]["chats"][0]["id"]
        Api(ctx).call("chat_clear")
        self.assertEqual(sess.pastes, {})
        Api(ctx).call("chat_open", {"chat_id": cid})
        self.assertIn(pid, sess.pastes)
        Api(ctx).call("chat_send", {"text": "continue"})
        self.assertNotIn(code, json.dumps(fake.requests[-1]["body"]["messages"]))
        ctx.close()

    def test_old_history_and_tool_inputs_are_cleaned(self):
        from tradefinder_app.assistant.chat import shelve_history
        code, pastes = _demo_code(), {}
        hist = [{"role": "user", "content": code},
                {"role": "assistant", "content": [{"type": "tool_use", "id": "t1", "name": "diff_builds",
                                                   "input": {"reference": code}}]}]
        out = shelve_history(hist, pastes)
        self.assertNotIn(code, json.dumps(out))
        self.assertEqual(out[1]["content"][0]["input"]["reference"], next(iter(pastes)))
        self.assertEqual(hist[0]["content"], code)            # the original is untouched

    def test_empty_cut_off_answer_gets_a_written_answer(self):
        # first reply: ran out of tokens part-way through a tool call (no text) -> PoeGoat asks again with tools off
        calls = []

        def handler(body, n):
            calls.append(n)
            if len(calls) == 1:
                return turn("", thinking="comparing…", tools=[{"id": "t1", "name": "diff_builds", "input": {}}],
                            stop="max_tokens")
            return turn("Here's the answer.")
        ctx, fake = demo(handler)
        st = Api(ctx).call("chat_send", {"text": "compare"})
        texts = " ".join(p.get("text", "") for p in st["data"]["messages"][-1]["parts"])
        self.assertIn("Here's the answer.", texts)
        self.assertNotIn("cut off", texts)
        self.assertEqual(len(fake.requests), 2)
        self.assertEqual(fake.requests[-1]["body"].get("tool_choice"), {"type": "none"})
        self.assertNotIn("thinking", json.dumps(fake.requests[-1]["body"]["messages"]))
        ctx.close()


class OldThinkingStripped(unittest.TestCase):
    """Past turns are sent without thinking blocks (signature bound to a different conversation, v0.4.4)."""

    def test_strip(self):
        from tradefinder_app.assistant.chat import strip_old_thinking
        hist = [{"role": "user", "content": "hi"},
                {"role": "assistant", "content": [{"type": "thinking", "thinking": "x", "signature": "s"},
                                                  {"type": "text", "text": "hello"}]},
                {"role": "assistant", "content": [{"type": "redacted_thinking", "data": "d"}]}]
        out = strip_old_thinking(hist)
        self.assertEqual(out[1]["content"], [{"type": "text", "text": "hello"}])
        self.assertEqual(out[2]["content"], [{"type": "text", "text": "(no text)"}])
        self.assertEqual(hist[1]["content"][0]["type"], "thinking")     # original history untouched
