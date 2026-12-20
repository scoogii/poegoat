"""Win32 style-flag logic with mocked user32/shell32 (runs on any OS)."""
import unittest
from unittest import mock

import helpers  # noqa: F401
from tradefinder_app.ui import winstyle as ws


class FakeUser32:
    def __init__(self, ex=0):
        self.longs = {ws.GWL_EXSTYLE: ex}
        self.calls = []

    def GetWindowLongPtrW(self, hwnd, idx):
        self.calls.append(("get", hwnd, idx))
        return self.longs.get(idx, 0)

    def SetWindowLongPtrW(self, hwnd, idx, val):
        self.calls.append(("set", hwnd, idx, val))
        self.longs[idx] = val
        return 0

    def SetWindowPos(self, *a):
        self.calls.append(("pos",) + a)
        return 1

    def SetLayeredWindowAttributes(self, *a):
        self.calls.append(("layered",) + a)
        return 1


class TestStyleFlags(unittest.TestCase):
    def test_tool_window_flags(self):
        ex = ws.tool_window_exstyle(ws.WS_EX_APPWINDOW | 0x100)
        self.assertTrue(ex & ws.WS_EX_TOOLWINDOW)
        self.assertTrue(ex & ws.WS_EX_NOACTIVATE)
        self.assertFalse(ex & ws.WS_EX_APPWINDOW)
        self.assertTrue(ex & 0x100)                   # unrelated bits are kept
        self.assertFalse(ex & ws.WS_EX_TRANSPARENT)
        ct = ws.tool_window_exstyle(0, click_through=True)
        self.assertTrue(ct & ws.WS_EX_LAYERED and ct & ws.WS_EX_TRANSPARENT)

    def test_make_tool_window_applies_and_refreshes_frame(self):
        u = FakeUser32(ex=ws.WS_EX_APPWINDOW)
        self.assertTrue(ws.make_tool_window(1234, click_through=True, user32=u))
        new = u.longs[ws.GWL_EXSTYLE]
        self.assertFalse(new & ws.WS_EX_APPWINDOW)
        self.assertTrue(new & ws.WS_EX_TOOLWINDOW and new & ws.WS_EX_NOACTIVATE)
        pos = [c for c in u.calls if c[0] == "pos"][0]
        self.assertEqual(pos[1], 1234)
        flags = pos[-1]
        for f in (ws.SWP_FRAMECHANGED, ws.SWP_NOMOVE, ws.SWP_NOSIZE, ws.SWP_NOZORDER, ws.SWP_NOACTIVATE):
            self.assertTrue(flags & f)
        self.assertTrue(any(c[0] == "layered" for c in u.calls))
        # the style is written before SetWindowPos applies it
        kinds = [c[0] for c in u.calls]
        self.assertLess(kinds.index("set"), kinds.index("pos"))

    def test_set_owner(self):
        u = FakeUser32(ex=ws.WS_EX_APPWINDOW)
        self.assertTrue(ws.set_owner(10, 20, user32=u))
        self.assertEqual(u.longs[ws.GWLP_HWNDPARENT], 20)
        self.assertFalse(u.longs[ws.GWL_EXSTYLE] & ws.WS_EX_APPWINDOW)

    def test_no_hwnd_or_failure_is_harmless(self):
        u = FakeUser32()
        self.assertFalse(ws.make_tool_window(None, user32=u))
        self.assertFalse(ws.set_owner(10, None, user32=u))
        self.assertEqual(u.calls, [])
        broken = mock.Mock()
        broken.GetWindowLongPtrW.side_effect = OSError("boom")
        self.assertFalse(ws.make_tool_window(5, user32=broken))

    def test_app_user_model_id(self):
        sh = mock.Mock()
        sh.SetCurrentProcessExplicitAppUserModelID.return_value = 0
        self.assertTrue(ws.set_app_user_model_id(shell32=sh))
        sh.SetCurrentProcessExplicitAppUserModelID.assert_called_once_with("PoeGoat.App")

    def test_appid_matches_installer(self):
        iss = (helpers.APP.parent / "installer" / "poegoat.iss").read_text(encoding="utf-8")
        self.assertEqual(iss.count(f'AppUserModelID: "{ws.APP_USER_MODEL_ID}"'), 2)

    def test_hwnd_of(self):
        win = mock.Mock()
        win.native.Handle.ToInt64.return_value = 777
        self.assertEqual(ws.hwnd_of(win), 777)
        self.assertIsNone(ws.hwnd_of(object()))


if __name__ == "__main__":
    unittest.main()
