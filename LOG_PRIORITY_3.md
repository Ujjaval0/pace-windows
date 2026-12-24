# Priority 3 Log — Clickers & Hotkeys, Off-Script Recovery & Language Packs

**Date:** 2026-12-24
**Previous commit:** `52d11cc` (`priority 2: script library, imports, stage directions, live timer, and remote parity`)
**Status:** Verified & Passing QA Audit

---

## Scope Delivered

### 1. Generic Clicker / Foot Pedal & Remappable Hotkeys
- **Frontend ([public/index.html](public/index.html), [public/pace.js](public/pace.js)):**
  - Out-of-the-box support for `PageUp` / `PageDown` (presentation clickers & foot pedals) alongside all default shortcuts.
  - Added dynamic `#shortcutsGrid` and collapsible **Keybinds & clickers** remapper (`#keybindDetails`, `#keybindList`, `#resetKeybinds`) in Settings (`#guide`) covering 17 actions: `toggleMic`, `toggleAuto`, `lineUp`, `lineDown`, `paraUp`, `paraDown`, `restart`, `toggleReadAll`, `toggleCamera`, `toggleMirror`, `toggleVertical`, `togglePin`, `wpmDown`, `wpmUp`, `openScript`, `focusMode`, and `reanchor`.
  - Ignores bare modifier keys, cancels capture cleanly on `Escape` without closing `#guide`, auto-clears conflicting duplicates with a brief notice, keeps `Escape` (closing dialogs/focus/countdown) and `Ctrl+Enter` (`#editor` Write pane) hardcoded for safety, and persists mappings in `localStorage.paceKeybinds`.

### 2. Off-Script Recovery UX
- **Frontend ([public/index.html](public/index.html), [public/pace.js](public/pace.js)):**
  - Added explicit `trackingState` (`'idle' | 'locked' | 'searching'`), included in `publish()`.
  - When listening and unpaused, `missCount >= 3` transitions to `'searching'`: status switches to a pulsing amber/secondary **`Ad-libbing · Searching…`** indicator and displays compact footer button **`Re-anchor`** (`#reanchorBtn`), which resets the recognizer and DP anchor cleanly to the current line (`pos`).
  - Re-matching after `'searching'` transitions back to `'locked'`, triggers a 1-shot `.relock-pulse` animation on `#marker`, and shows a brief `"Back on script"` note.

### 3. Optional Downloadable Language Packs Architecture & UI
- **Backend ([app/models.py](app/models.py), [app/paths.py](app/paths.py), [app/server.py](app/server.py)):**
  - Added `paths.models_dir()` (`%APPDATA%\Pace\models`) and `paths.model_config_path()` (`%APPDATA%\Pace\model_config.json`).
  - Created `LANGUAGE_PACKS` manifest using verified official `k2-fsa/sherpa-onnx` streaming Zipformer model names only (no invented hashes or unverified Hindi model names):
    - `en` — Bundled English (`sherpa-onnx-streaming-zipformer-en-2023-06-26`) with the 4 exact pinned SHA-256 hashes from `scripts/setup.ps1`.
    - Optional packs: `zh-en`, `fr`, `de`, `es` — marked `downloadUrl: None`, `sha256: None`, `sha256Pinned: False`, `available: False`, `manualInstall: True` so unverified downloads are strictly refused.
  - Enforced HTTPS-only `ALLOWED_MODEL_HOSTS` (`github.com`, `objects.githubusercontent.com`, `huggingface.co`), blocked embedded credentials/non-443 ports/cross-host redirects, verified pinned SHA-256 via `hmac.compare_digest` with stream caps (`256 MB` download / `512 MB` extract / `64` files), and rejected zip-slip, absolute/drive paths, symlinks, hardlinks, and special files in `safe_extract_tar_or_zip()`.
  - Atomic `model_config.json` storage with `PermissionError`/`OSError` fallback and guaranteed fallback to bundled `en` when a selected pack is missing or corrupt.
  - Added loopback-only endpoints (`CSP: default-src 'none'; frame-ancestors 'none'`, strict `Host`/`Origin`/JSON/`4 KB` cap, `404`/`405` on LAN): `GET /api/models`, `POST /api/models/select`, `POST /api/models/install`, `DELETE /api/models/<id>`.
  - Wired `_load_speech_engine()` to `models.resolve_active_model_dir()` and `models.set_loaded_pack_id()`.
- **Frontend ([public/index.html](public/index.html), [public/pace.js](public/pace.js)):**
  - Added **Language packs** card (`#langPacksCard`) inside Settings populated via strict `textContent` from `GET /api/models` (graceful offline fallback).
  - `Use` calls `POST /api/models/select` (with `"Restart Pace to apply"` notice when `restartRequired: true`), `Install` is strictly disabled unless `sha256Pinned && available`, and `Remove` uses inline 2-step confirmation (no `window.confirm`).

### 4. Priority 2 Polish Items Closed
- Added `extractSpokenPreviewTokens()` so `#lanRemote` mobile preview strips raw `[CUE]`, `HOST:`, `---`, and `**...**` markers cleanly via `textContent` while staying aligned 1-to-1 with desktop `nodes[]`.
- Updated `propose()` to balance `**` markers when removing the first or last word of a multi-word bold span.

---

## Bugs Caught & Fixed During Build / QA

1. **Test helper filenames for bundled `en` fallback (`tests/test_models.py`)**
   - Caught during `backend-dev`'s full suite run (58/59): fallback test helper created generic filenames instead of `paths.MODEL_*`. Fixed immediately -> **59/59 PASS**.
2. **Pack field name mismatch (`public/pace.js:395-403`)**
   - Caught by `qa-auditor`: `renderLanguagePacks()` checked `pack.sizeMB` / `pack.language`, whereas `app/models.py` returns `sizeMb` / `label`, hiding language subtitle and `~70 MB` / `~120 MB` size labels.
   - **Fix:** Updated `renderLanguagePacks()` to read `pack.label || pack.language` and `pack.sizeMb ?? pack.sizeMB` and re-verified with `npm test`.

---

## Files Changed

| File | Summary |
|---|---|
| `app/paths.py` | Added `models_dir()` and `model_config_path()` |
| `app/models.py` | New language pack registry, pinned SHA-256 manifest, safe downloader & archive extractor, atomic config & fallback |
| `app/server.py` | Loopback-only `/api/models*` endpoints with strict validation & `4 KB` cap; wired `_load_speech_engine()` |
| `public/index.html` | Off-script searching/`Re-anchor`/`.relock-pulse` UI, dynamic `#shortcutsGrid` + `#keybindDetails`, `#langPacksCard` |
| `public/pace.js` | `PageUp`/`PageDown` + 17 remappable hotkeys, `trackingState` + `reanchorNow()`, Language packs client + `label`/`sizeMb` fix, clean LAN preview stripping, balanced `**` removal |
| `tests/test_models.py` | 9 new unit & live HTTP tests (manifest, traversal, atomic config, `PermissionError`, unpinned refusal, redirect/URL/SHA-256 guards, zip-slip/symlinks, HTTP security) |
| `tests/test_security_regressions.py` | Added LAN isolation checks (`404`/`405`) for `/api/models*` |
| `tests/reader.test.cjs` | Tests for `PageUp`/`PageDown`, keybind remap/cancel/conflict/reset, Language packs UI, off-script recovery, and stripped LAN preview |

---

## Verification Results

- **Python unit tests:** `.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"` → **59/59 PASS** (`46.966s`)
- **Playwright E2E tests:** `npm test` → **11/11 PASS** (re-run verified after `label`/`sizeMb` fix; `0` console errors, `0` page errors)
- **Live QA probe:** `failed: []`, `consoleErrors: []`, `pageErrors: []`, `stderr: ""`
- **Security/CSP check:** No fake hashes/URLs; HTTPS host allowlist + `hmac.compare_digest` SHA-256 check + zip-slip/symlink/hardlink guards; `/api/models*` strictly loopback-only; zero `innerHTML`, `window.confirm`, inline `onclick`, external URLs, or mojibake.
- **Visual audit:** Verified screenshots in both **Warm Paper** and **Cobalt Slate** (off-script `Searching…` + `Re-anchor`, Language packs card, Keybinds & clickers remapper, clean mobile LAN preview).
