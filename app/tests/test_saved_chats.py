"""v0.4.6 saved Ask Claude chats (SQLite CRUD, save toggle, no API key, thinking stripped, resume) and the 🎤
voice typing button (Win+H with a mocked user32)."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import helpers  # noqa: F401
from tradefinder_app.assistant.chat import make_title
from tradefinder_app.demo.fake_anthropic import turn
from tradefinder_app.storage import Storage
from tradefinder_app.ui.api import Api
from tradefinder_app.ui import voice
from test_ask_claude import KEY, demo as _demo


def demo(handler, **kw):
    """The demo context without its two seeded sample chats."""
    ctx, fake = _demo(handler, **kw)
    ctx.storage.delete_all_chats()
    return ctx, fake


class StorageCrud(unittest.TestCase):
    def setUp(self):
        self.st = Storage(Path(tempfile.mkdtemp()) / "c.sqlite3")

    def tearDown(self):
        self.st.close()

    def test_create_list_rename_delete(self):
        a = self.st.save_chat(None, "First", [{"role": "user", "content": "hi"}], [{"role": "user", "parts": []}], "m")
        b = self.st.save_chat(None, "Second", [], [], "m")
        self.assertEqual([c["id"] for c in self.st.list_chats()], [b, a])         # newest first
        self.assertEqual(self.st.save_chat(a, "ignored", [{"role": "user", "content": "x"}], [], "m"), a)
        self.assertEqual(self.st.list_chats()[0]["id"], a)                        # updated -> top
        self.assertEqual(self.st.get_chat(a)["title"], "First")                   # title kept on update
        self.assertEqual(self.st.get_chat(a)["api_messages"], [{"role": "user", "content": "x"}])
        self.assertTrue(self.st.rename_chat(a, "  Ring   upgrades "))
        self.assertEqual(self.st.get_chat(a)["title"], "Ring upgrades")
        with self.assertRaises(ValueError):
            self.st.rename_chat(a, "   ")
        self.assertTrue(self.st.delete_chat(b))
        self.assertFalse(self.st.delete_chat(b))
        self.assertIsNone(self.st.get_chat(b))
        self.st.save_chat(None, "Third", [], [], "m")
        self.assertEqual(self.st.delete_all_chats(), 2)
        self.assertEqual(self.st.list_chats(), [])

    def test_titles(self):
        self.assertEqual(make_title("  What should I\nupgrade next? "), "What should I upgrade next?")
        long = make_title("Find me a ring with life and chaos resistance under one hundred exalted orbs please")
        self.assertTrue(long.endswith("…"))
        self.assertLessEqual(len(long), 61)
        self.assertEqual(make_title(""), "New chat")


def raw_db_text(ctx) -> str:
    db = sqlite3.connect(ctx.storage.path)
    try:
        return "\n".join(str(r) for r in db.execute("SELECT * FROM chats"))
    finally:
        db.close()


class SessionSaving(unittest.TestCase):
    def test_saved_by_default_with_cards_and_resume(self):
        def h(body, n):
            if n == 1:
                return turn("", tools=[{"id": "t1", "name": "get_build_summary", "input": {}}], thinking="look",
                            stop="tool_use")
            return turn(f"Here you go. (key {KEY})")
        ctx, fake = demo(h)
        api = Api(ctx)
        r = api.call("chat_send", {"text": "What should I upgrade next?"})
        self.assertTrue(r["ok"], r)
        lst = api.call("chat_list")["data"]
        self.assertTrue(lst["saving"])
        self.assertEqual(len(lst["chats"]), 1)
        c = lst["chats"][0]
        self.assertEqual(c["title"], "What should I upgrade next?")
        self.assertEqual(lst["current"], c["id"])
        saved = ctx.storage.get_chat(c["id"])
        self.assertTrue(any(p["type"] == "tool" for m in saved["ui"] for p in m["parts"]))      # tool cards kept
        blocks = [b for m in saved["api_messages"] if isinstance(m["content"], list) for b in m["content"]]
        self.assertFalse(any(b.get("type") in ("thinking", "redacted_thinking") for b in blocks))
        raw = raw_db_text(ctx)
        self.assertNotIn(KEY, raw)                                   # the key is never stored, even if echoed
        self.assertNotIn("TESTKEY", raw)
        settings = json.dumps(ctx.storage.get_settings())
        self.assertNotIn(KEY, settings)
        # new chat, then resume the saved one: the next request carries its history without thinking
        api.call("chat_clear")
        self.assertEqual(api.call("chat_poll")["data"]["messages"], [])
        o = api.call("chat_open", {"chat_id": c["id"]})["data"]
        self.assertEqual(o["chat_id"], c["id"])
        self.assertEqual(o["title"], "What should I upgrade next?")
        n_before = len(fake.requests)
        api.call("chat_send", {"text": "and the belt?"})
        body = fake.requests[n_before]["body"]
        self.assertEqual(body["messages"][0], {"role": "user", "content": "What should I upgrade next?"})
        self.assertEqual(body["messages"][-1], {"role": "user", "content": "and the belt?"})
        self.assertFalse(any(isinstance(m["content"], list) and any(b.get("type") == "thinking" for b in m["content"])
                             for m in body["messages"]))
        self.assertEqual(len(api.call("chat_list")["data"]["chats"]), 1)         # same chat updated

    def test_rename_delete_and_delete_all_via_api(self):
        ctx, _ = demo(lambda b, n: turn("ok"))
        api = Api(ctx)
        api.call("chat_send", {"text": "one"})
        api.call("chat_clear")
        api.call("chat_send", {"text": "two"})
        chats = api.call("chat_list")["data"]["chats"]
        self.assertEqual([c["title"] for c in chats], ["two", "one"])
        r = api.call("chat_rename", {"chat_id": chats[0]["id"], "title": "Belt plan"})
        self.assertEqual(r["data"]["chats"][0]["title"], "Belt plan")
        self.assertEqual(api.call("chat_poll")["data"]["title"], "Belt plan")           # current chat renamed
        r = api.call("chat_delete", {"chat_id": chats[0]["id"]})
        self.assertEqual([c["title"] for c in r["data"]["chats"]], ["one"])
        self.assertEqual(api.call("chat_poll")["data"]["messages"], [])               # deleting the open chat clears it
        r = api.call("chat_delete_all")
        self.assertEqual(r["data"]["deleted"], 1)
        self.assertEqual(r["data"]["chats"], [])
        self.assertFalse(api.call("chat_open", {"chat_id": chats[1]["id"]})["ok"])

    def test_toggle_off_stores_nothing(self):
        ctx, _ = demo(lambda b, n: turn("ok"))
        api = Api(ctx)
        api.call("save_settings", {"values": {"save_chats": False}})
        api.call("chat_send", {"text": "private question"})
        self.assertEqual(ctx.storage.list_chats(), [])
        self.assertNotIn("private question", raw_db_text(ctx))
        p = api.call("chat_poll")["data"]
        self.assertFalse(p["saving"])
        self.assertIsNone(p["chat_id"])
        self.assertEqual(len(p["messages"]), 2)                    # still in memory

    def test_footer_follows_the_setting(self):
        js = (helpers.APP / "tradefinder_app" / "ui" / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn("Saving is off: this conversation is kept in memory only until PoeGoat closes", js)
        self.assertIn("Chats are saved on this PC", js)
        self.assertNotIn("Conversation is kept in memory only until PoeGoat closes", js)
        self.assertIn("s-save-chats", js)


class FakeUser32:
    def __init__(self):
        self.events = []

    def keybd_event(self, vk, scan, flags, extra):
        self.events.append((vk, flags))


class VoiceTyping(unittest.TestCase):
    def test_presses_win_h_when_poegoat_is_in_front(self):
        u = FakeUser32()
        r = voice.start_voice_typing(u, is_windows=True, is_ours=lambda _u: True)
        self.assertTrue(r["ok"])
        self.assertEqual(u.events, [(0x5B, 0), (0x48, 0), (0x48, 2), (0x5B, 2)])      # Win down, H, H up, Win up

    def test_never_types_into_another_window(self):
        u = FakeUser32()
        r = voice.start_voice_typing(u, is_windows=True, is_ours=lambda _u: False)
        self.assertFalse(r["ok"])
        self.assertEqual(u.events, [])
        self.assertIn("active window", r["message"])

    def test_windows_only_and_errors_dont_raise(self):
        u = FakeUser32()
        r = voice.start_voice_typing(u, is_windows=False, is_ours=lambda _u: True)
        self.assertFalse(r["ok"])
        self.assertEqual(u.events, [])

        class Broken:
            def keybd_event(self, *a):
                raise OSError("denied")
        r = voice.start_voice_typing(Broken(), is_windows=True, is_ours=lambda _u: True)
        self.assertFalse(r["ok"])
        self.assertIn("Win+H", r["message"])

    def test_foreground_check_uses_the_window_owner(self):
        import ctypes

        class U:
            def __init__(self, pid):
                self.pid = pid

            def GetForegroundWindow(self):
                return 1234

            def GetWindowThreadProcessId(self, hwnd, ref):
                ctypes.cast(ref, ctypes.POINTER(ctypes.c_ulong)).contents.value = self.pid
                return 1
        self.assertTrue(voice.foreground_is_ours(U(4242), pid=4242))
        self.assertFalse(voice.foreground_is_ours(U(1), pid=4242))

    def test_ui_shows_the_button_with_the_tooltip(self):
        js = (helpers.APP / "tradefinder_app" / "ui" / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn(voice.TOOLTIP, js)
        self.assertIn("S.state.voice_typing ?", js)                      # hidden unless the backend says Windows
        ctx, _ = demo(lambda b, n: turn("ok"))
        st = Api(ctx).call("get_state")["data"]
        self.assertIn("voice_typing", st)
        r = Api(ctx).call("voice_typing")["data"]
        self.assertTrue(r["demo"])                                       # the demo never presses keys


if __name__ == "__main__":
    unittest.main()
