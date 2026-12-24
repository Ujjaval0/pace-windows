"""Native Windows PyWebView shell and CLI entry point for Pace."""

from __future__ import annotations

import argparse
import asyncio
import ctypes
import inspect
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
        if getattr(control, "InvokeRequired", False):
            import System  # type: ignore[import-not-found]

            control.BeginInvoke(System.Action(fn))
            return
    except Exception:
        pass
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
    }
    state_lock = threading.Lock()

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

    hex_color_re = re.compile(r"^#[0-9a-fA-F]{6}$")

    class PaceApi:
        def set_theme(self, bg_hex: str, is_dark: bool, text_hex: str = "#18181b") -> None:
            bg = str(bg_hex)
            txt = str(text_hex)
            if not hex_color_re.fullmatch(bg) or not hex_color_re.fullmatch(txt):
                return
            _apply_dwm_theme(reader_win, bg, bool(is_dark), txt)
            with state_lock:
                rw = state["remote"]
            if rw is not None:
                _apply_dwm_theme(rw, bg, bool(is_dark), txt)

    reader_kwargs = _create_window_kwargs(
        webview.create_window,
        title="Pace",
        url=home_url,
        width=1120,
        height=740,
        min_size=(520, 420),
        icon_file=icon_file,
    )
    reader_kwargs["js_api"] = PaceApi()
    reader_win = webview.create_window(**reader_kwargs)

    def _on_reader_loaded() -> None:
        _attach_webview2_handlers(reader_win, allow_mic=True)
        _apply_dwm_theme(reader_win, "#f6f4ef", False, "#18181b")

    def _on_reader_closed() -> None:
        with state_lock:
            state["closing"] = True
            remote_win = state["remote"]
            state["remote"] = None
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
