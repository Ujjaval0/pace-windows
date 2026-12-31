"""Local reader HTTP + WebSocket server for Pace on Windows."""
from __future__ import annotations

import array
import asyncio
import base64
import binascii
import hashlib
import inspect
import json
import os
import re
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

from websockets.asyncio.server import ServerConnection, serve
from websockets.datastructures import Headers
from websockets.exceptions import (
    ConnectionClosed,
    HeaderLineTooLong,
    InvalidMessage,
    RequestLineTooLong,
    TooManyHeaders,
)
from websockets.http11 import Request, Response, parse_headers, parse_line
from websockets.protocol import CONNECTING, Protocol

if __package__ is None or __package__ == "":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from app import models, paths, scripts_store, tinyasr_engine
    from app.wireless import share
else:
    from . import models, paths, scripts_store, tinyasr_engine
    from .wireless import share


CORE_HOTWORDS = ("prompter", "pause", "resume", "top", "undo")
MAX_ALIASES = 200
MAX_ALIAS_LEN = 32
MAX_ALIAS_FILE_BYTES = 32 * 1024
MAX_VOICE_CONNECTIONS = 4
MAX_AUDIO_FRAME_BYTES = 16 * 1024
MAX_BUFFERED_AUDIO_BYTES = 160 * 1024  # ~5 s of 16 kHz PCM16 mono
ASR_DECODING_METHOD = "greedy_search"
ASR_NUM_THREADS = 1
MAX_HOTWORDS_INPUT = 100
MAX_HOTWORD_LEN = 40
HOTWORD_MIN_INTERVAL_SECONDS = 0.1
WS_SEND_TIMEOUT_SECONDS = 10.0
MAX_SCRIPT_BODY_BYTES = 512 * 1024
MAX_IMPORT_JSON_BYTES = 3 * 1024 * 1024
MAX_IMPORT_DECODED_BYTES = 2 * 1024 * 1024
MAX_MODEL_BODY_BYTES = 4 * 1024
_API_JSON_CSP = "default-src 'none'; frame-ancestors 'none'"

_ALIAS_WORD_RE = re.compile(r"^[a-z]{1,32}$")
_ALIASES_LOCK = threading.Lock()
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})

STOPWORDS = frozenset({
    "the", "and", "for", "are", "but", "not", "you", "all", "can", "had",
    "her", "was", "one", "our", "out", "day", "get", "has", "him", "his",
    "how", "its", "may", "new", "now", "old", "see", "two", "way", "who",
    "boy", "did", "she", "use", "from", "have", "this", "that", "with",
    "they", "will", "what", "when", "your", "into", "more", "some", "them",
    "then", "been", "each", "like", "just", "over", "also", "very", "here",
})


def _aliases_file() -> Path:
    return paths.user_data_dir() / "aliases.json"


def _save_aliases_locked(clean: dict[str, str]) -> dict[str, str]:
    if len(clean) > MAX_ALIASES:
        keys = list(clean.keys())[-MAX_ALIASES:]
        clean = {k: clean[k] for k in keys}
    payload = json.dumps(clean, indent=2, sort_keys=True)
    if len(payload.encode("utf-8")) > MAX_ALIAS_FILE_BYTES:
        raise ValueError("Alias dictionary exceeds maximum allowed size.")
    path = _aliases_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".aliases-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as tmp_file:
            tmp_file.write(payload)
            tmp_file.flush()
            os.fsync(tmp_file.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return clean


def _load_aliases_locked() -> dict[str, str]:
    try:
        path = _aliases_file()
        if not path.is_file():
            return {}
        if path.stat().st_size > MAX_ALIAS_FILE_BYTES:
            return {}
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return {}
        clean: dict[str, str] = {}
        for k, v in raw.items():
            if not (isinstance(k, str) and isinstance(v, str)):
                continue
            ck = k.strip().lower()
            cv = v.strip().lower()
            if _ALIAS_WORD_RE.fullmatch(ck) and _ALIAS_WORD_RE.fullmatch(cv) and ck != cv:
                clean[ck] = cv
                if len(clean) >= MAX_ALIASES:
                    break
        return clean
    except Exception:
        return {}


def _load_aliases() -> dict[str, str]:
    with _ALIASES_LOCK:
        return _load_aliases_locked()


def _save_aliases(aliases: dict[str, str]) -> dict[str, str]:
    clean: dict[str, str] = {}
    if isinstance(aliases, dict):
        for k, v in aliases.items():
            if not (isinstance(k, str) and isinstance(v, str)):
                continue
            ck = k.strip().lower()
            cv = v.strip().lower()
            if _ALIAS_WORD_RE.fullmatch(ck) and _ALIAS_WORD_RE.fullmatch(cv) and ck != cv:
                clean[ck] = cv
    with _ALIASES_LOCK:
        return _save_aliases_locked(clean)


def _merge_and_save_aliases(incoming: dict) -> dict[str, str]:
    with _ALIASES_LOCK:
        merged = _load_aliases_locked()
        if isinstance(incoming, dict):
            for k, v in list(incoming.items())[:MAX_ALIASES]:
                if not (isinstance(k, str) and isinstance(v, str)):
                    continue
                ck = k.strip().lower()
                cv = v.strip().lower()
                if _ALIAS_WORD_RE.fullmatch(ck) and _ALIAS_WORD_RE.fullmatch(cv) and ck != cv:
                    merged[ck] = cv
        return _save_aliases_locked(merged)


class _HotwordTokenizer:
    """Pure-Python greedy longest-match BPE tokenizer using tokens.txt."""

    def __init__(self, tokens_path: Path) -> None:
        self.vocab: set[str] = set()
        self.max_len = 1
        for line in tokens_path.read_text(encoding="utf-8").splitlines():
            parts = line.strip().split()
            if len(parts) == 2 and parts[0] not in ("<blk>", "<sos/eos>", "<unk>"):
                self.vocab.add(parts[0])
                if len(parts[0]) > self.max_len:
                    self.max_len = len(parts[0])

    def encode_word(self, word: str) -> str | None:
        w = "".join(ch for ch in word.upper() if "A" <= ch <= "Z")
        if len(w) < 3:
            return None
        s = "▁" + w
        out: list[str] = []
        i = 0
        while i < len(s):
            hit = None
            for j in range(min(len(s), i + self.max_len), i, -1):
                sub = s[i:j]
                if sub in self.vocab:
                    hit = sub
                    i = j
                    break
            if hit is None:
                return None
            out.append(hit)
        return " ".join(out) if out else None

    def encode_list(self, words: list[str], limit: int = 60) -> str:
        seen: set[str] = set()
        encoded: list[str] = []
        ordered = list(CORE_HOTWORDS) + [
            w for w in words
            if isinstance(w, str) and w.strip().lower() not in STOPWORDS
        ]
        for raw in ordered:
            w = "".join(ch for ch in raw.lower() if "a" <= ch <= "z")
            if len(w) < 3 or w in seen:
                continue
            seen.add(w)
            tok = self.encode_word(w)
            if tok:
                encoded.append(tok)
                if len(encoded) >= limit:
                    break
        return "/".join(encoded)

STATIC_FILES: dict[str, tuple[str, str]] = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/pace.js": ("pace.js", "text/javascript; charset=utf-8"),
    "/mic.js": ("mic.js", "text/javascript; charset=utf-8"),
    "/nosleep.mp4": ("nosleep.mp4", "video/mp4"),
}


def _safe_print(*args, **kwargs) -> None:
    """Print safely even when sys.stdout is None in --noconsole frozen builds."""
    if sys.stdout is not None:
        try:
            print(*args, **kwargs)
        except OSError:
            pass


def _format_host_port(host: str, port: int) -> str:
    return f"[{host}]:{port}" if ":" in host and not host.startswith("[") else f"{host}:{port}"


def _request_path(raw_path: str) -> str:
    return (raw_path or "/").split("?", 1)[0]


def _header_matches(actual: str | None, expected: str) -> bool:
    return actual is not None and actual.strip().lower() == expected.lower()


def make_response(
    status: int,
    reason: str,
    body: bytes | str,
    content_type: str = "text/plain; charset=utf-8",
    extra_headers: dict[str, str] | None = None,
    head_only: bool = False,
) -> Response:
    """Construct a websockets HTTP response supporting both UTF-8 text and binary bytes."""
    data = body.encode("utf-8") if isinstance(body, str) else body
    headers = Headers()
    headers["Content-Type"] = content_type
    headers["Content-Length"] = str(len(data))
    headers["Cache-Control"] = "no-store"
    headers["X-Content-Type-Options"] = "nosniff"
    headers["Referrer-Policy"] = "no-referrer"
    headers["X-Frame-Options"] = "DENY"
    headers["Cross-Origin-Resource-Policy"] = "same-origin"
    headers["Permissions-Policy"] = "geolocation=()"
    if extra_headers:
        for key, value in extra_headers.items():
            headers[key] = value
    return Response(status, reason, headers, b"" if head_only else data)


def inject_config(html: str, config: dict) -> tuple[str, str]:
    """Inject ``window.PACE_CONFIG`` into HTML and return ``(html, sha256_csp_hash)``."""
    safe_json = json.dumps(config, separators=(",", ":")).replace("<", "\\u003c")
    payload = f"window.PACE_CONFIG={safe_json}"
    digest = base64.b64encode(hashlib.sha256(payload.encode("utf-8")).digest()).decode("ascii")
    tag = f"<script>{payload}</script>"
    lower = html.lower()
    for marker in ("</head>", "</body>", "<script"):
        idx = lower.find(marker)
        if idx != -1:
            return html[:idx] + tag + html[idx:], digest
    return tag + html, digest


def build_csp(
    connect_host: str,
    script_sha256: str | None = None,
    *,
    allow_blob_media: bool = False,
    allow_self_connect: bool = False,
) -> str:
    """Build a strict Content-Security-Policy header value."""
    script_src = f"'self' 'sha256-{script_sha256}'" if script_sha256 else "'self'"
    media_src = "'self' data: blob:" if allow_blob_media else "'self' data:"
    connect_src = f"'self' ws://{connect_host}" if allow_self_connect else f"ws://{connect_host}"
    return (
        f"default-src 'self'; script-src {script_src}; img-src 'self' data:; "
        f"media-src {media_src}; style-src 'unsafe-inline'; "
        f"connect-src {connect_src}; frame-ancestors 'none'"
    )


def _load_speech_engine() -> tuple[object | None, object | None, str | None]:
    """Load active TinyASR INT4 model (falling back to bundled English/Russian/Ukrainian)."""
    if os.environ.get("PACE_NO_MODEL") == "1":
        models.set_loaded_pack_id(models.DEFAULT_PACK_ID)
        return None, None, "Speech model disabled (PACE_NO_MODEL=1)."
    pack_id, model_path, required = models.resolve_active_model_dir()
    if required is None:
        return (
            None,
            None,
            f"TinyASR model incomplete at {model_path}. "
            "Run scripts/setup.ps1 to download it.",
        )
    dll_path = paths.tinyasr_dll_path()
    if not dll_path.is_file():
        return (
            None,
            None,
            f"TinyASR native library missing at {dll_path}. "
            "Run scripts/setup.ps1 to build or install it.",
        )
    try:
        pack = models.LANGUAGE_PACKS.get(pack_id, models.LANGUAGE_PACKS[models.DEFAULT_PACK_ID])
        lang = str(pack.get("lang") or "en")
        beam = 4 if ASR_DECODING_METHOD == "modified_beam_search" else 1
        recognizer = tinyasr_engine.TinyAsrRecognizer(
            dll_path=dll_path,
            asr_path=required["asr"],
            vad_path=required["vad"],
            lang=lang,
            num_threads=ASR_NUM_THREADS,
            beam=beam,
        )
        # Warm up a throwaway session once so the first spoken word has no cold-start spike.
        warmup_stream = recognizer.create_stream()
        try:
            recognizer.accept_audio(warmup_stream, b"\x00\x00" * 5120)
        finally:
            recognizer.close_stream(warmup_stream)
        models.set_loaded_pack_id(pack_id)
        return recognizer, None, None
    except Exception as exc:  # pragma: no cover - hardware/runtime specific
        return None, None, f"Could not load speech model: {exc}"


def _pcm16_to_floats(pcm_bytes: bytes) -> list[float]:
    # Guard against odd byte counts if a client sends a truncated frame.
    usable = len(pcm_bytes) - (len(pcm_bytes) % 2)
    if usable <= 0:
        return []
    arr = array.array("h")
    arr.frombytes(pcm_bytes[:usable])
    inv = 1.0 / 32768.0
    return [x * inv for x in arr]


def _accept_audio(recognizer, stream, pcm_bytes: bytes) -> tuple[bool, str]:
    accept_fn = getattr(recognizer, "accept_audio", None)
    if callable(accept_fn):
        return accept_fn(stream, pcm_bytes)
    samples = _pcm16_to_floats(pcm_bytes)
    if samples:
        stream.accept_waveform(16000, samples)
    while recognizer.is_ready(stream):
        recognizer.decode_stream(stream)
    text = str(recognizer.get_result(stream)).strip().lower()
    is_final = bool(recognizer.is_endpoint(stream))
    if is_final:
        recognizer.reset(stream)
    return is_final, text


def _invoke_ready_cb(cb: Callable, origin: str, port: int) -> None:
    try:
        params = len(inspect.signature(cb).parameters)
    except (TypeError, ValueError):
        params = 1
    if params == 0:
        cb()
    elif params == 1:
        cb(origin)
    else:
        cb(origin, port)


def _json_response(
    status: int,
    reason: str,
    payload: dict,
    *,
    extra_headers: dict[str, str] | None = None,
    head_only: bool = False,
) -> Response:
    hdrs = {"Content-Security-Policy": _API_JSON_CSP}
    if extra_headers:
        hdrs.update(extra_headers)
    return make_response(
        status,
        reason,
        json.dumps(payload, ensure_ascii=False),
        content_type="application/json; charset=utf-8",
        extra_headers=hdrs,
        head_only=head_only,
    )


def _is_json_content_type(value: str | None) -> bool:
    if not value:
        return False
    media_type = value.split(";", 1)[0].strip().lower()
    return media_type == "application/json"


def _parse_json_object(body: bytes) -> dict:
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Invalid JSON request body") from exc
    if not isinstance(data, dict):
        raise ValueError("JSON request body must be an object")
    return data


class _BodyAwareServerConnection(ServerConnection):
    """ServerConnection allowing bounded HTTP bodies only for /api/scripts* writes."""

    def __init__(self, protocol, server, **kwargs) -> None:
        super().__init__(protocol, server, **kwargs)

        def _parse_with_body():
            if protocol.state is CONNECTING:
                request = None
                try:
                    raw_line = yield from parse_line(protocol.reader.read_line, RequestLineTooLong)
                    try:
                        raw_method, raw_path, raw_protocol = raw_line.split(b" ", 2)
                    except ValueError:
                        raise ValueError("invalid HTTP request line") from None
                    if raw_protocol not in (b"HTTP/1.1", b"HTTP/1.0"):
                        raise ValueError("unsupported protocol")
                    method = raw_method.decode("ascii")
                    path = raw_path.decode("ascii")
                    proto = raw_protocol.decode("ascii")
                    headers = yield from parse_headers(protocol.reader.read_line)

                    request = Request(path, headers, method, proto)
                    req_path = _request_path(path)
                    is_scripts_write = req_path == "/api/scripts" or req_path.startswith("/api/scripts/")
                    is_models_write = req_path == "/api/models" or req_path.startswith("/api/models/")
                    is_api_write = method.upper() in ("POST", "PUT", "DELETE") and (
                        is_scripts_write or is_models_write
                    )
                    if "Transfer-Encoding" in headers:
                        if is_api_write:
                            setattr(
                                request,
                                "_pace_error",
                                (411, "Length Required", "Transfer-Encoding is not supported"),
                            )
                            setattr(request, "_pace_body", b"")
                            protocol.events.append(request)
                            while protocol.state is CONNECTING:
                                yield
                            yield from Protocol.parse(protocol)
                            return
                        raise NotImplementedError("transfer codings aren't supported")

                    cl_values = headers.get_all("Content-Length")
                    if is_api_write and cl_values:
                        if len(cl_values) != 1 or not cl_values[0].strip().isdigit():
                            setattr(
                                request,
                                "_pace_error",
                                (400, "Bad Request", "Invalid Content-Length"),
                            )
                            setattr(request, "_pace_body", b"")
                        else:
                            content_len = int(cl_values[0].strip())
                            max_len = (
                                MAX_MODEL_BODY_BYTES
                                if is_models_write
                                else (
                                    MAX_IMPORT_JSON_BYTES
                                    if req_path == "/api/scripts/import"
                                    else MAX_SCRIPT_BODY_BYTES
                                )
                            )
                            if content_len > max_len:
                                setattr(
                                    request,
                                    "_pace_error",
                                    (413, "Payload Too Large", "Request body too large"),
                                )
                                setattr(request, "_pace_body", b"")
                            elif content_len > 0:
                                raw_body = yield from protocol.reader.read_exact(content_len)
                                setattr(request, "_pace_body", bytes(raw_body))
                            else:
                                setattr(request, "_pace_body", b"")
                    else:
                        if not set(cl_values) <= {"0"}:
                            raise ValueError("unsupported request body")
                        setattr(request, "_pace_body", b"")
                except RequestLineTooLong as exc:
                    protocol.handshake_exc = exc
                    response = protocol.reject(414, f"Failed to open a WebSocket connection: {exc}.\n")
                    protocol.send_response(response)
                    yield
                    return
                except (HeaderLineTooLong, TooManyHeaders) as exc:
                    protocol.handshake_exc = exc
                    response = protocol.reject(431, f"Failed to open a WebSocket connection: {exc}.\n")
                    protocol.send_response(response)
                    yield
                    return
                except Exception as exc:
                    protocol.handshake_exc = InvalidMessage("did not receive a valid HTTP request")
                    protocol.handshake_exc.__cause__ = exc
                    protocol.send_eof()
                    protocol.parser = protocol.discard()
                    next(protocol.parser)
                    yield
                    return

                protocol.events.append(request)
                if getattr(request, "_pace_error", None) is not None:
                    while protocol.state is CONNECTING:
                        yield

            yield from Protocol.parse(protocol)

        protocol.parse = _parse_with_body
        protocol.parser = protocol.parse()
        next(protocol.parser)


def _handle_scripts_api(req, method: str, req_path: str, expected_origin: str) -> Response:
    req_error = getattr(req, "_pace_error", None)
    if req_error is not None:
        status, reason, msg = req_error
        return _json_response(status, reason, {"error": msg})

    head_only = method == "HEAD"
    body_bytes = getattr(req, "_pace_body", b"")

    def _check_write_guards() -> Response | None:
        if not _header_matches(req.headers.get("Origin"), expected_origin):
            return _json_response(403, "Forbidden", {"error": "Invalid origin"})
        return None

    def _require_json() -> tuple[dict | None, Response | None]:
        if not _is_json_content_type(req.headers.get("Content-Type")):
            return None, _json_response(
                415,
                "Unsupported Media Type",
                {"error": "Content-Type must be application/json"},
            )
        try:
            return _parse_json_object(body_bytes), None
        except ValueError as exc:
            return None, _json_response(400, "Bad Request", {"error": str(exc)})

    if req_path == "/api/scripts":
        if method in ("GET", "HEAD"):
            return _json_response(
                200,
                "OK",
                {
                    "scripts": scripts_store.list_scripts(),
                    "folders": scripts_store.list_folders(),
                },
                head_only=head_only,
            )
        if method == "POST":
            guard = _check_write_guards()
            if guard is not None:
                return guard
            data, err = _require_json()
            if err is not None:
                return err
            try:
                created = scripts_store.create_script(data)
            except ValueError as exc:
                return _json_response(400, "Bad Request", {"error": str(exc)})
            except OSError:
                return _json_response(500, "Internal Server Error", {"error": "Could not save script"})
            return _json_response(201, "Created", created)
        return _json_response(
            405,
            "Method Not Allowed",
            {"error": "Method not allowed"},
            extra_headers={"Allow": "GET, HEAD, POST"},
        )

    if req_path == "/api/scripts/folders":
        if method in ("GET", "HEAD"):
            return _json_response(
                200,
                "OK",
                {"folders": scripts_store.list_folders()},
                head_only=head_only,
            )
        guard = _check_write_guards()
        if guard is not None:
            return guard
        data, err = _require_json()
        if err is not None:
            return err
        if method == "POST":
            try:
                folders = scripts_store.create_folder(data.get("name"))
            except ValueError as exc:
                return _json_response(400, "Bad Request", {"error": str(exc)})
            except OSError:
                return _json_response(500, "Internal Server Error", {"error": "Could not create folder"})
            return _json_response(201, "Created", {"ok": True, "folders": folders})
        if method == "PUT":
            try:
                folders = scripts_store.rename_folder(data.get("oldName"), data.get("newName"))
            except ValueError as exc:
                return _json_response(400, "Bad Request", {"error": str(exc)})
            except OSError:
                return _json_response(500, "Internal Server Error", {"error": "Could not rename folder"})
            return _json_response(200, "OK", {"ok": True, "folders": folders})
        if method == "DELETE":
            try:
                folders = scripts_store.delete_folder(data.get("name"))
            except ValueError as exc:
                return _json_response(400, "Bad Request", {"error": str(exc)})
            except OSError:
                return _json_response(500, "Internal Server Error", {"error": "Could not delete folder"})
            return _json_response(200, "OK", {"ok": True, "folders": folders})
        return _json_response(
            405,
            "Method Not Allowed",
            {"error": "Method not allowed"},
            extra_headers={"Allow": "GET, HEAD, POST, PUT, DELETE"},
        )

    if req_path == "/api/scripts/import":
        if method != "POST":
            return _json_response(
                405,
                "Method Not Allowed",
                {"error": "Method not allowed"},
                extra_headers={"Allow": "POST"},
            )
        guard = _check_write_guards()
        if guard is not None:
            return guard
        data, err = _require_json()
        if err is not None:
            return err
        filename = data.get("filename")
        content_b64 = data.get("contentBase64")
        if not isinstance(filename, str) or not isinstance(content_b64, str):
            return _json_response(
                400,
                "Bad Request",
                {"error": "filename and contentBase64 must be strings"},
            )
        if len(content_b64) > (MAX_IMPORT_DECODED_BYTES * 4 // 3) + 64:
            return _json_response(
                413,
                "Payload Too Large",
                {"error": "Imported file exceeds 2 MB limit"},
            )
        try:
            raw_bytes = base64.b64decode(content_b64, validate=True)
            parsed = scripts_store.parse_imported_script(filename, raw_bytes)
        except (binascii.Error, ValueError) as exc:
            return _json_response(400, "Bad Request", {"error": str(exc)})
        return _json_response(
            200,
            "OK",
            {
                "ok": True,
                "title": parsed["title"],
                "body": parsed["body"],
                "format": parsed["format"],
            },
        )

    script_id = req_path[len("/api/scripts/"):]
    if method in ("GET", "HEAD"):
        try:
            script = scripts_store.get_script(script_id)
        except ValueError as exc:
            return _json_response(400, "Bad Request", {"error": str(exc)}, head_only=head_only)
        if script is None:
            return _json_response(404, "Not Found", {"error": "Script not found"}, head_only=head_only)
        return _json_response(200, "OK", script, head_only=head_only)

    if method == "PUT":
        guard = _check_write_guards()
        if guard is not None:
            return guard
        data, err = _require_json()
        if err is not None:
            return err
        try:
            updated = scripts_store.update_script(script_id, data)
        except ValueError as exc:
            return _json_response(400, "Bad Request", {"error": str(exc)})
        except OSError:
            return _json_response(500, "Internal Server Error", {"error": "Could not update script"})
        if updated is None:
            return _json_response(404, "Not Found", {"error": "Script not found"})
        return _json_response(200, "OK", updated)

    if method == "DELETE":
        guard = _check_write_guards()
        if guard is not None:
            return guard
        try:
            deleted = scripts_store.delete_script(script_id)
        except ValueError as exc:
            return _json_response(400, "Bad Request", {"error": str(exc)})
        except OSError:
            return _json_response(500, "Internal Server Error", {"error": "Could not delete script"})
        if not deleted:
            return _json_response(404, "Not Found", {"error": "Script not found"})
        return _json_response(200, "OK", {"ok": True, "id": script_id})

    return _json_response(
        405,
        "Method Not Allowed",
        {"error": "Method not allowed"},
        extra_headers={"Allow": "GET, HEAD, PUT, DELETE"},
    )


def _handle_models_api(req, method: str, req_path: str, expected_origin: str) -> Response:
    req_error = getattr(req, "_pace_error", None)
    if req_error is not None:
        status, reason, msg = req_error
        return _json_response(status, reason, {"ok": False, "error": msg})

    head_only = method == "HEAD"
    body_bytes = getattr(req, "_pace_body", b"")

    def _check_origin() -> Response | None:
        if not _header_matches(req.headers.get("Origin"), expected_origin):
            return _json_response(403, "Forbidden", {"ok": False, "error": "Invalid origin"})
        return None

    def _require_json() -> tuple[dict | None, Response | None]:
        if not _is_json_content_type(req.headers.get("Content-Type")):
            return None, _json_response(
                415,
                "Unsupported Media Type",
                {"ok": False, "error": "Content-Type must be application/json"},
            )
        try:
            return _parse_json_object(body_bytes), None
        except ValueError as exc:
            return None, _json_response(400, "Bad Request", {"ok": False, "error": str(exc)})

    if req_path == "/api/models":
        if method in ("GET", "HEAD"):
            return _json_response(200, "OK", models.list_packs(), head_only=head_only)
        return _json_response(
            405,
            "Method Not Allowed",
            {"ok": False, "error": "Method not allowed"},
            extra_headers={"Allow": "GET, HEAD"},
        )

    if req_path == "/api/models/select":
        if method != "POST":
            return _json_response(
                405,
                "Method Not Allowed",
                {"ok": False, "error": "Method not allowed"},
                extra_headers={"Allow": "POST"},
            )
        guard = _check_origin()
        if guard is not None:
            return guard
        data, err = _require_json()
        if err is not None:
            return err
        pack_id = data.get("id")
        try:
            return _json_response(200, "OK", models.select_pack(pack_id))
        except ValueError as exc:
            return _json_response(400, "Bad Request", {"ok": False, "error": str(exc)})
        except OSError:
            return _json_response(500, "Internal Server Error", {"ok": False, "error": "Could not save model config"})

    if req_path == "/api/models/install":
        if method != "POST":
            return _json_response(
                405,
                "Method Not Allowed",
                {"ok": False, "error": "Method not allowed"},
                extra_headers={"Allow": "POST"},
            )
        guard = _check_origin()
        if guard is not None:
            return guard
        data, err = _require_json()
        if err is not None:
            return err
        pack_id = data.get("id")
        try:
            return _json_response(200, "OK", models.install_pack(pack_id))
        except ValueError as exc:
            return _json_response(400, "Bad Request", {"ok": False, "error": str(exc)})
        except OSError:
            return _json_response(502, "Bad Gateway", {"ok": False, "error": "Could not download language pack"})

    if method == "DELETE":
        guard = _check_origin()
        if guard is not None:
            return guard
        pack_id = req_path[len("/api/models/"):]
        try:
            return _json_response(200, "OK", models.remove_pack(pack_id))
        except ValueError as exc:
            return _json_response(400, "Bad Request", {"ok": False, "error": str(exc)})
        except OSError:
            return _json_response(500, "Internal Server Error", {"ok": False, "error": "Could not remove language pack"})

    return _json_response(
        405,
        "Method Not Allowed",
        {"ok": False, "error": "Method not allowed"},
        extra_headers={"Allow": "DELETE"},
    )


async def run_server(
    host: str = "127.0.0.1",
    port: int = 8769,
    stop_event: asyncio.Event | None = None,
    ready_cb: Callable | None = None,
) -> None:
    """Run Pace's local reader HTTP and WebSocket server until *stop_event* is set."""
    recognizer, hw_tokenizer, model_error = _load_speech_engine()
    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pace-asr")
    pub = paths.public_dir()

    # Updated immediately after serve() binds so port=0 resolves accurately.
    init_hp = _format_host_port(host, port)
    bound = {"port": port, "host": init_hp, "origin": f"http://{init_hp}"}
    active_voice: set[object] = set()
    cast_state: dict[str, object | None] = {"ws": None, "task": None}
    cast_lock = asyncio.Lock()

    def route(conn, req):
        expected_host = bound["host"]
        expected_origin = bound["origin"]
        if not _header_matches(req.headers.get("Host"), expected_host):
            return make_response(403, "Forbidden", "Local only")
        method = str(getattr(req, "method", "GET") or "GET").upper()
        req_path = _request_path(req.path)
        if req_path in ("/voice", "/cast"):
            if method != "GET":
                return make_response(405, "Method Not Allowed", "Method not allowed", extra_headers={"Allow": "GET"})
            if not _header_matches(req.headers.get("Origin"), expected_origin):
                return make_response(403, "Forbidden", "Invalid origin")
            return None
        if req_path == "/api/scripts" or req_path.startswith("/api/scripts/"):
            return _handle_scripts_api(req, method, req_path, expected_origin)
        if req_path == "/api/models" or req_path.startswith("/api/models/"):
            return _handle_models_api(req, method, req_path, expected_origin)
        if method not in ("GET", "HEAD"):
            return make_response(405, "Method Not Allowed", "Method not allowed", extra_headers={"Allow": "GET, HEAD"})
        head_only = method == "HEAD"
        if req_path == "/aliases":
            return make_response(
                200,
                "OK",
                json.dumps({"aliases": _load_aliases()}),
                content_type="application/json; charset=utf-8",
                extra_headers={"Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'"},
                head_only=head_only,
            )
        entry = STATIC_FILES.get(req_path)
        if not entry:
            return make_response(404, "Not Found", "Missing", head_only=head_only)
        filename, content_type = entry
        file_path = pub / filename
        if not file_path.is_file():
            return make_response(404, "Not Found", "Missing", head_only=head_only)
        if req_path == "/":
            html = file_path.read_text(encoding="utf-8")
            html, digest = inject_config(html, {"mode": "reader", "port": bound["port"]})
            return make_response(
                200,
                "OK",
                html,
                content_type=content_type,
                extra_headers={
                    "Content-Security-Policy": build_csp(
                        expected_host,
                        digest,
                        allow_blob_media=True,
                        allow_self_connect=True,
                    )
                },
                head_only=head_only,
            )
        if content_type.startswith("text/"):
            body: bytes | str = file_path.read_text(encoding="utf-8")
        else:
            body = file_path.read_bytes()
        return make_response(
            200,
            "OK",
            body,
            content_type=content_type,
            extra_headers={
                "Content-Security-Policy": build_csp(
                    expected_host,
                    allow_blob_media=True,
                    allow_self_connect=True,
                )
            },
            head_only=head_only,
        )

    async def _send_ws_json(ws, payload: dict) -> None:
        await asyncio.wait_for(ws.send(json.dumps(payload)), timeout=WS_SEND_TIMEOUT_SECONDS)

    async def handle_ws(ws) -> None:
        ws_path = _request_path(ws.request.path)
        if ws_path == "/cast":
            # Serialize session replacement so rapid reconnects cannot bypass the single-session cap.
            async with cast_lock:
                prev_ws = cast_state.get("ws")
                prev_task = cast_state.get("task")
                if prev_ws is not None and prev_ws is not ws:
                    try:
                        await prev_ws.close(1001, "Replaced by new host session")
                    except (ConnectionClosed, OSError):
                        pass
                    if isinstance(prev_task, asyncio.Task) and not prev_task.done():
                        try:
                            await asyncio.wait_for(asyncio.shield(prev_task), timeout=4.0)
                        except TimeoutError:
                            prev_task.cancel()
                        except asyncio.CancelledError:
                            if not prev_task.cancelled():
                                raise
                        except Exception:
                            pass
                current_task = asyncio.current_task()
                cast_state["ws"] = ws
                cast_state["task"] = current_task
            try:
                await share(ws)
            finally:
                if cast_state.get("ws") is ws:
                    cast_state["ws"] = None
                    cast_state["task"] = None
            return

        if ws_path != "/voice":
            await ws.close(1008, "Unknown path")
            return

        if recognizer is None:
            try:
                await _send_ws_json(ws, {"type": "error", "error": model_error or "Model unavailable."})
            except (ConnectionClosed, TimeoutError, OSError):
                return
            try:
                await ws.close(1011, "Model unavailable")
            except (ConnectionClosed, OSError):
                pass
            return

        if len(active_voice) >= MAX_VOICE_CONNECTIONS:
            try:
                await _send_ws_json(ws, {"type": "error", "error": "Too many active microphone sessions."})
            except (ConnectionClosed, TimeoutError, OSError):
                pass
            try:
                await ws.close(1013, "Too many voice connections")
            except (ConnectionClosed, OSError):
                pass
            return

        active_voice.add(ws)
        loop = asyncio.get_running_loop()
        last = ""
        last_hw_ts = 0.0
        pending_pcm = bytearray()
        pending_reset = False
        pending_hotwords: list[str] | None = None
        wake = asyncio.Event()
        worker_task: asyncio.Task | None = None
        stream = None
        try:
            default_hw = hw_tokenizer.encode_list([]) if hw_tokenizer is not None else ""
            stream = await loop.run_in_executor(
                executor,
                recognizer.create_stream,
                default_hw or None,
            )
            await _send_ws_json(ws, {"type": "aliases", "aliases": _load_aliases()})

            async def _voice_worker() -> None:
                nonlocal stream, last, pending_reset, pending_hotwords
                while True:
                    await wake.wait()
                    wake.clear()
                    do_reset = pending_reset
                    hw_words = pending_hotwords
                    pending_reset = False
                    pending_hotwords = None
                    batch = bytes(pending_pcm)
                    pending_pcm.clear()

                    if hw_words is not None and hw_tokenizer is not None:
                        hw_str = hw_tokenizer.encode_list(hw_words)
                        stream = await loop.run_in_executor(
                            executor,
                            recognizer.create_stream,
                            hw_str or None,
                        )
                        last = ""
                        do_reset = False
                    if do_reset:
                        await loop.run_in_executor(executor, recognizer.reset, stream)
                        last = ""
                    if not batch:
                        continue
                    is_final, words = await loop.run_in_executor(
                        executor,
                        _accept_audio,
                        recognizer,
                        stream,
                        batch,
                    )
                    # Discard stale pre-reset transcripts if a reset/hotwords arrived while decoding.
                    if pending_reset or pending_hotwords is not None:
                        continue
                    if is_final or words != last:
                        await asyncio.wait_for(
                            ws.send(json.dumps([words, is_final])),
                            timeout=WS_SEND_TIMEOUT_SECONDS,
                        )
                    last = "" if is_final else words

            worker_task = asyncio.create_task(_voice_worker())
            async for data in ws:
                if worker_task.done():
                    worker_task.result()
                    break
                if isinstance(data, str):
                    try:
                        msg = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(msg, dict):
                        cmd = msg.get("cmd")
                        if cmd == "reset":
                            pending_pcm.clear()
                            pending_reset = True
                            wake.set()
                        elif cmd == "hotwords" and hw_tokenizer is not None:
                            now = time.monotonic()
                            if now - last_hw_ts < HOTWORD_MIN_INTERVAL_SECONDS:
                                continue
                            raw_words = msg.get("words") or []
                            if isinstance(raw_words, list):
                                pending_hotwords = [
                                    str(w)[:MAX_HOTWORD_LEN]
                                    for w in raw_words[:MAX_HOTWORDS_INPUT]
                                    if isinstance(w, str)
                                ]
                                pending_pcm.clear()
                                last_hw_ts = now
                                wake.set()
                        elif cmd == "aliases_get":
                            await _send_ws_json(ws, {"type": "aliases", "aliases": _load_aliases()})
                        elif cmd == "aliases_save":
                            incoming = msg.get("aliases") or {}
                            if isinstance(incoming, dict):
                                try:
                                    saved = _merge_and_save_aliases(incoming)
                                    await _send_ws_json(ws, {"type": "aliases", "aliases": saved})
                                except ValueError as exc:
                                    await _send_ws_json(ws, {"type": "error", "error": str(exc)})
                        elif cmd == "aliases_clear":
                            _save_aliases({})
                            await _send_ws_json(ws, {"type": "aliases", "aliases": {}})
                    continue
                if not isinstance(data, bytes):
                    continue
                if len(data) > MAX_AUDIO_FRAME_BYTES:
                    await ws.close(1009, "Audio frame too large")
                    return
                usable = len(data) - (len(data) % 2)
                if usable <= 0:
                    continue
                pending_pcm.extend(data[:usable])
                if len(pending_pcm) > MAX_BUFFERED_AUDIO_BYTES:
                    # Drop oldest complete PCM16 samples so tracking stays live under extreme stalls.
                    overflow = len(pending_pcm) - MAX_BUFFERED_AUDIO_BYTES
                    overflow += overflow % 2
                    del pending_pcm[:overflow]
                wake.set()
            if worker_task is not None and not worker_task.done() and (pending_pcm or pending_reset or pending_hotwords is not None):
                wake.set()
        except (ConnectionClosed, TimeoutError, OSError):
            pass
        finally:
            if worker_task is not None:
                worker_task.cancel()
                try:
                    await worker_task
                except (asyncio.CancelledError, ConnectionClosed, TimeoutError, OSError):
                    pass
            if stream is not None:
                close_stream_fn = getattr(recognizer, "close_stream", None)
                if callable(close_stream_fn):
                    try:
                        await loop.run_in_executor(executor, close_stream_fn, stream)
                    except Exception:
                        pass
            active_voice.discard(ws)

    async def _serve_loop() -> None:
        server = await serve(
            handle_ws,
            host,
            port,
            process_request=route,
            create_connection=_BodyAwareServerConnection,
            origins=None,
            compression=None,
            max_size=512 * 1024,
            server_header=None,
        )
        # Inspect actual bound port in case port=0 was passed.
        actual_port = port
        if server.sockets:
            actual_port = int(server.sockets[0].getsockname()[1])
        hp = _format_host_port(host, actual_port)
        bound["port"] = actual_port
        bound["host"] = hp
        bound["origin"] = f"http://{hp}"

        async with server:
            _safe_print("Pace is ready at", bound["origin"], flush=True)
            if ready_cb is not None:
                _invoke_ready_cb(ready_cb, bound["origin"], actual_port)
            if stop_event is None:
                await asyncio.Future()
            else:
                await stop_event.wait()

    try:
        await _serve_loop()
    finally:
        executor.shutdown(wait=True, cancel_futures=True)
        close_fn = getattr(recognizer, "close", None)
        if callable(close_fn):
            try:
                close_fn()
            except Exception:
                pass


def main() -> None:
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    host = os.environ.get("PACE_HOST", "127.0.0.1").strip() or "127.0.0.1"
    if host.lower() not in _LOOPBACK_HOSTS:
        print(
            f"WARNING: PACE_HOST={host!r} is not loopback. "
            "Exposing /voice, /cast, and /aliases beyond localhost is unsafe.",
            file=sys.stderr,
            flush=True,
        )
    port = int(os.environ.get("PACE_PORT", "8769"))
    try:
        asyncio.run(run_server(host=host, port=port))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
