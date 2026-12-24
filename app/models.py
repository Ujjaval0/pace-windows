"""Language pack manifest, safe archive extraction, and active model resolution."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import shutil
import stat
import tarfile
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

from . import paths

DEFAULT_PACK_ID = "en"
ALLOWED_MODEL_HOSTS = frozenset({
    "github.com",
    "objects.githubusercontent.com",
    "huggingface.co",
})
MAX_ARCHIVE_FILES = 64
MAX_ARCHIVE_BYTES = 512 * 1024 * 1024
MAX_DOWNLOAD_BYTES = 256 * 1024 * 1024
_STREAM_CHUNK_BYTES = 64 * 1024
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")

_LOCK = threading.RLock()
_LOADED_PACK_ID = DEFAULT_PACK_ID

# Official k2-fsa/sherpa-onnx streaming Zipformer model families.
# Only bundled English carries verified SHA-256 hashes (matching scripts/setup.ps1).
# Optional packs intentionally remain unpinned (downloadUrl=None, sha256=None) until
# release archive hashes are independently pinned.
LANGUAGE_PACKS: dict[str, dict[str, Any]] = {
    "en": {
        "id": "en",
        "name": "English",
        "label": "English (US)",
        "modelName": paths.MODEL_NAME,
        "bundled": True,
        "sizeMb": 70,
        "downloadUrl": None,
        "sha256": None,
        "sha256Pinned": True,
        "files": {
            "tokens": paths.MODEL_TOKENS,
            "encoder": paths.MODEL_ENCODER,
            "decoder": paths.MODEL_DECODER,
            "joiner": paths.MODEL_JOINER,
        },
        "fileSha256": {
            paths.MODEL_TOKENS: "49E3C2646595FD907228B3C6787069658F67B17377C60AEB8619C4551B2316FB",
            paths.MODEL_ENCODER: "563FDE436D16CF7607CF408CD6B30909819D03162652EF389C2450CED3F45AC1",
            paths.MODEL_DECODER: "7BF787F90B194B307E5A4AD6A34FADB4E748304C35F78A8D66358A05B13EE6EF",
            paths.MODEL_JOINER: "D944208D660D67C8D72CD2ACAEAC971FA5CEB8C80E76C1968148846FEDD6E297",
        },
    },
    "zh-en": {
        "id": "zh-en",
        "name": "Chinese + English",
        "label": "Bilingual Chinese / English",
        "modelName": "sherpa-onnx-streaming-zipformer-bilingual-zh-en-2023-02-20",
        "bundled": False,
        "sizeMb": 120,
        "downloadUrl": None,
        "sha256": None,
        "sha256Pinned": False,
        "files": None,
        "fileSha256": None,
    },
    "fr": {
        "id": "fr",
        "name": "French",
        "label": "French (Français)",
        "modelName": "sherpa-onnx-streaming-zipformer-fr-2023-04-14",
        "bundled": False,
        "sizeMb": 70,
        "downloadUrl": None,
        "sha256": None,
        "sha256Pinned": False,
        "files": None,
        "fileSha256": None,
    },
    "de": {
        "id": "de",
        "name": "German",
        "label": "German (Deutsch · Kroko)",
        "modelName": "sherpa-onnx-streaming-zipformer-de-kroko-2025-08-06",
        "bundled": False,
        "sizeMb": 70,
        "downloadUrl": None,
        "sha256": None,
        "sha256Pinned": False,
        "files": None,
        "fileSha256": None,
    },
    "es": {
        "id": "es",
        "name": "Spanish",
        "label": "Spanish (Español · Kroko)",
        "modelName": "sherpa-onnx-streaming-zipformer-es-kroko-2025-08-06",
        "bundled": False,
        "sizeMb": 70,
        "downloadUrl": None,
        "sha256": None,
        "sha256Pinned": False,
        "files": None,
        "fileSha256": None,
    },
}


def set_loaded_pack_id(pack_id: str) -> None:
    """Record the pack ID loaded by the current speech recognizer process."""
    with _LOCK:
        global _LOADED_PACK_ID
        _LOADED_PACK_ID = pack_id if pack_id in LANGUAGE_PACKS else DEFAULT_PACK_ID


def get_loaded_pack_id() -> str:
    with _LOCK:
        return _LOADED_PACK_ID


def _validate_pack_id(pack_id: Any) -> dict[str, Any]:
    if not isinstance(pack_id, str) or pack_id not in LANGUAGE_PACKS:
        raise ValueError("Unknown language pack ID")
    return LANGUAGE_PACKS[pack_id]


def _pack_dir(pack_id: str) -> Path:
    pack = _validate_pack_id(pack_id)
    if pack["bundled"]:
        return paths.model_dir()
    base = paths.models_dir()
    candidate = base / pack["id"]
    if candidate.resolve().parent != base.resolve():
        raise ValueError("Invalid language pack path")
    return candidate


def _safe_pack_dir(pack_id: str) -> Path | None:
    try:
        return _pack_dir(pack_id)
    except (PermissionError, OSError, ValueError):
        return None


def find_pack_files(pack_dir: Path, pack: dict[str, Any]) -> dict[str, Path] | None:
    """Return ``{tokens, encoder, decoder, joiner}`` Paths if complete, else None."""
    try:
        if not pack_dir.is_dir():
            return None
        explicit = pack.get("files")
        if isinstance(explicit, dict):
            found: dict[str, Path] = {}
            for role in ("tokens", "encoder", "decoder", "joiner"):
                fname = explicit.get(role)
                if not fname:
                    return None
                fpath = pack_dir / fname
                if not fpath.is_file():
                    return None
                found[role] = fpath
            return found

        # For manually installed optional packs, locate standard sherpa-onnx filenames
        # inside the pack root (or a single nested directory).
        search_dirs = [pack_dir]
        for child in pack_dir.iterdir():
            if child.is_dir():
                search_dirs.append(child)
        for root in search_dirs:
            tokens = root / "tokens.txt"
            if not tokens.is_file():
                continue
            onnx_files = sorted(p for p in root.iterdir() if p.is_file() and p.suffix.lower() == ".onnx")
            enc = next((p for p in onnx_files if "encoder" in p.name.lower() and "int8" in p.name.lower()), None)
            enc = enc or next((p for p in onnx_files if "encoder" in p.name.lower()), None)
            dec = next((p for p in onnx_files if "decoder" in p.name.lower() and "int8" not in p.name.lower()), None)
            dec = dec or next((p for p in onnx_files if "decoder" in p.name.lower()), None)
            joi = next((p for p in onnx_files if "joiner" in p.name.lower() and "int8" in p.name.lower()), None)
            joi = joi or next((p for p in onnx_files if "joiner" in p.name.lower()), None)
            if enc and dec and joi:
                return {"tokens": tokens, "encoder": enc, "decoder": dec, "joiner": joi}
        return None
    except (PermissionError, OSError):
        return None


def _is_pack_installed(pack_id: str) -> bool:
    pack = LANGUAGE_PACKS[pack_id]
    pdir = _safe_pack_dir(pack_id)
    if pdir is None:
        return False
    return find_pack_files(pdir, pack) is not None


def _load_active_pack_id_locked() -> str:
    try:
        cfg_path = paths.model_config_path()
        if not cfg_path.is_file():
            return DEFAULT_PACK_ID
        if cfg_path.stat().st_size > 16 * 1024:
            return DEFAULT_PACK_ID
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return DEFAULT_PACK_ID
        pid = raw.get("activeId")
        if isinstance(pid, str) and pid in LANGUAGE_PACKS:
            return pid
        return DEFAULT_PACK_ID
    except Exception:
        return DEFAULT_PACK_ID


def _save_active_pack_id_locked(pack_id: str) -> None:
    cfg_path = paths.model_config_path()
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"activeId": pack_id}, separators=(",", ":")).encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(
        prefix=".model-cfg-",
        suffix=".tmp",
        dir=str(cfg_path.parent),
    )
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, cfg_path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def resolve_active_model_dir() -> tuple[str, Path, dict[str, Path] | None]:
    """Return ``(pack_id, model_dir, required_files_or_none)``.

    Falls back cleanly to bundled English when the selected pack is missing,
    incomplete, or storage cannot be read.
    """
    with _LOCK:
        candidate_id = _load_active_pack_id_locked()
    if candidate_id != DEFAULT_PACK_ID:
        pack = LANGUAGE_PACKS[candidate_id]
        pdir = _safe_pack_dir(candidate_id)
        if pdir is not None:
            files = find_pack_files(pdir, pack)
            if files is not None:
                return candidate_id, pdir, files

    en_pack = LANGUAGE_PACKS[DEFAULT_PACK_ID]
    en_dir = paths.model_dir()
    return DEFAULT_PACK_ID, en_dir, find_pack_files(en_dir, en_pack)


def _validate_download_url(url: str) -> str:
    if not isinstance(url, str) or not url.strip():
        raise ValueError("Download URL is required")
    parsed = urllib.parse.urlsplit(url.strip())
    if parsed.scheme.lower() != "https":
        raise ValueError("Only HTTPS model downloads are allowed")
    if parsed.username or parsed.password:
        raise ValueError("Credentials are not allowed in model URLs")
    host = (parsed.hostname or "").lower()
    if host not in ALLOWED_MODEL_HOSTS:
        raise ValueError(f"Model download host not allowed: {host!r}")
    if parsed.port not in (None, 443):
        raise ValueError("Non-default HTTPS ports are not allowed")
    return url.strip()


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        resolved = urllib.parse.urljoin(req.full_url, newurl)
        _validate_download_url(resolved)
        return super().redirect_request(req, fp, code, msg, headers, resolved)


def _download_verified_archive(url: str, expected_sha256: str, dest_path: Path) -> None:
    validated_url = _validate_download_url(url)
    if not isinstance(expected_sha256, str) or not _SHA256_RE.fullmatch(expected_sha256):
        raise ValueError("SHA-256 pin required — manual install supported")

    opener = urllib.request.build_opener(_SafeRedirectHandler())
    req = urllib.request.Request(validated_url, headers={"User-Agent": "Pace-Windows"})
    hasher = hashlib.sha256()
    total = 0

    try:
        with opener.open(req, timeout=30) as resp:
            _validate_download_url(resp.geturl())
            with open(dest_path, "wb") as out:
                while True:
                    chunk = resp.read(_STREAM_CHUNK_BYTES)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > MAX_DOWNLOAD_BYTES:
                        raise ValueError("Model archive exceeds maximum download size")
                    hasher.update(chunk)
                    out.write(chunk)
    except Exception:
        try:
            dest_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise

    actual = hasher.hexdigest().lower()
    if not hmac.compare_digest(actual, expected_sha256.lower()):
        try:
            dest_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise ValueError("SHA-256 mismatch for downloaded model archive")


def _validate_rel_member_path(name: str, target_root: Path) -> Path:
    if not name or "\x00" in name:
        raise ValueError("Archive contains invalid entry name")
    normalized = name.replace("\\", "/")
    if normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized):
        raise ValueError(f"Archive contains absolute path: {name!r}")
    parts = [p for p in normalized.split("/") if p not in ("", ".")]
    if not parts or ".." in parts:
        raise ValueError(f"Archive contains unsafe path traversal: {name!r}")
    dest = (target_root / Path(*parts)).resolve()
    try:
        dest.relative_to(target_root)
    except ValueError as exc:
        raise ValueError(f"Archive entry escapes target directory: {name!r}") from exc
    return dest


def safe_extract_tar_or_zip(
    archive_path: Path,
    target_dir: Path,
    *,
    max_files: int = MAX_ARCHIVE_FILES,
    max_bytes: int = MAX_ARCHIVE_BYTES,
) -> None:
    """Safely extract a zip or tar archive rejecting zip-slip, links, and bombs."""
    target_dir.mkdir(parents=True, exist_ok=True)
    target_root = target_dir.resolve()
    lower_name = archive_path.name.lower()

    if lower_name.endswith(".zip"):
        try:
            zf = zipfile.ZipFile(archive_path, "r")
        except (zipfile.BadZipFile, OSError) as exc:
            raise ValueError("Invalid zip archive") from exc
        with zf:
            infos = zf.infolist()
            if len(infos) > max_files:
                raise ValueError("Archive contains too many entries")
            total_written = 0
            for info in infos:
                mode = (info.external_attr >> 16) & 0o170000
                if mode == stat.S_IFLNK:
                    raise ValueError("Archive symlinks are not allowed")
                if info.is_dir():
                    continue
                if mode not in (0, stat.S_IFREG):
                    raise ValueError("Archive special files are not allowed")
                dest = _validate_rel_member_path(info.filename, target_root)
                dest.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as src, open(dest, "wb") as out:
                    while True:
                        chunk = src.read(_STREAM_CHUNK_BYTES)
                        if not chunk:
                            break
                        total_written += len(chunk)
                        if total_written > max_bytes:
                            raise ValueError("Archive exceeds maximum extracted size")
                        out.write(chunk)
        return

    if lower_name.endswith((".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tar.xz")):
        try:
            tf = tarfile.open(archive_path, mode="r:*")
        except (tarfile.TarError, OSError) as exc:
            raise ValueError("Invalid tar archive") from exc
        with tf:
            members = tf.getmembers()
            if len(members) > max_files:
                raise ValueError("Archive contains too many entries")
            total_written = 0
            for member in members:
                if member.issym() or member.islnk():
                    raise ValueError("Archive links are not allowed")
                if member.isdir():
                    continue
                if not member.isfile():
                    raise ValueError("Archive special files are not allowed")
                dest = _validate_rel_member_path(member.name, target_root)
                dest.parent.mkdir(parents=True, exist_ok=True)
                src = tf.extractfile(member)
                if src is None:
                    continue
                with src, open(dest, "wb") as out:
                    while True:
                        chunk = src.read(_STREAM_CHUNK_BYTES)
                        if not chunk:
                            break
                        total_written += len(chunk)
                        if total_written > max_bytes:
                            raise ValueError("Archive exceeds maximum extracted size")
                        out.write(chunk)
        return

    raise ValueError("Unsupported archive format (expected .zip or .tar.*)")


def list_packs() -> dict[str, Any]:
    """Return active language pack ID and full manifest with installation status."""
    with _LOCK:
        stored_active = _load_active_pack_id_locked()
        active_id = stored_active if _is_pack_installed(stored_active) else DEFAULT_PACK_ID
        packs_out: list[dict[str, Any]] = []
        for pid, pack in LANGUAGE_PACKS.items():
            installed = _is_pack_installed(pid)
            pinned = bool(pack.get("sha256Pinned"))
            has_download = bool(pack.get("downloadUrl")) and isinstance(pack.get("sha256"), str) and bool(
                _SHA256_RE.fullmatch(pack["sha256"])
            )
            if pack["bundled"]:
                note = "Bundled and SHA-256 verified"
            elif installed:
                note = "Installed locally"
            elif not pinned or not has_download:
                note = "SHA-256 pin required — manual install supported"
            else:
                note = "Available for verified download"
            packs_out.append({
                "id": pid,
                "name": pack["name"],
                "label": pack["label"],
                "modelName": pack["modelName"],
                "bundled": bool(pack["bundled"]),
                "installed": installed,
                "active": pid == active_id,
                "sizeMb": int(pack["sizeMb"]),
                "sha256Pinned": pinned,
                "available": has_download,
                "manualInstall": not pack["bundled"] and not has_download,
                "statusNote": note,
            })
        return {
            "activeId": active_id,
            "packs": packs_out,
        }


def select_pack(pack_id: str) -> dict[str, Any]:
    """Persist *pack_id* as the active language pack."""
    _validate_pack_id(pack_id)
    with _LOCK:
        if not _is_pack_installed(pack_id):
            raise ValueError("Language pack is not installed")
        _save_active_pack_id_locked(pack_id)
        return {
            "ok": True,
            "activeId": pack_id,
            "restartRequired": pack_id != _LOADED_PACK_ID,
        }


def install_pack(pack_id: str) -> dict[str, Any]:
    """Download, verify SHA-256, and safely extract an allowlisted optional pack."""
    pack = _validate_pack_id(pack_id)
    if pack["bundled"]:
        return {
            "ok": True,
            "id": pack_id,
            "installed": _is_pack_installed(pack_id),
            "message": "Bundled English pack is already included.",
        }
    url = pack.get("downloadUrl")
    sha256 = pack.get("sha256")
    if not pack.get("sha256Pinned") or not url or not isinstance(sha256, str) or not _SHA256_RE.fullmatch(sha256):
        raise ValueError("SHA-256 pin required — manual install supported")

    dest_dir = _pack_dir(pack_id)
    dest_dir.parent.mkdir(parents=True, exist_ok=True)
    suffix = ".tar.bz2" if str(url).lower().endswith(".tar.bz2") else (
        ".tar.gz" if str(url).lower().endswith((".tar.gz", ".tgz")) else ".zip"
    )
    with tempfile.TemporaryDirectory(prefix=f".install-{pack_id}-", dir=str(dest_dir.parent)) as tmp:
        tmp_path = Path(tmp)
        archive_path = tmp_path / f"model{suffix}"
        stage_dir = tmp_path / "extracted"
        _download_verified_archive(str(url), sha256, archive_path)
        safe_extract_tar_or_zip(archive_path, stage_dir)
        if find_pack_files(stage_dir, pack) is None:
            raise ValueError("Downloaded archive is missing required sherpa-onnx model files")
        with _LOCK:
            backup_dir: Path | None = None
            if dest_dir.exists():
                backup_dir = tmp_path / "old"
                os.replace(dest_dir, backup_dir)
            try:
                os.replace(stage_dir, dest_dir)
            except Exception:
                if backup_dir is not None and backup_dir.exists() and not dest_dir.exists():
                    os.replace(backup_dir, dest_dir)
                raise
    return {
        "ok": True,
        "id": pack_id,
        "installed": True,
    }


def remove_pack(pack_id: str) -> dict[str, Any]:
    """Remove a non-bundled language pack and revert active selection to ``en`` if needed."""
    pack = _validate_pack_id(pack_id)
    if pack["bundled"]:
        raise ValueError("Cannot remove bundled English language pack")
    with _LOCK:
        target = _pack_dir(pack_id)
        if target.exists():
            shutil.rmtree(target)
        active = _load_active_pack_id_locked()
        if active == pack_id:
            _save_active_pack_id_locked(DEFAULT_PACK_ID)
            active = DEFAULT_PACK_ID
        return {
            "ok": True,
            "id": pack_id,
            "activeId": active,
        }
