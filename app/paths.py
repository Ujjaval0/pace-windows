"""Path resolution for source checkouts and PyInstaller-frozen builds."""
from __future__ import annotations

import os
import sys
from pathlib import Path

MODEL_NAME = "sherpa-onnx-streaming-zipformer-en-2023-06-26"
MODEL_TOKENS = "tokens.txt"
MODEL_ENCODER = "encoder-epoch-99-avg-1-chunk-16-left-128.int8.onnx"
MODEL_DECODER = "decoder-epoch-99-avg-1-chunk-16-left-128.onnx"
MODEL_JOINER = "joiner-epoch-99-avg-1-chunk-16-left-128.int8.onnx"


def resource_root() -> Path:
    """Return the root directory containing bundled read-only app resources."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)  # type: ignore[attr-defined]
    return Path(__file__).resolve().parent.parent


def public_dir() -> Path:
    """Return the directory containing static frontend assets."""
    return resource_root() / "public"


def model_dir() -> Path:
    """Return the directory containing the local speech model."""
    return resource_root() / MODEL_NAME


def models_dir() -> Path:
    """Return the writable per-user directory storing optional language packs."""
    return user_data_dir() / "models"


def model_config_path() -> Path:
    """Return the path to the active language pack configuration JSON."""
    return user_data_dir() / "model_config.json"


def icon_path() -> Path:
    """Return the path to the Windows application icon."""
    return resource_root() / "assets" / "pace.ico"


def user_data_dir() -> Path:
    """Return the writable per-user data directory, creating it on demand."""
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        path = Path(base) / "Pace"
    elif sys.platform == "darwin":
        path = Path.home() / "Library" / "Application Support" / "Pace"
    else:
        base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
        path = Path(base) / "Pace"
    path.mkdir(parents=True, exist_ok=True)
    return path
