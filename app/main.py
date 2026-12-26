"""Native Windows PyWebView shell and CLI entry point for Pace."""

from __future__ import annotations

import argparse
import asyncio
import ctypes
import inspect
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import urllib.parse
import webbrowser
from typing import Any

# Support direct execution (`python app/main.py`) as well as `python -m app.main`.
if __package__ in (None, ""):
    _repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if _repo_root not in sys.path:
        sys.path.insert(0, _repo_root)

from app import paths  # noqa: E402
from app.server import run_server  # noqa: E402

DEFAULT_APP_PORT = 18769
DEFAULT_DEV_PORT = 8769
WINDOW_BG = "#f6f4ef"
MIN_WINDOW_OPACITY = 0.35
MAX_WINDOW_OPACITY = 1.0

# Win32 constants for always-on-top and layered window opacity
_GWL_EXSTYLE = -20
_WS_EX_LAYERED = 0x00080000
_LWA_ALPHA = 0x00000002
_HWND_TOPMOST = -1
_HWND_NOTOPMOST = -2
_SWP_NOSIZE = 0x0001
_SWP_NOMOVE = 0x0002
_SWP_NOACTIVATE = 0x0010
_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def _extract_hwnd(win: Any) -> int | None:
    """Return the native window handle as a positive int, or None if unavailable."""
    native = getattr(win, "native", None)
    if native is None:
        return None
    handle = getattr(native, "Handle", None)
    if handle is None:
        return None
    try:
        to_int64 = getattr(handle, "ToInt64", None)
        if callable(to_int64):
            val = int(to_int64())
        elif isinstance(handle, int) and not isinstance(handle, bool):
            val = handle
        else:
            return None
        return val if val > 0 else None
    except Exception:
        return None


def _validate_opacity(opacity: Any) -> float:
    """Validate and clamp window opacity to [MIN_WINDOW_OPACITY, MAX_WINDOW_OPACITY]."""
    if isinstance(opacity, bool) or not isinstance(opacity, (int, float)):
        raise ValueError("Opacity must be a finite number")
    try:
        value = float(opacity)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("Opacity must be a finite number") from exc
    if not math.isfinite(value):
        raise ValueError("Opacity must be a finite number")
    return max(MIN_WINDOW_OPACITY, min(MAX_WINDOW_OPACITY, value))


def _apply_on_top(win: Any, enabled: bool) -> bool:
    """Toggle always-on-top on the UI thread via BeginInvoke when required."""
    if win is None:
        return False

    def _do_apply() -> bool:
        applied = False
        try:
            win.on_top = enabled
            applied = True
        except Exception:
            pass

        if sys.platform == "win32":
            hwnd = _extract_hwnd(win)
            if hwnd is not None:
                try:
                    user32 = ctypes.windll.user32
                    insert_after = ctypes.c_void_p(_HWND_TOPMOST if enabled else _HWND_NOTOPMOST)
                    flags = ctypes.c_uint(_SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOACTIVATE)
                    ok = bool(
                        user32.SetWindowPos(
                            ctypes.c_void_p(hwnd),
                            insert_after,
                            ctypes.c_int(0),
                            ctypes.c_int(0),
                            ctypes.c_int(0),
                            ctypes.c_int(0),
                            flags,
                        )
                    )
                    if ok:
                        applied = True
                except Exception:
                    pass
        return applied

    native = getattr(win, "native", None)
    if native is not None and getattr(native, "InvokeRequired", False):
        _invoke_on_ui(native, _do_apply)
        return True
    return _do_apply()


def _apply_opacity(win: Any, opacity: float) -> bool:
    """Apply clamped window opacity on the UI thread via BeginInvoke when required."""
    if win is None:
        return False
    clamped = _validate_opacity(opacity)

    def _do_apply() -> bool:
        applied = False

        if sys.platform == "win32":
            hwnd = _extract_hwnd(win)
            if hwnd is not None:
                try:
                    user32 = ctypes.windll.user32
                    hwnd_p = ctypes.c_void_p(hwnd)
                    ex_style = int(user32.GetWindowLongW(hwnd_p, ctypes.c_int(_GWL_EXSTYLE)))
                    if clamped >= 1.0 and not (ex_style & _WS_EX_LAYERED):
                        applied = True
                    else:
                        if not (ex_style & _WS_EX_LAYERED):
                            user32.SetWindowLongW(
                                hwnd_p,
                                ctypes.c_int(_GWL_EXSTYLE),
                                ctypes.c_long(ex_style | _WS_EX_LAYERED),
                            )
                        alpha = max(0, min(255, int(round(clamped * 255))))
                        ok = bool(
                            user32.SetLayeredWindowAttributes(
                                hwnd_p,
                                ctypes.c_uint32(0),
                                ctypes.c_ubyte(alpha),
                                ctypes.c_uint32(_LWA_ALPHA),
                            )
                        )
                        if ok:
                            applied = True
                except Exception:
                    pass

        if not applied:
            native_obj = getattr(win, "native", None)
            if native_obj is not None and hasattr(native_obj, "Opacity"):
                try:
                    native_obj.Opacity = clamped
                    applied = True
                except Exception:
                    pass

        return applied

    native = getattr(win, "native", None)
    if native is not None and getattr(native, "InvokeRequired", False):
        _invoke_on_ui(native, _do_apply)
        return True
    return _do_apply()


class PaceApi:
    """PyWebView JavaScript API bridge for native Pace window controls."""

    def __init__(
        self,
        get_reader_win: Any,
        get_remote_win: Any,
        apply_dwm_theme: Any,
        state: dict[str, Any],
        state_lock: threading.Lock,
    ) -> None:
        self._get_reader_win = get_reader_win
        self._get_remote_win = get_remote_win
        self._apply_dwm_theme = apply_dwm_theme
        self._state = state
        self._state_lock = state_lock

    def set_theme(self, bg_hex: str, is_dark: bool, text_hex: str = "#18181b") -> None:
        bg = str(bg_hex)
        txt = str(text_hex)
        if not _HEX_COLOR_RE.fullmatch(bg) or not _HEX_COLOR_RE.fullmatch(txt):
            return
        with self._state_lock:
            if self._state.get("closing"):
                return
        reader_win = self._get_reader_win()
        if reader_win is not None:
            self._apply_dwm_theme(reader_win, bg, bool(is_dark), txt)
        remote_win = self._get_remote_win()
        if remote_win is not None:
            self._apply_dwm_theme(remote_win, bg, bool(is_dark), txt)

    def set_on_top(self, enabled: bool) -> dict[str, Any]:
        if not isinstance(enabled, bool):
            with self._state_lock:
                current = bool(self._state.get("on_top", False))
            return {
                "ok": False,
                "error": "enabled must be a boolean",
                "onTop": current,
            }
        with self._state_lock:
            if self._state.get("closing"):
                current = bool(self._state.get("on_top", False))
                return {
                    "ok": False,
                    "error": "window is closing",
                    "onTop": current,
                }
            self._state["on_top"] = enabled
        _apply_on_top(self._get_reader_win(), enabled)
        remote_win = self._get_remote_win()
        if remote_win is not None:
            _apply_on_top(remote_win, enabled)
        return {"ok": True, "onTop": enabled}

    def set_opacity(self, opacity: float) -> dict[str, Any]:
        try:
            clamped = _validate_opacity(opacity)
        except ValueError as exc:
            with self._state_lock:
                current = float(self._state.get("opacity", MAX_WINDOW_OPACITY))
            return {
                "ok": False,
                "error": str(exc),
                "opacity": current,
            }
        with self._state_lock:
            if self._state.get("closing"):
                current = float(self._state.get("opacity", MAX_WINDOW_OPACITY))
                return {
                    "ok": False,
                    "error": "window is closing",
                    "opacity": current,
                }
            self._state["opacity"] = clamped
        _apply_opacity(self._get_reader_win(), clamped)
        return {"ok": True, "opacity": clamped}

    def get_window_state(self) -> dict[str, Any]:
        with self._state_lock:
            return {
                "onTop": bool(self._state.get("on_top", False)),
                "opacity": float(self._state.get("opacity", MAX_WINDOW_OPACITY)),
            }

    def save_script_file(self, filename: str, content: str) -> dict[str, Any]:
        """Open a native Save As dialog and write the script as UTF-8 Markdown (.md)."""
        if not isinstance(filename, str) or not isinstance(content, str):
            return {"ok": False, "error": "Invalid file payload"}
        if len(content) > 500_000:
            return {"ok": False, "error": "Script too large to export"}
        reader_win = self._get_reader_win()
        if reader_win is None:
            return {"ok": False, "error": "Window not ready"}

        base = os.path.basename(filename.replace("\\", "/")).strip()
        stem = os.path.splitext(base)[0].strip() or "pace-script"
        safe_stem = "".join(ch if ch.isalnum() or ch in "-_ " else "-" for ch in stem).strip(" -_") or "pace-script"
        default_name = f"{safe_stem}.md"

        try:
            import webview as _webview
            dialog_type = getattr(getattr(_webview, "FileDialog", None), "SAVE", None)
            if dialog_type is None:
                dialog_type = _webview.SAVE_DIALOG
            result = reader_win.create_file_dialog(
                dialog_type,
                save_filename=default_name,
                file_types=("Markdown files (*.md)", "All files (*.*)"),
            )
        except Exception as exc:
            return {"ok": False, "error": f"Could not open save dialog: {exc}"}

        if not result:
            return {"ok": True, "cancelled": True}

        target = result[0] if isinstance(result, (list, tuple)) else result
        if not target or not isinstance(target, str):
            return {"ok": True, "cancelled": True}
        if not target.lower().endswith(".md"):
            target = f"{target}.md"

        try:
            from pathlib import Path as _Path
            _Path(target).write_text(content, encoding="utf-8")
        except OSError as exc:
            return {"ok": False, "error": f"Could not save file: {exc}"}
        return {"ok": True, "path": target, "filename": os.path.basename(target)}


def _ensure_std_streams() -> None:
    """Prevent crashes when stdout/stderr are None under PyInstaller --noconsole."""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")


def _safe_print(*args: Any, file: Any = None, **kwargs: Any) -> None:
    target = sys.stdout if file is None else file
    if target is None:
        return
    try:
        print(*args, file=target, **kwargs)
    except (OSError, ValueError):
        pass


def _show_error(title: str, message: str) -> None:
    _safe_print(f"{title}: {message}", file=sys.stderr, flush=True)
    if sys.platform == "win32":
        try:
            ctypes.windll.user32.MessageBoxW(0, message, title, 0x10)
        except Exception:
            pass


def _is_same_origin(uri: str, expected_origin: str) -> bool:
    if not uri:
        return False
    parsed = urllib.parse.urlsplit(uri)
    expected = urllib.parse.urlsplit(expected_origin)
    return (
        parsed.scheme.lower() == expected.scheme.lower()
        and (parsed.hostname or "").lower() == (expected.hostname or "").lower()
        and parsed.port == expected.port
    )


def _is_remote_url(uri: str, expected_origin: str) -> bool:
    if not _is_same_origin(uri, expected_origin):
        return False
    parsed = urllib.parse.urlsplit(uri)
    return parsed.path in ("", "/") and parsed.fragment == "remote"


class _ServerThread:
    """Runs the asyncio backend server on a dedicated background daemon thread."""

    def __init__(self, host: str, port: int) -> None:
        self.host = host
        self.port = port
        self.ready_event = threading.Event()
        self.error: BaseException | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop_event: asyncio.Event | None = None
        self._thread = threading.Thread(
            target=self._run,
            name="pace-server",
            daemon=True,
        )

    def start(self) -> None:
        self._thread.start()

    def wait_ready(self, timeout: float = 20.0) -> bool:
        return self.ready_event.wait(timeout=timeout)

    def _run(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        stop_event = asyncio.Event()
        self._stop_event = stop_event

        def on_ready(*_args: Any, **_kwargs: Any) -> None:
            self.ready_event.set()

        try:
            loop.run_until_complete(
                run_server(
                    host=self.host,
                    port=self.port,
                    stop_event=stop_event,
                    ready_cb=on_ready,
                )
            )
        except asyncio.CancelledError:
            pass
        except BaseException as exc:
            self.error = exc
            self.ready_event.set()
        finally:
            try:
                pending = [t for t in asyncio.all_tasks(loop) if not t.done()]
                for task in pending:
                    task.cancel()
                if pending:
                    loop.run_until_complete(
                        asyncio.gather(*pending, return_exceptions=True)
                    )
                loop.run_until_complete(loop.shutdown_asyncgens())
            except Exception:
                pass
            loop.close()

    def stop(self, timeout: float = 4.0) -> None:
        loop = self._loop
        stop_event = self._stop_event
        if loop is not None and stop_event is not None and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(stop_event.set)
            except RuntimeError:
                pass
        if self._thread.is_alive():
            self._thread.join(timeout=timeout)

    @property
    def is_alive(self) -> bool:
        return self._thread.is_alive()


def _format_server_error(port: int, exc: BaseException | None) -> str:
    if isinstance(exc, OSError):
        return (
            f"Could not start Pace's local server on port {port}.\n"
            f"Make sure no other copy of Pace is running.\n\nDetails: {exc}"
        )
    if exc is not None:
        return f"Could not start Pace's local server on port {port}.\n\nDetails: {exc}"
    return (
        f"Timed out waiting for Pace's local server on port {port}. "
        "Close any other running copy of Pace and try again."
    )


def _find_chromium_app_browser() -> str | None:
    candidates = [
        "msedge",
        "chrome",
    ]
    for name in candidates:
        found = shutil.which(name)
        if found:
            return found

    if sys.platform == "win32":
        program_dirs = [
            os.environ.get("ProgramFiles(x86)", ""),
            os.environ.get("ProgramFiles", ""),
            os.environ.get("LocalAppData", ""),
        ]
        relative_paths = [
            r"Microsoft\Edge\Application\msedge.exe",
            r"Google\Chrome\Application\chrome.exe",
        ]
        for base in program_dirs:
            if not base:
                continue
            for rel in relative_paths:
                candidate = os.path.join(base, rel)
                if os.path.isfile(candidate):
                    return candidate
    return None


def _run_headless(port: int) -> int:
    origin = f"http://127.0.0.1:{port}"
    stop_event = asyncio.Event()

    def on_ready(*_args: Any, **_kwargs: Any) -> None:
        _safe_print(f"Pace is ready at {origin}", flush=True)

    async def _runner() -> None:
        await run_server(
            host="127.0.0.1",
            port=port,
            stop_event=stop_event,
            ready_cb=on_ready,
        )

    try:
        asyncio.run(_runner())
        return 0
    except KeyboardInterrupt:
        return 0
    except BaseException as exc:
        _safe_print(_format_server_error(port, exc), file=sys.stderr, flush=True)
        return 1


def _run_browser(port: int) -> int:
    origin = f"http://127.0.0.1:{port}"
    server = _ServerThread("127.0.0.1", port)
    server.start()
    if not server.wait_ready(timeout=20.0) or server.error is not None:
        _show_error("Pace could not start", _format_server_error(port, server.error))
        server.stop()
        return 1

    url = f"{origin}/"
    _safe_print(f"Pace is ready at {origin}", flush=True)
    browser_exe = _find_chromium_app_browser()
    try:
        if browser_exe:
            subprocess.Popen([browser_exe, f"--app={url}"])
        else:
            webbrowser.open(url)
        _safe_print("Press Ctrl+C to stop Pace.", flush=True)
        while server.is_alive:
            server._thread.join(timeout=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.stop()
    return 0


def _invoke_on_ui(control: Any, fn: Any) -> None:
    try:
        if getattr(control, "IsDisposed", False) or getattr(control, "Disposing", False):
            return
        if getattr(control, "InvokeRequired", False):
            try:
                import System  # type: ignore[import-not-found]
            except ImportError:
                fn()
                return
            control.BeginInvoke(System.Action(fn))
            return
    except Exception:
        # Never fall back to executing WinForms/Win32 UI calls cross-thread.
        if getattr(control, "InvokeRequired", False):
            return
    fn()


def _create_window_kwargs(
    create_window_fn: Any,
    title: str,
    url: str,
    width: int,
    height: int,
    min_size: tuple[int, int],
    icon_file: str | None,
) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "title": title,
        "url": url,
        "width": width,
        "height": height,
        "min_size": min_size,
        "background_color": WINDOW_BG,
    }
    try:
        params = inspect.signature(create_window_fn).parameters
        if icon_file and "icon" in params:
            kwargs["icon"] = icon_file
    except (TypeError, ValueError):
        pass
    return kwargs


def _start_webview_kwargs(
    start_fn: Any,
    storage_path: str,
    icon_file: str | None,
) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "gui": "edgechromium",
        "private_mode": False,
        "storage_path": storage_path,
    }
    try:
        params = inspect.signature(start_fn).parameters
        if icon_file and "icon" in params:
            kwargs["icon"] = icon_file
    except (TypeError, ValueError):
        pass
    return kwargs


def _run_app(port: int) -> int:
    try:
        import webview  # type: ignore[import-not-found]
    except ImportError as exc:
        _show_error(
            "Pace could not start",
            "pywebview is not installed. Run scripts\\setup.ps1 first.\n\n"
            f"Details: {exc}",
        )
        return 1

    origin = f"http://127.0.0.1:{port}"
    home_url = f"{origin}/"
    remote_url = f"{origin}/#remote"

    storage_dir = paths.user_data_dir()
    storage_dir.mkdir(parents=True, exist_ok=True)
    ico = paths.icon_path()
    icon_file = str(ico) if ico.is_file() else None

    server = _ServerThread("127.0.0.1", port)
    server.start()
    if not server.wait_ready(timeout=20.0) or server.error is not None:
        _show_error("Pace could not start", _format_server_error(port, server.error))
        server.stop()
        return 1

    state: dict[str, Any] = {
        "remote": None,
        "remote_opening": False,
        "closing": False,
        "hooked": set(),
        "on_top": False,
        "opacity": MAX_WINDOW_OPACITY,
    }
    state_lock = threading.Lock()
    reader_holder: dict[str, Any] = {"win": None}

    def _bring_to_front(win: Any) -> None:
        try:
            win.restore()
        except Exception:
            pass
        try:
            win.show()
        except Exception:
            pass
        try:
            native = getattr(win, "native", None)
            if native is not None:
                def _activate() -> None:
                    try:
                        native.Activate()
                        native.BringToFront()
                    except Exception:
                        pass

                _invoke_on_ui(native, _activate)
        except Exception:
            pass

    def _attach_webview2_handlers(win: Any, allow_mic: bool) -> None:
        try:
            native = getattr(win, "native", None)
            if native is None:
                return

            def _bind() -> None:
                try:
                    wv_ctrl = getattr(native, "webview", None)
                    core = getattr(wv_ctrl, "CoreWebView2", None)
                    if core is None:
                        return
                    core_key = id(core)
                    with state_lock:
                        if core_key in state["hooked"]:
                            return
                        state["hooked"].add(core_key)

                    if allow_mic:
                        def _on_permission(_sender: Any, args: Any) -> None:
                            try:
                                kind_str = str(getattr(args, "PermissionKind", ""))
                                uri = str(getattr(args, "Uri", "") or "")
                                if (
                                    ("Microphone" in kind_str or "Camera" in kind_str)
                                    and _is_same_origin(uri, origin)
                                ):
                                    perm_state = getattr(args, "State", None)
                                    allow_val = getattr(type(perm_state), "Allow", None)
                                    if allow_val is not None:
                                        args.State = allow_val
                            except Exception:
                                pass

                        core.PermissionRequested += _on_permission

                    def _on_new_window(_sender: Any, args: Any) -> None:
                        try:
                            uri = str(getattr(args, "Uri", "") or "")
                            if _is_remote_url(uri, origin):
                                args.Handled = True
                                threading.Thread(
                                    target=_open_remote_window,
                                    daemon=True,
                                ).start()
                                return

                            args.Handled = True
                            parsed = urllib.parse.urlsplit(uri)
                            if parsed.scheme.lower() in ("http", "https") and not _is_same_origin(uri, origin):
                                webbrowser.open(uri)
                        except Exception:
                            pass

                    core.NewWindowRequested += _on_new_window

                    def _on_navigation(_sender: Any, args: Any) -> None:
                        try:
                            uri = str(getattr(args, "Uri", "") or "")
                            if not uri:
                                return
                            lower = uri.lower()
                            if lower == "about:blank" or _is_same_origin(uri, origin):
                                return
                            args.Cancel = True
                            parsed = urllib.parse.urlsplit(uri)
                            if parsed.scheme.lower() in ("http", "https"):
                                webbrowser.open(uri)
                        except Exception:
                            pass

                    core.NavigationStarting += _on_navigation
                except Exception:
                    pass

            _invoke_on_ui(native, _bind)
        except Exception:
            pass

    def _open_remote_window() -> None:
        with state_lock:
            if state["closing"] or state["remote_opening"]:
                return
            existing = state["remote"]
            if existing is None:
                state["remote_opening"] = True
        if existing is not None:
            try:
                if existing in webview.windows:
                    _bring_to_front(existing)
                    return
            except Exception:
                pass
            with state_lock:
                if state["remote"] is existing:
                    state["remote"] = None
                if state["closing"] or state["remote_opening"]:
                    return
                state["remote_opening"] = True

        try:
            remote_kwargs = _create_window_kwargs(
                webview.create_window,
                title="Pace Remote",
                url=remote_url,
                width=680,
                height=740,
                min_size=(460, 420),
                icon_file=icon_file,
            )
            remote_win = webview.create_window(**remote_kwargs)
            with state_lock:
                state["remote"] = remote_win
                state["remote_opening"] = False

            def _on_remote_loaded() -> None:
                _attach_webview2_handlers(remote_win, allow_mic=False)
                _apply_dwm_theme(remote_win, "#f6f4ef", False, "#18181b")
                with state_lock:
                    keep_on_top = bool(state.get("on_top", False))
                if keep_on_top:
                    _apply_on_top(remote_win, True)
                _bring_to_front(remote_win)

            def _on_remote_closed() -> None:
                with state_lock:
                    if state["remote"] is remote_win:
                        state["remote"] = None

            remote_win.events.loaded += _on_remote_loaded
            remote_win.events.closed += _on_remote_closed
        except Exception:
            with state_lock:
                state["remote_opening"] = False

    def _apply_dwm_theme(win, bg_hex: str = "#f6f4ef", is_dark: bool = False, text_hex: str = "#18181b") -> None:
        if sys.platform != "win32":
            return
        try:
            native = getattr(win, "native", None)
            if native is None:
                return

            def _do_theme() -> None:
                try:
                    handle = native.Handle.ToInt64()
                    dwmapi = ctypes.windll.dwmapi

                    def _colorref(hex_str: str) -> int:
                        h = hex_str.lstrip("#")
                        if len(h) != 6:
                            raise ValueError(f"Invalid hex color: {hex_str}")
                        r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
                        return r | (g << 8) | (b << 16)

                    dark_val = ctypes.c_int(1 if is_dark else 0)
                    dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(handle), 20, ctypes.byref(dark_val), ctypes.sizeof(dark_val))
                    cap_val = ctypes.c_int(_colorref(bg_hex))
                    dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(handle), 35, ctypes.byref(cap_val), ctypes.sizeof(cap_val))
                    txt_val = ctypes.c_int(_colorref(text_hex))
                    dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(handle), 36, ctypes.byref(txt_val), ctypes.sizeof(txt_val))
                except Exception:
                    pass

            _invoke_on_ui(native, _do_theme)
        except Exception:
            pass

    def _get_reader_win() -> Any:
        with state_lock:
            return reader_holder["win"]

    def _get_remote_win() -> Any:
        with state_lock:
            return state["remote"]

    reader_kwargs = _create_window_kwargs(
        webview.create_window,
        title="Pace",
        url=home_url,
        width=1120,
        height=740,
        min_size=(520, 420),
        icon_file=icon_file,
    )
    reader_kwargs["js_api"] = PaceApi(
        get_reader_win=_get_reader_win,
        get_remote_win=_get_remote_win,
        apply_dwm_theme=_apply_dwm_theme,
        state=state,
        state_lock=state_lock,
    )
    reader_win = webview.create_window(**reader_kwargs)
    with state_lock:
        reader_holder["win"] = reader_win

    def _on_reader_loaded() -> None:
        _attach_webview2_handlers(reader_win, allow_mic=True)
        _apply_dwm_theme(reader_win, "#f6f4ef", False, "#18181b")

    def _on_reader_closed() -> None:
        with state_lock:
            state["closing"] = True
            remote_win = state["remote"]
            state["remote"] = None
            reader_holder["win"] = None
            state["on_top"] = False
            state["opacity"] = MAX_WINDOW_OPACITY
            state["hooked"].clear()
        if remote_win is not None:
            try:
                remote_win.destroy()
            except Exception:
                pass
        server.stop()

    reader_win.events.loaded += _on_reader_loaded
    reader_win.events.closed += _on_reader_closed

    start_kwargs = _start_webview_kwargs(
        webview.start,
        storage_path=str(storage_dir),
        icon_file=icon_file,
    )

    try:
        webview.start(**start_kwargs)
        return 0
    except KeyboardInterrupt:
        return 0
    except Exception as exc:
        _show_error(
            "Pace could not start",
            "Could not open the Pace window (Microsoft Edge WebView2 is required).\n\n"
            f"Details: {exc}",
        )
        return 1
    finally:
        with state_lock:
            state["closing"] = True
            state["remote"] = None
            reader_holder["win"] = None
            state["on_top"] = False
            state["opacity"] = MAX_WINDOW_OPACITY
            state["hooked"].clear()
        server.stop()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Pace voice-following teleprompter")
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="Local loopback port (default: 18769 for app, 8769 for --browser/--headless)",
    )
    parser.add_argument(
        "--browser",
        action="store_true",
        help="Start the server and open Pace in Edge/Chrome app mode",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        help="Run the local server without opening a window",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    _ensure_std_streams()
    args = parse_args(argv)
    if args.port is not None:
        port = args.port
    elif args.headless or args.browser:
        port = DEFAULT_DEV_PORT
    else:
        port = DEFAULT_APP_PORT

    if args.headless:
        return _run_headless(port)
    if args.browser:
        return _run_browser(port)
    return _run_app(port)


if __name__ == "__main__":
    raise SystemExit(main())
