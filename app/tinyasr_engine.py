"""Python ctypes wrapper around the native TinyASR C API (tinyasr.dll)."""

from __future__ import annotations

import array
import ctypes
import gzip
import json
import threading
from pathlib import Path
from typing import Any


class TinyAsrError(RuntimeError):
    """Raised when TinyASR fails to load or initialize."""


def _read_model_bytes(path: Path) -> bytes:
    """Read raw model bytes from *path*, decompressing ``.gz`` transparently."""
    raw = path.read_bytes()
    if path.suffix.lower() == ".gz":
        return gzip.decompress(raw)
    return raw


def _normalize_text(text: str) -> str:
    return " ".join(text.strip().lower().split())


def _words_text(items: Any) -> str:
    if not isinstance(items, list):
        return ""
    parts: list[str] = []
    for item in items:
        if isinstance(item, dict):
            w = item.get("text")
            if isinstance(w, str) and w.strip():
                parts.append(w.strip())
        elif isinstance(item, str) and item.strip():
            parts.append(item.strip())
    return " ".join(parts)


class TinyAsrStream:
    """Per-connection streaming TinyASR session state."""

    def __init__(self, handle: int, lang: str) -> None:
        self.handle: int | None = handle
        self.lang = lang
        self.committed: list[str] = []
        self.partial: str = ""
        self.last_text: str = ""
        self.pending_final: bool = False
        self.pending_pcm = bytearray()

    def current_text(self) -> str:
        parts = list(self.committed)
        if self.partial:
            parts.append(self.partial)
        return _normalize_text(" ".join(parts))

    def clear_utterance(self) -> None:
        self.committed.clear()
        self.partial = ""
        self.last_text = ""
        self.pending_final = False


class TinyAsrRecognizer:
    """Thread-safe holder around a loaded ``tinyasr_models`` instance.

    Note: ``tinyasr_models`` is safe to serve multiple sessions, while each
    ``tinyasr_session`` is not thread-safe by itself. Pace's server runs decode
    calls on a single-worker executor.
    """

    def __init__(
        self,
        dll_path: Path,
        asr_path: Path,
        vad_path: Path,
        *,
        lang: str = "en",
        num_threads: int = 1,
        beam: int = 1,
    ) -> None:
        if not dll_path.is_file():
            raise TinyAsrError(f"TinyASR library not found: {dll_path}")
        if not asr_path.is_file():
            raise TinyAsrError(f"TinyASR model file not found: {asr_path}")
        if not vad_path.is_file():
            raise TinyAsrError(f"TinyASR VAD file not found: {vad_path}")

        self._lock = threading.RLock()
        self._closed = False
        self._beam = max(1, int(beam))
        self._requested_lang = (lang or "en").strip() or "en"

        lib = ctypes.CDLL(str(dll_path))
        self._bind_api(lib)
        self._lib = lib

        asr_bytes = _read_model_bytes(asr_path)
        vad_bytes = _read_model_bytes(vad_path)
        err = ctypes.create_string_buffer(512)
        handle = lib.tinyasr_load(
            asr_bytes,
            len(asr_bytes),
            vad_bytes,
            len(vad_bytes),
            err,
            len(err),
        )
        if not handle:
            msg = err.value.decode("utf-8", errors="replace").strip() or "unknown error"
            raise TinyAsrError(f"Could not load TinyASR model: {msg}")

        self._models: int | None = int(handle)
        if num_threads and num_threads > 1:
            lib.tinyasr_set_threads(self._models, int(num_threads))

        count = int(lib.tinyasr_lang_count(self._models))
        self.languages: list[str] = []
        for idx in range(count):
            raw = lib.tinyasr_lang(self._models, idx)
            if raw:
                self.languages.append(raw.decode("utf-8", errors="replace"))
        self.chunk_ms = int(lib.tinyasr_chunk_ms(self._models))

        self.lang = self._pick_language(self._requested_lang)

    @staticmethod
    def _bind_api(lib: ctypes.CDLL) -> None:
        lib.tinyasr_version.argtypes = []
        lib.tinyasr_version.restype = ctypes.c_uint32

        lib.tinyasr_load.argtypes = [
            ctypes.c_char_p,
            ctypes.c_size_t,
            ctypes.c_char_p,
            ctypes.c_size_t,
            ctypes.c_char_p,
            ctypes.c_size_t,
        ]
        lib.tinyasr_load.restype = ctypes.c_void_p

        lib.tinyasr_free.argtypes = [ctypes.c_void_p]
        lib.tinyasr_free.restype = None

        lib.tinyasr_chunk_ms.argtypes = [ctypes.c_void_p]
        lib.tinyasr_chunk_ms.restype = ctypes.c_uint32

        lib.tinyasr_lang_count.argtypes = [ctypes.c_void_p]
        lib.tinyasr_lang_count.restype = ctypes.c_uint32

        lib.tinyasr_lang.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        lib.tinyasr_lang.restype = ctypes.c_char_p

        lib.tinyasr_set_threads.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        lib.tinyasr_set_threads.restype = None

        lib.tinyasr_session_new.argtypes = [
            ctypes.c_void_p,
            ctypes.c_char_p,
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_size_t,
        ]
        lib.tinyasr_session_new.restype = ctypes.c_void_p

        lib.tinyasr_session_push.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_float),
            ctypes.c_size_t,
        ]
        lib.tinyasr_session_push.restype = ctypes.c_char_p

        lib.tinyasr_session_finish.argtypes = [ctypes.c_void_p]
        lib.tinyasr_session_finish.restype = ctypes.c_char_p

        lib.tinyasr_session_set_context.argtypes = [
            ctypes.c_void_p,
            ctypes.c_char_p,
            ctypes.c_char_p,
            ctypes.c_char_p,
            ctypes.c_float,
        ]
        lib.tinyasr_session_set_context.restype = None

        lib.tinyasr_session_free.argtypes = [ctypes.c_void_p]
        lib.tinyasr_session_free.restype = None

    def _pick_language(self, preferred: str) -> str:
        if not self.languages:
            return preferred
        low = preferred.lower()
        for code in self.languages:
            if code.lower() == low:
                return code
        base = low.split("-", 1)[0]
        for code in self.languages:
            if code.lower().split("-", 1)[0] == base:
                return code
        return self.languages[0]

    def _new_session_handle(self, lang: str) -> int:
        if self._closed or not self._models:
            raise TinyAsrError("TinyASR model is closed")
        err = ctypes.create_string_buffer(512)
        handle = self._lib.tinyasr_session_new(
            self._models,
            lang.encode("utf-8"),
            None,
            self._beam,
            1,  # low_cpu=1 keeps live streaming fast and responsive on CPU
            err,
            len(err),
        )
        if not handle:
            msg = err.value.decode("utf-8", errors="replace").strip() or "unknown error"
            raise TinyAsrError(f"Could not start TinyASR session ({lang}): {msg}")
        return int(handle)

    def create_stream(self, hotwords: str | None = None) -> TinyAsrStream:
        with self._lock:
            handle = self._new_session_handle(self.lang)
            stream = TinyAsrStream(handle, self.lang)
            if hotwords and hotwords.strip():
                self.set_context(stream, hotwords)
            return stream

    def set_context(self, stream: TinyAsrStream, title: str | None, score: float = 1.5) -> None:
        with self._lock:
            if self._closed or not stream.handle:
                return
            title_bytes = title.encode("utf-8") if title and title.strip() else None
            self._lib.tinyasr_session_set_context(
                stream.handle,
                title_bytes,
                None,
                None,
                ctypes.c_float(float(score)),
            )

    def reset(self, stream: TinyAsrStream) -> None:
        """Reset stream state cleanly by replacing its underlying TinyASR session."""
        with self._lock:
            old = stream.handle
            stream.handle = None
            stream.clear_utterance()
            stream.pending_pcm.clear()
            if old and not self._closed:
                self._lib.tinyasr_session_free(old)
            if not self._closed and self._models:
                stream.handle = self._new_session_handle(stream.lang)

    def close_stream(self, stream: TinyAsrStream) -> None:
        with self._lock:
            old = stream.handle
            stream.handle = None
            stream.clear_utterance()
            stream.pending_pcm.clear()
            if old:
                self._lib.tinyasr_session_free(old)

    def accept_audio(self, stream: TinyAsrStream, pcm_bytes: bytes) -> tuple[bool, str]:
        """Push 16 kHz mono PCM16 bytes and return ``(is_final, normalized_text)``."""
        usable = len(pcm_bytes) - (len(pcm_bytes) % 2)
        if usable <= 0:
            return False, stream.last_text

        samples = array.array("h")
        samples.frombytes(pcm_bytes[:usable])
        n = len(samples)
        if n == 0:
            return False, stream.last_text

        inv = 1.0 / 32768.0
        buf_type = ctypes.c_float * n
        float_buf = buf_type(*(s * inv for s in samples))

        with self._lock:
            if self._closed or not stream.handle:
                return False, ""
            raw_json = self._lib.tinyasr_session_push(stream.handle, float_buf, n)

        events: list[dict[str, Any]] = []
        if raw_json:
            try:
                parsed = json.loads(raw_json.decode("utf-8", errors="replace"))
                if isinstance(parsed, list):
                    events = [ev for ev in parsed if isinstance(ev, dict)]
            except json.JSONDecodeError:
                events = []

        saw_eou = False
        saw_commit = False
        for ev in events:
            etype = ev.get("type")
            if etype == "commit":
                text = _words_text(ev.get("words"))
                if text:
                    stream.committed.append(text)
                    saw_commit = True
                stream.partial = ""
            elif etype == "partial":
                open_txt = _words_text(ev.get("open"))
                tail_txt = _words_text(ev.get("tail"))
                stream.partial = " ".join(p for p in (open_txt, tail_txt) if p)
            elif etype == "eou":
                try:
                    prob = float(ev.get("p", 0.0))
                except (TypeError, ValueError):
                    prob = 0.0
                if prob > 0.5:
                    saw_eou = True

        combined = stream.current_text()
        if saw_eou or (saw_commit and not stream.partial):
            final_text = combined or stream.last_text
            stream.clear_utterance()
            return True, final_text

        stream.last_text = combined
        return False, combined

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            handle = self._models
            self._models = None
            if handle:
                self._lib.tinyasr_free(handle)

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass
