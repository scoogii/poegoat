"""Ask Claude on the user's Claude plan, through Claude Code (v0.6.0)."""
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401
from test_ask_claude import PNG_1PX, _demo_code
from tradefinder_app.assistant.chat import ChatSession
from tradefinder_app.assistant.claude_api import ClaudeClient
from tradefinder_app.assistant.claude_code import ClaudeCode, clean_env, explain_error
from tradefinder_app.assistant.keystore import MemoryKeyStore
from tradefinder_app.demo.fake_anthropic import FakeAnthropic, turn
from tradefinder_app.mcp import desktop_config
from tradefinder_app.mcp.stdio_server import BridgeClient, serve
from tradefinder_app.ui.api import Api
from tradefinder_app.ui.demo_server import build_demo_context

FAKE = Path(__file__).with_name("fake_claude.py")
SID = "11111111-2222-4333-8444-555555555555"


class FakeCode(ClaudeCode):
    def command(self, exe, *a, **k):
        return [sys.executable, str(FAKE)] + super().command(exe, *a, **k)[1:]

    def calls(self):
        return [json.loads(x) for x in (self.work_dir / "calls.jsonl").read_text(encoding="utf-8").splitlines()]


def account(key=None):
    tmp = Path(tempfile.mkdtemp(prefix="tf-acct-"))
    ctx = build_demo_context(tmp / "app", claude=False)
    ctx.trade.transport._429, ctx.trade.transport.latency = False, 0
    ctx.keys = MemoryKeyStore(key)
    code = FakeCode(tmp / "cc", finder=lambda: "claude", env_extra={"CLAUDE_CONFIG_DIR": str(tmp / "cfg")})
    ctx.claude = ChatSession(ctx, ClaudeClient(ctx.keys.get, opener=FakeAnthropic(lambda b, n: turn("api answer"))),
                             ctx.keys.get, run_async=False, code=code, data_dir=tmp)
    return ctx, code, Api(ctx), tmp


class AccountChat(unittest.TestCase):
    def setUp(self):
        self.ctx, self.code, self.api, self.tmp = account()

    def tearDown(self):
        self.ctx.close()

    def ask(self, text, **k):
        r = self.api.call("chat_send", {"text": text, **k})
        self.assertTrue(r["ok"], r)
        return r["data"]["messages"][-1]

    def test_tools_cards_and_lockdown(self):
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "sk-ant-api03-would-be-billed"}):
            m = self.ask("find a belt")
        self.assertEqual([p["type"] for p in m["parts"]], ["text", "tool", "text"])
        tool = m["parts"][1]
        self.assertEqual((tool["name"], tool["status"], tool["card"]["type"]), ("search_trade", "done", "listings"))
        self.assertEqual(m["parts"][2]["text"], "Done.")
        c = self.code.calls()[0]
        a = c["args"]
        self.assertEqual(c["env"], [])                                     # never billed to a stray API key
        self.assertEqual(a[a.index("--tools") + 1], "WebSearch,WebFetch")  # no shell, no files
        self.assertEqual(a[a.index("--setting-sources") + 1], "")
        self.assertIn("--strict-mcp-config", a)
        self.assertNotIn("--dangerously-skip-permissions", a)
        self.assertIn("mcp__poegoat__", c["system"])
        self.assertTrue((self.tmp / "mcp-bridge.json").exists())
        self.ctx.claude.shutdown()
        self.assertFalse((self.tmp / "mcp-bridge.json").exists())

    def test_conversation_resumes_and_recovers(self):
        self.assertEqual(self.ask("one")["session"], SID)
        self.ask("two")
        calls = self.code.calls()
        self.assertNotIn("--resume", calls[0]["args"])
        self.assertEqual(calls[1]["args"][calls[1]["args"].index("--resume") + 1], SID)
        self.assertEqual(calls[1]["content"], "two")
        m = self.ask("crash please")                      # its session is gone: a new one gets the history
        self.assertEqual(m["parts"][-1]["text"], "Done.")
        last = self.code.calls()[-1]
        self.assertNotIn("--resume", last["args"])
        self.assertIn("User: one", last["content"]); self.assertIn("You: Done.", last["content"])

    def test_images_and_pasted_code(self):
        code = _demo_code()
        self.ask(code + " compare", images=[{"media_type": "image/png", "data": PNG_1PX}])
        c = self.code.calls()[0]["content"]
        self.assertEqual(c[0]["type"], "image")
        self.assertIn("paste:", c[1]["text"]); self.assertNotIn(code, json.dumps(c))

    def test_switching_between_plan_and_key_keeps_the_chat(self):
        self.ask("first question")
        self.ctx.keys.set("sk-ant-api03-TESTKEY-abcdefghijklmnop-1234")
        self.assertEqual(self.api.call("claude_set_provider", {"provider": "api"})["data"]["provider"], "api")
        self.assertEqual(self.ask("on the key")["parts"][-1]["text"], "api answer")
        self.api.call("claude_set_provider", {"provider": "account"})
        self.ask("back on the plan")
        last = self.code.calls()[-1]
        self.assertNotIn("--resume", last["args"])        # that session missed a turn
        self.assertIn("api answer", last["content"])

    def test_signed_out_and_stop(self):
        e = self.ask("expired")["parts"][-1]
        self.assertEqual((e["type"], e["kind"]), ("error", "signin"))
        self.ctx.claude.run_async = True
        self.api.call("chat_send", {"text": "hang"})
        time.sleep(1.5)
        t0 = time.time()
        self.api.call("chat_stop")
        while self.ctx.claude.busy and time.time() - t0 < 20:
            time.sleep(0.05)
        self.assertFalse(self.ctx.claude.busy)
        self.assertEqual(self.ctx.claude.ui[-1]["parts"][-1]["text"], "Stopped.")

    def test_deleting_a_chat_deletes_claude_codes_copy(self):
        self.ask("one")
        proj = self.tmp / "cfg" / "projects" / "x"
        (proj / SID).mkdir(parents=True)
        (proj / f"{SID}.jsonl").write_text("{}")
        (proj / "other.jsonl").write_text("{}")
        self.code._status = None
        self.api.call("chat_delete", {"chat_id": self.ctx.claude.chat_id})
        self.assertEqual([p.name for p in proj.iterdir()], ["other.jsonl"])

    def test_saving_off_leaves_no_session(self):
        self.ctx.storage.set_settings({"save_chats": False})
        self.assertNotIn("session", self.ask("one"))
        self.ask("two")
        c = self.code.calls()[1]
        self.assertIn("--no-session-persistence", c["args"]); self.assertIn("User: one", c["content"])

    def test_bridge_refuses_strangers(self):
        self.ask("one")
        info = json.loads((self.tmp / "mcp-bridge.json").read_text())
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        for headers in ({"X-PoeGoat-Token": "wrong"}, {"X-PoeGoat-Token": info["token"], "Origin": "https://evil.example"}):
            with self.assertRaises(urllib.error.HTTPError) as e:
                opener.open(urllib.request.Request(f"http://127.0.0.1:{info['port']}/tools/list", data=b"{}",
                                                   headers=headers), timeout=10)
            self.assertEqual(e.exception.code, 403)
            e.exception.close()


class StdioServer(unittest.TestCase):
    def test_protocol(self):
        ctx, code, api, tmp = account()
        ctx.claude._ensure_bridge()
        reqs = [{"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
                {"method": "notifications/initialized"}, {"id": 2, "method": "tools/list"}, {"id": 3, "method": "nope"}]
        out = io.StringIO()
        serve(io.StringIO("\n".join(json.dumps({"jsonrpc": "2.0", **r}) for r in reqs)), out, BridgeClient(tmp))
        r = [json.loads(x) for x in out.getvalue().splitlines()]
        self.assertEqual([x["id"] for x in r], [1, 2, 3])
        self.assertIn("search_trade", [t["name"] for t in r[1]["result"]["tools"]])
        self.assertEqual(r[2]["error"]["code"], -32601)
        ctx.close()


class Status(unittest.TestCase):
    def status(self, auth, version="2.1.357 (Claude Code)"):
        c = ClaudeCode(Path(tempfile.mkdtemp()), finder=lambda: "claude")
        c._capture = lambda args, timeout=30: subprocess.CompletedProcess(
            args, 0, version if "--version" in args else json.dumps(auth), "")
        return c.status()

    def test_states(self):
        ok = self.status({"loggedIn": True, "authMethod": "claude.ai", "email": "a@b.c", "subscriptionType": "max"})
        self.assertTrue(ok["ready"]); self.assertEqual(ok["plan"], "max")
        self.assertFalse(self.status({"loggedIn": False, "authMethod": "none"})["ready"])
        key = self.status({"loggedIn": True, "authMethod": "api_key"})     # would bill the API, not the plan
        self.assertFalse(key["ready"]); self.assertIn("API key", key["problem"])
        old = self.status({"loggedIn": True, "authMethod": "claude.ai"}, "1.0.9 (Claude Code)")
        self.assertFalse(old["ready"]); self.assertIn("claude update", old["problem"])
        self.assertFalse(ClaudeCode(Path(tempfile.mkdtemp()), finder=lambda: None).status()["installed"])

    def test_env_and_errors(self):
        with mock.patch.dict(os.environ, {"ANTHROPIC_AUTH_TOKEN": "x", "CLAUDE_CODE_USE_BEDROCK": "1", "KEEP": "1"}):
            env = clean_env()
        self.assertNotIn("ANTHROPIC_AUTH_TOKEN", env); self.assertNotIn("CLAUDE_CODE_USE_BEDROCK", env)
        self.assertEqual(env["KEEP"], "1")
        self.assertEqual(explain_error("You've hit your session limit · resets 3pm").kind, "plan_limit")


class ConnectorRemoved(unittest.TestCase):
    def test_only_our_entry_goes(self):
        f = Path(tempfile.mkdtemp()) / "claude_desktop_config.json"
        f.write_text(json.dumps({"mcpServers": {"other": {"command": "x"}, "poegoat": {"command": r"C:\p\poegoat-mcp.exe"}},
                                 "keep": 1}))
        self.assertEqual(desktop_config.remove([f]), 1)
        self.assertEqual(json.loads(f.read_text()), {"mcpServers": {"other": {"command": "x"}}, "keep": 1})
        self.assertEqual(desktop_config.remove([f]), 0)
        f.write_text("{ not json")
        desktop_config.remove([f])
        self.assertEqual(f.read_text(), "{ not json")


if __name__ == "__main__":
    unittest.main()
