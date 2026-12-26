"""Thread-safe atomic script library storage and safe document import helpers."""

from __future__ import annotations

import io
import json
import os
import re
import tempfile
import threading
import time
import uuid
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

from . import paths

MAX_SCRIPTS = 200
MAX_TITLE_CHARS = 120
MAX_FOLDER_CHARS = 60
MAX_TAGS = 10
MAX_TAG_CHARS = 30
MAX_BODY_CHARS = 250_000

MAX_IMPORT_BYTES = 2 * 1024 * 1024
MAX_DOCX_ENTRIES = 64
MAX_DOCX_XML_BYTES = 4 * 1024 * 1024
MAX_DOCX_COMPRESSION_RATIO = 50
MAX_DOCX_RATIO_MIN_SIZE = 65_536
MAX_PDF_PAGES = 200
MAX_FOLDERS = 100

SUPPORTED_IMPORT_EXTS = frozenset({".txt", ".md", ".srt", ".docx", ".pdf"})

_SCRIPT_ID_RE = re.compile(r"^[a-f0-9]{32}$")
_CUE_RE = re.compile(r"\[[^\]\n]*\]")
_DIVIDER_LINE_RE = re.compile(r"^[ \t]*(?:-{3,}|\*{3,})[ \t]*$")
_SPEAKER_PREFIX_RE = re.compile(r"^[ \t]*[A-Z][A-Z0-9 _-]{1,23}:[ \t]*")
_SRT_INDEX_RE = re.compile(r"^\d+$")
_SRT_TIME_RE = re.compile(
    r"^\d{1,2}:\d{2}:\d{2}[,.]\d{3}\s*-->\s*\d{1,2}:\d{2}:\d{2}[,.]\d{3}"
)
_SRT_TAG_RE = re.compile(r"</?(?:i|b|u|s|font)(?:\s[^>]*)?>|\{\\[^}]*\}", re.IGNORECASE)
_BLANK_COLLAPSE_RE = re.compile(r"\n{3,}")
_WORD_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"

_LOCK = threading.RLock()


def _scripts_dir() -> Path:
    return paths.user_data_dir() / "scripts"


def _folders_file() -> Path:
    return _scripts_dir() / "folders.json"


def _clean_folder_name(name: Any) -> str:
    cleaned = _clean_text_field(name, field_name="folder", max_len=MAX_FOLDER_CHARS)
    if not cleaned:
        raise ValueError("Folder name cannot be empty")
    if "/" in cleaned or "\\" in cleaned or any(ord(ch) < 32 for ch in cleaned):
        raise ValueError("Folder name cannot contain slashes or control characters")
    return cleaned


def _read_folders_locked() -> list[str]:
    path = _folders_file()
    try:
        if not path.is_file():
            return []
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return []
        raw = data.get("folders", [])
        if not isinstance(raw, list):
            return []
        out: list[str] = []
        seen: set[str] = set()
        for item in raw:
            if not isinstance(item, str):
                continue
            name = item.strip()[:MAX_FOLDER_CHARS]
            if not name:
                continue
            key = name.lower()
            if key not in seen:
                seen.add(key)
                out.append(name)
        return out[:MAX_FOLDERS]
    except Exception:
        return []


def _write_folders_locked(folders: list[str]) -> None:
    _atomic_write_json(_folders_file(), {"folders": folders[:MAX_FOLDERS]})


def _all_folders_locked() -> list[str]:
    merged: list[str] = []
    seen: set[str] = set()
    for name in _read_folders_locked():
        key = name.lower()
        if key not in seen:
            seen.add(key)
            merged.append(name)
    for path in _list_script_paths_locked():
        script = _read_script_file(path)
        if script is None:
            continue
        f = (script.get("folder") or "").strip()
        if f and f.lower() not in seen:
            seen.add(f.lower())
            merged.append(f)
    merged.sort(key=lambda s: s.lower())
    return merged


def list_folders() -> list[str]:
    """Return sorted list of persisted and active script folder names."""
    with _LOCK:
        return _all_folders_locked()


def create_folder(name: Any) -> list[str]:
    """Create a persistent folder (case-insensitive dedup) and return sorted folder list."""
    cleaned = _clean_folder_name(name)
    with _LOCK:
        existing = _read_folders_locked()
        all_existing = _all_folders_locked()
        if any(f.lower() == cleaned.lower() for f in all_existing):
            return all_existing
        if len(existing) >= MAX_FOLDERS:
            raise ValueError(f"Folder limit reached (max {MAX_FOLDERS} folders)")
        existing.append(cleaned)
        _write_folders_locked(existing)
        return _all_folders_locked()


def delete_folder(name: Any) -> list[str]:
    """Delete a folder and move any scripts inside it back to root (folder='')."""
    cleaned = _clean_folder_name(name)
    target = cleaned.lower()
    with _LOCK:
        existing = [f for f in _read_folders_locked() if f.lower() != target]
        _write_folders_locked(existing)
        now_ms = int(time.time() * 1000)
        for path in _list_script_paths_locked():
            script = _read_script_file(path)
            if script is not None and (script.get("folder") or "").strip().lower() == target:
                script["folder"] = ""
                script["updatedAt"] = max(now_ms, script["updatedAt"] + 1)
                _atomic_write_json(path, script)
        return _all_folders_locked()


def rename_folder(old_name: Any, new_name: Any) -> list[str]:
    """Rename a folder and update all scripts assigned to it."""
    old_clean = _clean_folder_name(old_name)
    new_clean = _clean_folder_name(new_name)
    old_key = old_clean.lower()
    with _LOCK:
        existing = _read_folders_locked()
        updated_folders: list[str] = []
        seen: set[str] = set()
        for f in existing:
            candidate = new_clean if f.lower() == old_key else f
            if candidate.lower() not in seen:
                seen.add(candidate.lower())
                updated_folders.append(candidate)
        if new_clean.lower() not in seen:
            updated_folders.append(new_clean)
        _write_folders_locked(updated_folders)
        now_ms = int(time.time() * 1000)
        for path in _list_script_paths_locked():
            script = _read_script_file(path)
            if script is not None and (script.get("folder") or "").strip().lower() == old_key:
                script["folder"] = new_clean
                script["updatedAt"] = max(now_ms, script["updatedAt"] + 1)
                _atomic_write_json(path, script)
        return _all_folders_locked()


def _validate_script_id(script_id: Any) -> str:
    if not isinstance(script_id, str) or not _SCRIPT_ID_RE.fullmatch(script_id):
        raise ValueError("Invalid script ID")
    return script_id


def _script_path(script_id: str) -> Path:
    sid = _validate_script_id(script_id)
    base = _scripts_dir()
    candidate = base / f"{sid}.json"
    if candidate.resolve().parent != base.resolve():
        raise ValueError("Invalid script path")
    return candidate


def _normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _clean_text_field(value: Any, *, field_name: str, max_len: int, default: str = "") -> str:
    if value is None:
        return default
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string")
    cleaned = value.strip()
    if len(cleaned) > max_len:
        raise ValueError(f"{field_name} exceeds maximum length of {max_len}")
    return cleaned


def _clean_tags(value: Any) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError("tags must be a list of strings")
    result: list[str] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, str):
            raise ValueError("Each tag must be a string")
        tag = item.strip()
        if not tag:
            continue
        if len(tag) > MAX_TAG_CHARS:
            raise ValueError(f"Tag exceeds maximum length of {MAX_TAG_CHARS}")
        key = tag.lower()
        if key not in seen:
            seen.add(key)
            result.append(tag)
        if len(result) > MAX_TAGS:
            raise ValueError(f"Too many tags (max {MAX_TAGS})")
    return result


def _clean_body(value: Any) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("body must be a string")
    normalized = _normalize_newlines(value)
    if len(normalized) > MAX_BODY_CHARS:
        raise ValueError(f"body exceeds maximum length of {MAX_BODY_CHARS} characters")
    return normalized


def count_spoken_words(body: str) -> int:
    """Count spoken words, skipping [cues], ---/*** dividers, and SPEAKER: prefixes."""
    if not isinstance(body, str) or not body:
        return 0
    total = 0
    for raw_line in _normalize_newlines(body).split("\n"):
        if _DIVIDER_LINE_RE.fullmatch(raw_line):
            continue
        line = _SPEAKER_PREFIX_RE.sub("", raw_line)
        line = _CUE_RE.sub(" ", line)
        line = line.replace("**", "")
        for token in line.split():
            if any(ch.isalnum() for ch in token):
                total += 1
    return total


def _summary_from_script(script: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": script["id"],
        "title": script["title"],
        "folder": script["folder"],
        "tags": list(script["tags"]),
        "wordCount": script["wordCount"],
        "createdAt": script["createdAt"],
        "updatedAt": script["updatedAt"],
    }


def _atomic_write_json(path: Path, payload_obj: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(payload_obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(
        prefix=".script-",
        suffix=".tmp",
        dir=str(path.parent),
    )
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _read_script_file(path: Path) -> dict[str, Any] | None:
    try:
        if not path.is_file():
            return None
        # Hard cap to guard against corrupted oversized files (UTF-8 worst-case ~4x + JSON overhead)
        if path.stat().st_size > MAX_BODY_CHARS * 5 + 64_000:
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
        sid = data.get("id")
        if not isinstance(sid, str) or not _SCRIPT_ID_RE.fullmatch(sid):
            return None
        title = data.get("title")
        folder = data.get("folder", "")
        tags = data.get("tags", [])
        body = data.get("body", "")
        created_at = data.get("createdAt")
        updated_at = data.get("updatedAt")
        if not (
            isinstance(title, str)
            and isinstance(folder, str)
            and isinstance(tags, list)
            and all(isinstance(t, str) for t in tags)
            and isinstance(body, str)
            and isinstance(created_at, int)
            and not isinstance(created_at, bool)
            and isinstance(updated_at, int)
            and not isinstance(updated_at, bool)
        ):
            return None
        word_count = data.get("wordCount")
        if not isinstance(word_count, int) or isinstance(word_count, bool) or word_count < 0:
            word_count = count_spoken_words(body)
        return {
            "id": sid,
            "title": title[:MAX_TITLE_CHARS],
            "folder": folder[:MAX_FOLDER_CHARS],
            "tags": [t[:MAX_TAG_CHARS] for t in tags[:MAX_TAGS]],
            "body": body[:MAX_BODY_CHARS],
            "wordCount": word_count,
            "createdAt": created_at,
            "updatedAt": updated_at,
        }
    except Exception:
        return None


def _list_script_paths_locked() -> list[Path]:
    base = _scripts_dir()
    try:
        if not base.is_dir():
            return []
        result: list[Path] = []
        for entry in base.iterdir():
            name = entry.name
            if name.endswith(".json") and _SCRIPT_ID_RE.fullmatch(name[:-5]):
                result.append(entry)
        return result
    except Exception:
        return []


def list_scripts() -> list[dict[str, Any]]:
    """Return script summaries (without body) sorted by updatedAt descending."""
    with _LOCK:
        items: list[dict[str, Any]] = []
        for path in _list_script_paths_locked():
            script = _read_script_file(path)
            if script is not None:
                items.append(_summary_from_script(script))
        items.sort(key=lambda s: (s["updatedAt"], s["id"]), reverse=True)
        return items


def get_script(script_id: str) -> dict[str, Any] | None:
    """Return the full script dict for *script_id*, or None if missing."""
    sid = _validate_script_id(script_id)
    with _LOCK:
        try:
            path = _script_path(sid)
        except Exception:
            return None
        return _read_script_file(path)


def create_script(data: dict[str, Any]) -> dict[str, Any]:
    """Create and persist a new script atomically."""
    if not isinstance(data, dict):
        raise ValueError("Script payload must be a JSON object")
    title = _clean_text_field(
        data.get("title"),
        field_name="title",
        max_len=MAX_TITLE_CHARS,
        default="Untitled script",
    ) or "Untitled script"
    folder = _clean_text_field(data.get("folder"), field_name="folder", max_len=MAX_FOLDER_CHARS)
    tags = _clean_tags(data.get("tags"))
    body = _clean_body(data.get("body"))
    now_ms = int(time.time() * 1000)

    with _LOCK:
        existing_paths = _list_script_paths_locked()
        if len(existing_paths) >= MAX_SCRIPTS:
            raise ValueError(f"Script library limit reached (max {MAX_SCRIPTS} scripts)")
        sid = uuid.uuid4().hex
        script: dict[str, Any] = {
            "id": sid,
            "title": title,
            "folder": folder,
            "tags": tags,
            "body": body,
            "wordCount": count_spoken_words(body),
            "createdAt": now_ms,
            "updatedAt": now_ms,
        }
        _atomic_write_json(_script_path(sid), script)
        return script


def update_script(script_id: str, data: dict[str, Any]) -> dict[str, Any] | None:
    """Update an existing script atomically; returns None if not found."""
    sid = _validate_script_id(script_id)
    if not isinstance(data, dict):
        raise ValueError("Script payload must be a JSON object")

    with _LOCK:
        path = _script_path(sid)
        existing = _read_script_file(path)
        if existing is None:
            return None

        title = existing["title"]
        if "title" in data:
            title = _clean_text_field(
                data.get("title"),
                field_name="title",
                max_len=MAX_TITLE_CHARS,
                default="Untitled script",
            ) or "Untitled script"

        folder = existing["folder"]
        if "folder" in data:
            folder = _clean_text_field(
                data.get("folder"),
                field_name="folder",
                max_len=MAX_FOLDER_CHARS,
            )

        tags = existing["tags"]
        if "tags" in data:
            tags = _clean_tags(data.get("tags"))

        body = existing["body"]
        if "body" in data:
            body = _clean_body(data.get("body"))

        now_ms = int(time.time() * 1000)
        updated: dict[str, Any] = {
            "id": sid,
            "title": title,
            "folder": folder,
            "tags": tags,
            "body": body,
            "wordCount": count_spoken_words(body),
            "createdAt": existing["createdAt"],
            "updatedAt": max(now_ms, existing["updatedAt"] + 1),
        }
        _atomic_write_json(path, updated)
        return updated


def delete_script(script_id: str) -> bool:
    """Delete a script by ID; returns True if deleted, False if missing."""
    sid = _validate_script_id(script_id)
    with _LOCK:
        path = _script_path(sid)
        try:
            path.unlink()
            return True
        except FileNotFoundError:
            return False


def _derive_title(filename: str) -> str:
    stem = Path(os.path.basename(filename)).stem.strip()
    if not stem:
        return "Imported script"
    return stem[:MAX_TITLE_CHARS]


def _parse_plain_text(raw_bytes: bytes) -> str:
    text = raw_bytes.decode("utf-8-sig", errors="replace")
    normalized = _normalize_newlines(text)
    collapsed = _BLANK_COLLAPSE_RE.sub("\n\n", normalized).strip()
    if len(collapsed) > MAX_BODY_CHARS:
        raise ValueError(f"Imported script exceeds maximum length of {MAX_BODY_CHARS} characters")
    return collapsed


def _parse_srt(raw_bytes: bytes) -> str:
    text = raw_bytes.decode("utf-8-sig", errors="replace")
    normalized = _normalize_newlines(text)
    blocks = re.split(r"\n{2,}", normalized)
    cues: list[str] = []

    for block in blocks:
        lines: list[str] = []
        for raw_line in block.split("\n"):
            line = raw_line.strip()
            if not line:
                continue
            if not lines and _SRT_INDEX_RE.fullmatch(line):
                continue
            if _SRT_TIME_RE.match(line):
                continue
            cleaned = _SRT_TAG_RE.sub("", line).strip()
            if cleaned:
                lines.append(cleaned)
        if lines:
            cues.append(" ".join(lines))

    paragraphs: list[str] = []
    current: list[str] = []
    current_len = 0
    for cue in cues:
        if current and (
            _SPEAKER_PREFIX_RE.match(cue)
            or cue.startswith(">>")
            or (current_len >= 120 and current[-1][-1:] in ".!?")
        ):
            paragraphs.append(" ".join(current))
            current = []
            current_len = 0
        current.append(cue)
        current_len += len(cue) + 1
    if current:
        paragraphs.append(" ".join(current))

    body = "\n\n".join(paragraphs).strip()
    if len(body) > MAX_BODY_CHARS:
        raise ValueError(f"Imported script exceeds maximum length of {MAX_BODY_CHARS} characters")
    return body


def _parse_docx(raw_bytes: bytes) -> str:
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw_bytes), "r")
    except (zipfile.BadZipFile, OSError) as exc:
        raise ValueError("Invalid DOCX file") from exc

    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_DOCX_ENTRIES:
            raise ValueError(f"DOCX archive has too many entries (max {MAX_DOCX_ENTRIES})")

        doc_infos = [info for info in infos if info.filename == "word/document.xml"]
        if len(doc_infos) != 1:
            raise ValueError("DOCX is missing a valid word/document.xml")

        doc_info = doc_infos[0]
        if doc_info.file_size > MAX_DOCX_XML_BYTES:
            raise ValueError("DOCX document.xml exceeds size limit")
        if doc_info.file_size > MAX_DOCX_RATIO_MIN_SIZE:
            comp = doc_info.compress_size
            if comp <= 0 or doc_info.file_size > comp * MAX_DOCX_COMPRESSION_RATIO:
                raise ValueError("DOCX compression ratio exceeds safety limit")

        try:
            with zf.open(doc_info, "r") as stream:
                xml_bytes = stream.read(MAX_DOCX_XML_BYTES + 1)
        except (zipfile.BadZipFile, RuntimeError, OSError) as exc:
            raise ValueError("Could not read DOCX document.xml") from exc

        if len(xml_bytes) > MAX_DOCX_XML_BYTES:
            raise ValueError("DOCX document.xml exceeds size limit")

    lower_bytes = xml_bytes.lower()
    if b"<!doctype" in lower_bytes or b"<!entity" in lower_bytes:
        raise ValueError("DOCX XML DTD/entities are not allowed")

    try:
        xml_text = xml_bytes.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("DOCX document.xml is not valid UTF-8") from exc

    lower_text = xml_text.lower()
    if "<!doctype" in lower_text or "<!entity" in lower_text:
        raise ValueError("DOCX XML DTD/entities are not allowed")

    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise ValueError("DOCX document.xml is malformed") from exc

    p_tag = f"{{{_WORD_NS}}}p"
    t_tag = f"{{{_WORD_NS}}}t"
    br_tag = f"{{{_WORD_NS}}}br"
    cr_tag = f"{{{_WORD_NS}}}cr"
    tab_tag = f"{{{_WORD_NS}}}tab"

    paragraphs: list[str] = []
    for elem in root.iter(p_tag):
        parts: list[str] = []
        for node in elem.iter():
            if node.tag == t_tag and node.text:
                parts.append(node.text)
            elif node.tag in (br_tag, cr_tag):
                parts.append("\n")
            elif node.tag == tab_tag:
                parts.append("\t")
        para = "".join(parts).strip()
        if para:
            paragraphs.append(para)

    body = _normalize_newlines("\n\n".join(paragraphs))
    body = _BLANK_COLLAPSE_RE.sub("\n\n", body).strip()
    if len(body) > MAX_BODY_CHARS:
        raise ValueError(f"Imported script exceeds maximum length of {MAX_BODY_CHARS} characters")
    return body


def _parse_pdf(raw_bytes: bytes) -> str:
    if b"%PDF-" not in raw_bytes[:1024]:
        raise ValueError("Invalid PDF file")
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise ValueError("PDF support is not installed") from exc

    try:
        reader = PdfReader(io.BytesIO(raw_bytes), strict=False)
        if reader.is_encrypted:
            raise ValueError("Encrypted PDF files are not supported")
        num_pages = len(reader.pages)
        if num_pages > MAX_PDF_PAGES:
            raise ValueError(f"PDF has too many pages (max {MAX_PDF_PAGES})")
        pages_text: list[str] = []
        total_len = 0
        for page in reader.pages:
            chunk = _normalize_newlines(page.extract_text() or "").strip()
            if not chunk:
                continue
            total_len += len(chunk) + 2
            if total_len > MAX_BODY_CHARS + 1024:
                raise ValueError(f"Imported script exceeds maximum length of {MAX_BODY_CHARS} characters")
            pages_text.append(chunk)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("Could not read PDF file") from exc

    body = _BLANK_COLLAPSE_RE.sub("\n\n", "\n\n".join(pages_text)).strip()
    if not body:
        raise ValueError("PDF contains no selectable text (scanned PDFs are not supported)")
    if len(body) > MAX_BODY_CHARS:
        raise ValueError(f"Imported script exceeds maximum length of {MAX_BODY_CHARS} characters")
    return body


def parse_imported_script(filename: str, raw_bytes: bytes) -> dict[str, str]:
    """Parse an uploaded .txt, .md, .srt, .docx, or .pdf script safely."""
    if not isinstance(filename, str) or not filename.strip():
        raise ValueError("filename is required")
    if not isinstance(raw_bytes, (bytes, bytearray)):
        raise ValueError("raw_bytes must be bytes")
    data = bytes(raw_bytes)
    if len(data) > MAX_IMPORT_BYTES:
        raise ValueError(f"Imported file exceeds maximum size of {MAX_IMPORT_BYTES} bytes")

    safe_name = os.path.basename(filename.replace("\\", "/")).strip()
    ext = os.path.splitext(safe_name)[1].lower()
    if ext not in SUPPORTED_IMPORT_EXTS:
        raise ValueError("Unsupported file format (allowed: .txt, .md, .srt, .docx, .pdf)")

    if ext in (".txt", ".md"):
        body = _parse_plain_text(data)
    elif ext == ".srt":
        body = _parse_srt(data)
    elif ext == ".pdf":
        body = _parse_pdf(data)
    else:
        body = _parse_docx(data)

    return {
        "title": _derive_title(safe_name),
        "body": body,
        "format": ext.lstrip("."),
    }
