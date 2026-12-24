# Priority 1 Log — Overlay, Camera Layouts, Practice Studio & Quick Wins

**Date:** 2026-12-24
**Baseline commit:** `f9aab11` (`first version`)
**Status:** Verified & Passing QA Audit

---

## Scope Delivered

### 1. Always-On-Top & Overlay Opacity Controls
- **Backend ([app/main.py](app/main.py)):**
  - Added `MIN_WINDOW_OPACITY = 0.35`, `MAX_WINDOW_OPACITY = 1.0`, `_extract_hwnd`, `_validate_opacity`, `_apply_on_top`, and `_apply_opacity`.
  - Hoisted `PaceApi` to module level with thread-safe state/closing guards and teardown cleanup (`closing=True`, clears refs, resets state).
  - Public `PaceApi` surface: `set_theme(bg_hex, is_dark, text_hex="#18181b")`, `set_on_top(enabled: bool)`, `set_opacity(opacity: float)`, and `get_window_state()`.
  - Strict validation rejects non-bool `set_on_top` inputs and bool/`NaN`/`inf`/non-numeric/`10**400` `set_opacity` inputs; clamps opacity to `[0.35, 1.0]`.
  - Win32 `SetWindowPos` (`HWND_TOPMOST`/`HWND_NOTOPMOST`) fallback for `on_top`, and `WS_EX_LAYERED` + `SetLayeredWindowAttributes` (reused without flicker once enabled, skipped when opacity stays `1.0`) plus WinForms `native.Opacity` fallback.
- **Frontend ([public/index.html](public/index.html), [public/pace.js](public/pace.js)):**
  - Added header Always-on-Top pin toggle (`#pinBtn`, shortcut `T`) with PyWebView availability-aware tooltip.
  - Added **Display & window** card inside Settings (`#guide`) with **Overlay opacity** slider (`35%–100%`, `#opacitySlider`, `#opacityVal`).
  - Guarded all `window.pywebview?.api` calls safely for browser/test mode; persisted `paceOnTop` and `paceOpacity` in `localStorage`.

### 2. Camera Preview Layout Modes & Adjustable Eyeline
- **Frontend ([public/index.html](public/index.html), [public/pace.js](public/pace.js)):**
  - Added 3 camera preview modes toggled inside `#camPane` (`button[data-cam-layout]`, persisted in `localStorage.paceCamLayout`):
    - `side` — side-by-side preview
    - `top` — top-center horizontal strip near the webcam lens
    - `pip` — compact draggable floating PiP clamped inside `#workspace` (re-clamped on resize via `ResizeObserver`, persisted in `localStorage.paceCamPipPos`)
  - Added **Eyeline height** slider (`15%–60%`, `#eyelineSlider`, `#eyelineVal`) updating `--eyeline` live and re-running `layout()`.

### 3. Local Practice Recording, Replay & Speaking Summary
- **Frontend ([public/index.html](public/index.html), [public/pace.js](public/pace.js)):**
  - Added `#camRecordBtn`, `#recHud`, `#countdownOverlay`, and `#takeReview` dialog.
  - 100% local `MediaRecorder` capture with feature-detected MIME fallback (`vp9,opus` → `vp8,opus` → `video/webm`), audio opt-in with graceful video-only fallback when mic is denied/missing.
  - Optional `3-2-1` countdown (`#recCountdown` toggle in Settings) abortable via Cancel or `Escape`.
  - Live speaking telemetry hooked into `transcript()` during recording: duration (`mm:ss`), total words heard, actual WPM, pause count (gaps `>= 1.5s`), and filler word hits (`um`, `uh`, `er`, `ah`, `like`).
  - `#takeReview` provides local `<video controls>` playback via `URL.createObjectURL(blob)` with proper `URL.revokeObjectURL` cleanup on close, discard, new take, and `pagehide`, plus `.webm` download, Discard, and Record again.

### 4. Quick Wins
- Restored visible **Mirror** (`#mirror`, shortcut `H`) and **Flip** (`#vertical`, shortcut `V`) footer buttons synced with `isMirrored`/`isVertical` across desktop and remotes.
- Removed duplicate `.seg` CSS override in `public/index.html` so the neutral segmented pill style renders cleanly in both **Warm Paper** and **Cobalt Slate**.
- Updated Settings **Shortcuts** grid (`C`, `H`, `V`, `T`) and **Voice commands** card to document existing voice-edit commands (`remove this part`, `replace this sentence with…`, `confirm`, `cancel`).

---

## Bugs Caught & Fixed During QA Audit

1. **Loopback CSP blocked `blob:` video playback and `GET /aliases` (`app/server.py`)**
   - Caught by strict `consoleErrors` Playwright check during Priority 1 implementation.
   - **Fix:** Added keyword-only `allow_blob_media` and `allow_self_connect` flags to `build_csp(...)`, enabled **only** for loopback reader responses (`media-src 'self' data: blob:;`, `connect-src 'self' ws://127.0.0.1:<port>;`). LAN CSP in `app/wireless.py` remains strictly locked down.
2. **`_load_aliases_locked()` raised HTTP 500 on `PermissionError` (`app/server.py:90`)**
   - Caught by `qa-auditor`: `_aliases_file()` and `path.is_file()` sat outside `try:`.
   - **Fix:** Moved both inside `try:` so `PermissionError`/`OSError` safely returns `{}`. Added regression test `test_load_aliases_returns_empty_on_permission_error` in `tests/test_security_regressions.py`.
3. **`MediaRecorder` async `onstop` race & double-click mic prompt (`public/pace.js`)**
   - Caught by `qa-auditor`: rapid stop → start could let Take #1's `onstop` corrupt Take #2's shared globals; double-clicking `Rec` during `await getUserMedia({ audio })` could launch overlapping prompts.
   - **Fix:** Closed each recorder's handlers over an isolated per-session `rs` object, detached globals immediately via `cleanupRecSession(rs)` guarded by `recSession === rs`, and added `recStarting` guard.
4. **Cosmetic note (non-blocking):** `cancel` chip in Settings `#voiceCmdsCard` wraps cleanly onto a second line at `1180×740`.

---

## Files Changed

| File | Summary |
|---|---|
| `app/main.py` | `PaceApi` always-on-top, opacity validation/clamping, Win32/WinForms helpers, teardown safety |
| `app/server.py` | Loopback-only CSP flags (`blob:` media, `'self'` connect); `PermissionError` guard in `_load_aliases_locked` |
| `public/index.html` | `#pinBtn`, Display & window Settings card, camera layout toggle, `#recHud`, `#countdownOverlay`, `#takeReview`, `#mirror`/`#vertical`, `.seg` fix, updated docs |
| `public/pace.js` | PyWebView guards & persistence, `side`/`top`/draggable `pip` layouts, `--eyeline`, per-session `MediaRecorder` studio + telemetry, `H`/`V`/`T` shortcuts |
| `tests/test_window_api.py` | 14 new unit tests for `PaceApi` & Win32/WinForms mocks |
| `tests/test_security_regressions.py` | CSP split tests (loopback vs LAN) + `PermissionError` regression test |
| `tests/reader.test.cjs` | Updated `#mirror`/`#vertical` test + new P1 UI/persistence/telemetry/console-error tests |

---

## Verification Results

- **Python unit tests:** `.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"` → **40/40 PASS** (`6.985s`)
- **Playwright E2E tests:** `npm test` → **8/8 PASS** (`4.47s`, `0` console errors, `0` page errors)
- **Live QA probe:** `failed: []`, `consoleErrors: []`, `pageErrors: []`, `stderr: ""`
- **Security/CSP check:** Zero `innerHTML`, `outerHTML`, `document.write`, inline `on*=`, external URLs, or mojibake introduced; LAN CSP untouched.
- **Visual audit:** Verified screenshots in both **Warm Paper** and **Cobalt Slate** (reader, Settings cards, camera `Top`/`PiP`, `#takeReview`).
