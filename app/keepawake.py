"""Cross-platform display/system keep-awake helper."""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import threading

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002
ES_KEEP_AWAKE = ES_CONTINUOUS | ES_DISPLAY_REQUIRED | ES_SYSTEM_REQUIRED


class KeepAwake:
    """Prevent display sleep while active (Windows SetThreadExecutionState / macOS caffeinate)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._proc: subprocess.Popen | None = None
        self._active = False

    def _win_worker(self) -> None:
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        kernel32.SetThreadExecutionState(ES_KEEP_AWAKE)
        try:
            while not self._stop.wait(timeout=30.0):
                kernel32.SetThreadExecutionState(ES_KEEP_AWAKE)
        finally:
            kernel32.SetThreadExecutionState(ES_CONTINUOUS)

    def start(self) -> "KeepAwake":
        with self._lock:
            if self._active:
                return self
            self._stop.clear()
            self._active = True
            if sys.platform == "win32":
                self._thread = threading.Thread(
                    target=self._win_worker,
                    name="pace-keepawake",
                    daemon=True,
                )
                self._thread.start()
            elif sys.platform == "darwin":
                try:
                    self._proc = subprocess.Popen(
                        ["/usr/bin/caffeinate", "-d", "-w", str(os.getpid())],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                except OSError:
                    self._proc = None
            return self

    def stop(self) -> None:
        with self._lock:
            if not self._active:
                return
            self._active = False
            self._stop.set()
            thread = self._thread
            self._thread = None
            proc = self._proc
            self._proc = None

        if thread is not None:
            thread.join(timeout=2.0)
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                proc.kill()

    def __enter__(self) -> "KeepAwake":
        return self.start()

    def __exit__(self, exc_type, exc, tb) -> None:
        self.stop()

    async def __aenter__(self) -> "KeepAwake":
        return self.start()

    async def __aexit__(self, exc_type, exc, tb) -> None:
        self.stop()
