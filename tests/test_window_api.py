"""Unit tests for PaceApi window controls (always-on-top, opacity, state, theme)."""

from __future__ import annotations

import math
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import main as app_main


class _FakeHandle:
    def __init__(self, value: int) -> None:
        self._value = value

    def ToInt64(self) -> int:
        return self._value


class _FakeNative:
    def __init__(self, handle_value: int | None = 12345, opacity: float = 1.0) -> None:
        self.Handle = _FakeHandle(handle_value) if handle_value is not None else None
        self.Opacity = opacity
        self.InvokeRequired = False


class _FakeWindow:
    def __init__(self, native: _FakeNative | None = None, raise_on_top: bool = False) -> None:
        self.native = native
        self._on_top = False
        self._raise_on_top = raise_on_top

    @property
    def on_top(self) -> bool:
        return self._on_top

    @on_top.setter
    def on_top(self, value: bool) -> None:
        if self._raise_on_top:
            raise RuntimeError("on_top unsupported")
        self._on_top = value


class WindowApiTest(unittest.TestCase):
    def _make_api(
        self,
        reader_win: _FakeWindow | None = None,
        remote_win: _FakeWindow | None = None,
    ) -> tuple[app_main.PaceApi, dict, MagicMock]:
        state = {
            "remote": remote_win,
            "closing": False,
            "on_top": False,
            "opacity": app_main.MAX_WINDOW_OPACITY,
        }
        lock = threading.Lock()
        dwm_mock = MagicMock()
        api = app_main.PaceApi(
            get_reader_win=lambda: reader_win,
            get_remote_win=lambda: state["remote"],
            apply_dwm_theme=dwm_mock,
            state=state,
            state_lock=lock,
        )
        return api, state, dwm_mock

    def test_initial_window_state(self) -> None:
        api, _, _ = self._make_api(_FakeWindow())
        self.assertEqual(api.get_window_state(), {"onTop": False, "opacity": 1.0})

    def test_set_on_top_updates_window_and_calls_win32(self) -> None:
        win = _FakeWindow(_FakeNative(0x1234))
        api, _, _ = self._make_api(win)
        fake_user32 = MagicMock()
        fake_user32.SetWindowPos.return_value = 1

        with patch.object(app_main.sys, "platform", "win32"), \
             patch.object(app_main.ctypes, "windll", create=True) as mock_windll:
            mock_windll.user32 = fake_user32
            res_on = api.set_on_top(True)
            res_off = api.set_on_top(False)

        self.assertEqual(res_on, {"ok": True, "onTop": True})
        self.assertEqual(res_off, {"ok": True, "onTop": False})
        self.assertFalse(win.on_top)
        self.assertEqual(api.get_window_state()["onTop"], False)
        self.assertEqual(fake_user32.SetWindowPos.call_count, 2)

        first_call = fake_user32.SetWindowPos.call_args_list[0].args
        second_call = fake_user32.SetWindowPos.call_args_list[1].args
        self.assertEqual(first_call[0].value, 0x1234)
        self.assertEqual(first_call[1].value, 0xFFFFFFFFFFFFFFFF if sys.maxsize > 2**32 else 0xFFFFFFFF)
        self.assertEqual(second_call[1].value, 0xFFFFFFFFFFFFFFFE if sys.maxsize > 2**32 else 0xFFFFFFFE)
        self.assertEqual(first_call[6].value, app_main._SWP_NOMOVE | app_main._SWP_NOSIZE | app_main._SWP_NOACTIVATE)

    def test_set_on_top_falls_back_to_win32_when_property_raises(self) -> None:
        win = _FakeWindow(_FakeNative(0x5555), raise_on_top=True)
        api, _, _ = self._make_api(win)
        fake_user32 = MagicMock()
        fake_user32.SetWindowPos.return_value = 1

        with patch.object(app_main.sys, "platform", "win32"), \
             patch.object(app_main.ctypes, "windll", create=True) as mock_windll:
            mock_windll.user32 = fake_user32
            res = api.set_on_top(True)

        self.assertEqual(res, {"ok": True, "onTop": True})
        self.assertEqual(fake_user32.SetWindowPos.call_count, 1)
        self.assertEqual(api.get_window_state()["onTop"], True)

    def test_set_on_top_rejects_non_boolean_inputs(self) -> None:
        win = _FakeWindow(_FakeNative(0x1234))
        api, _, _ = self._make_api(win)
        api.set_on_top(True)

        for bad in ("true", "false", "1", 1, 0, None, [], {}, object(), 1.0):
            with self.subTest(bad=bad):
                res = api.set_on_top(bad)  # type: ignore[arg-type]
                self.assertFalse(res["ok"])
                self.assertTrue(res["onTop"])
                self.assertIn("error", res)
        self.assertTrue(win.on_top)

    def test_set_on_top_headless_and_non_win32_safe(self) -> None:
        api, _, _ = self._make_api(None)
        with patch.object(app_main.sys, "platform", "linux"):
            res = api.set_on_top(True)
        self.assertEqual(res, {"ok": True, "onTop": True})
        self.assertEqual(api.get_window_state()["onTop"], True)

        win_no_native = _FakeWindow(None)
        api2, _, _ = self._make_api(win_no_native)
        with patch.object(app_main.sys, "platform", "linux"):
            res2 = api2.set_on_top(True)
        self.assertEqual(res2, {"ok": True, "onTop": True})
        self.assertTrue(win_no_native.on_top)

    def test_set_opacity_clamps_and_applies_win32_layered(self) -> None:
        win = _FakeWindow(_FakeNative(0x9999))
        api, _, _ = self._make_api(win)
        fake_user32 = MagicMock()
        style_box = {"ex_style": 0x00000100}

        def fake_get_long(_hwnd: object, _idx: object) -> int:
            return style_box["ex_style"]

        def fake_set_long(_hwnd: object, _idx: object, new_val: object) -> int:
            prev = style_box["ex_style"]
            style_box["ex_style"] = int(new_val.value)
            return prev

        fake_user32.GetWindowLongW.side_effect = fake_get_long
        fake_user32.SetWindowLongW.side_effect = fake_set_long
        fake_user32.SetLayeredWindowAttributes.return_value = 1

        with patch.object(app_main.sys, "platform", "win32"), \
             patch.object(app_main.ctypes, "windll", create=True) as mock_windll:
            mock_windll.user32 = fake_user32
            res_low = api.set_opacity(0.0)
            res_mid = api.set_opacity(0.75)
            res_high = api.set_opacity(2.5)

        self.assertEqual(res_low, {"ok": True, "opacity": app_main.MIN_WINDOW_OPACITY})
        self.assertEqual(res_mid, {"ok": True, "opacity": 0.75})
        self.assertEqual(res_high, {"ok": True, "opacity": app_main.MAX_WINDOW_OPACITY})
        self.assertEqual(api.get_window_state()["opacity"], 1.0)

        # WS_EX_LAYERED is added once on the first translucent update and reused after.
        self.assertEqual(fake_user32.SetWindowLongW.call_count, 1)
        first_style_args = fake_user32.SetWindowLongW.call_args_list[0].args
        self.assertEqual(first_style_args[1].value, app_main._GWL_EXSTYLE)
        self.assertEqual(first_style_args[2].value, 0x00000100 | app_main._WS_EX_LAYERED)

        # Opacity 0.35 -> round(0.35 * 255) = 89; 0.75 -> 191; 1.0 -> 255
        alphas = [c.args[2].value for c in fake_user32.SetLayeredWindowAttributes.call_args_list]
        self.assertEqual(alphas, [89, 191, 255])

    def test_set_opacity_skips_layered_style_when_already_opaque(self) -> None:
        win = _FakeWindow(_FakeNative(0x4242))
        api, _, _ = self._make_api(win)
        fake_user32 = MagicMock()
        fake_user32.GetWindowLongW.return_value = 0x00000100

        with patch.object(app_main.sys, "platform", "win32"), \
             patch.object(app_main.ctypes, "windll", create=True) as mock_windll:
            mock_windll.user32 = fake_user32
            res = api.set_opacity(1.0)

        self.assertEqual(res, {"ok": True, "opacity": 1.0})
        fake_user32.SetWindowLongW.assert_not_called()
        fake_user32.SetLayeredWindowAttributes.assert_not_called()

    def test_set_opacity_falls_back_to_winforms_opacity(self) -> None:
        native = _FakeNative(0x7777, opacity=1.0)
        win = _FakeWindow(native)
        api, _, _ = self._make_api(win)
        fake_user32 = MagicMock()
        fake_user32.GetWindowLongW.side_effect = OSError("win32 failed")

        with patch.object(app_main.sys, "platform", "win32"), \
             patch.object(app_main.ctypes, "windll", create=True) as mock_windll:
            mock_windll.user32 = fake_user32
            res = api.set_opacity(0.6)

        self.assertEqual(res, {"ok": True, "opacity": 0.6})
        self.assertAlmostEqual(native.Opacity, 0.6)

    def test_set_opacity_rejects_invalid_values(self) -> None:
        win = _FakeWindow(_FakeNative(0x1234))
        api, _, _ = self._make_api(win)
        with patch.object(app_main.sys, "platform", "linux"):
            self.assertEqual(api.set_opacity(0.8), {"ok": True, "opacity": 0.8})

        invalid_values = [
            True,
            False,
            float("nan"),
            float("inf"),
            float("-inf"),
            math.nan,
            "0.5",
            "invalid",
            None,
            [],
            {},
            object(),
            10**400,
        ]
        for bad in invalid_values:
            with self.subTest(bad=bad):
                res = api.set_opacity(bad)  # type: ignore[arg-type]
                self.assertFalse(res["ok"])
                self.assertEqual(res["opacity"], 0.8)
                self.assertIn("error", res)

    def test_set_opacity_clamps_int_and_negative_zero(self) -> None:
        api, _, _ = self._make_api(None)
        self.assertEqual(api.set_opacity(0), {"ok": True, "opacity": app_main.MIN_WINDOW_OPACITY})
        self.assertEqual(api.set_opacity(-0.0), {"ok": True, "opacity": app_main.MIN_WINDOW_OPACITY})
        self.assertEqual(api.set_opacity(1), {"ok": True, "opacity": 1.0})
        self.assertEqual(api.set_opacity(5), {"ok": True, "opacity": 1.0})
        self.assertEqual(api.set_opacity(-10), {"ok": True, "opacity": app_main.MIN_WINDOW_OPACITY})

    def test_extract_hwnd_validation(self) -> None:
        self.assertIsNone(app_main._extract_hwnd(None))
        self.assertIsNone(app_main._extract_hwnd(_FakeWindow(None)))
        self.assertIsNone(app_main._extract_hwnd(_FakeWindow(_FakeNative(0))))
        self.assertIsNone(app_main._extract_hwnd(_FakeWindow(_FakeNative(-5))))

        bad_win = _FakeWindow(MagicMock(Handle=True))
        self.assertIsNone(app_main._extract_hwnd(bad_win))
        self.assertEqual(app_main._extract_hwnd(_FakeWindow(_FakeNative(42))), 42)

        int_win = _FakeWindow(MagicMock(Handle=99))
        self.assertEqual(app_main._extract_hwnd(int_win), 99)

    def test_closing_state_guards_api_calls(self) -> None:
        win = _FakeWindow(_FakeNative(0x1234))
        api, state, dwm_mock = self._make_api(win)
        state["closing"] = True

        self.assertFalse(api.set_on_top(True)["ok"])
        self.assertFalse(api.set_opacity(0.5)["ok"])
        self.assertFalse(win.on_top)
        api.set_theme("#112233", True, "#ffffff")
        dwm_mock.assert_not_called()

    def test_set_theme_preserved(self) -> None:
        reader = _FakeWindow()
        remote = _FakeWindow()
        api, _, dwm_mock = self._make_api(reader, remote)

        api.set_theme("not-a-color", True, "#ffffff")
        dwm_mock.assert_not_called()

        api.set_theme("#0f172a", True, "#e2e8f0")
        self.assertEqual(dwm_mock.call_count, 2)
        self.assertEqual(dwm_mock.call_args_list[0].args, (reader, "#0f172a", True, "#e2e8f0"))
        self.assertEqual(dwm_mock.call_args_list[1].args, (remote, "#0f172a", True, "#e2e8f0"))

    def test_api_exposes_only_expected_public_methods(self) -> None:
        api, _, _ = self._make_api(_FakeWindow())
        public_attrs = sorted(name for name in dir(api) if not name.startswith("_"))
        self.assertEqual(
            public_attrs,
            ["get_window_state", "save_script_file", "set_on_top", "set_opacity", "set_theme"],
        )

    def test_save_script_file_imports_webview_and_writes_md(self) -> None:
        import tempfile
        from pathlib import Path
        win = _FakeWindow()
        api, _, _ = self._make_api(win)
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "my-talk"
            win.create_file_dialog = MagicMock(return_value=str(out_path))
            res = api.save_script_file("my-talk.txt", "# Hello\n\nWorld")
            self.assertTrue(res["ok"])
            self.assertTrue(res["path"].endswith(".md"))
            self.assertEqual(Path(res["path"]).read_text(encoding="utf-8"), "# Hello\n\nWorld")

    def test_cross_thread_marshaling_uses_begin_invoke_and_never_runs_on_caller(self) -> None:
        native = _FakeNative(0x4321)
        native.InvokeRequired = True
        native.IsDisposed = False
        native.Disposing = False
        dispatched = []
        native.BeginInvoke = MagicMock(side_effect=lambda action: dispatched.append(action))
        win = _FakeWindow(native)
        api, _, _ = self._make_api(win)

        fake_system = MagicMock()
        fake_system.Action = lambda fn: fn

        with patch.dict("sys.modules", {"System": fake_system}):
            res_top = api.set_on_top(True)
            res_op = api.set_opacity(0.6)

        self.assertEqual(res_top, {"ok": True, "onTop": True})
        self.assertEqual(res_op, {"ok": True, "opacity": 0.6})
        # Must enqueue asynchronously rather than touching win.on_top on caller thread.
        self.assertFalse(win.on_top)
        self.assertEqual(len(dispatched), 2)

        # If BeginInvoke throws while InvokeRequired=True, must NOT fall through cross-thread.
        native.BeginInvoke = MagicMock(side_effect=RuntimeError("disposed"))
        with patch.dict("sys.modules", {"System": fake_system}):
            api.set_on_top(False)
        self.assertFalse(win.on_top)


if __name__ == "__main__":
    unittest.main()
