# Priority 2 Log — Script Library, Stage Directions, Live Timer & Remote Parity

**Date:** 2026-12-24
**Previous commit:** `aac196a` (`priority 1: overlay, camera layouts, practice studio, and quick wins`)
**Status:** Verified & Passing QA Audit

---

## Scope Delivered

### 1. Local Script Library & Hardened File Import
- **Backend ([app/scripts_store.py](app/scripts_store.py), [app/server.py](app/server.py)):**
  - Thread-safe atomic storage under `paths.user_data_dir() / "scripts"` (`tempfile.mkstemp` + `os.fsync` + `os.replace`, `RLock`, graceful `PermissionError`/`OSError` fallback on reads).
  - Strict `^[a-f0-9]{32}$` ID validation with `.resolve()` containment check, max 200 scripts, schema caps (`title<=120`, `folder<=60`, `tags<=10` each `<=30`, `body<=250_000`), and `count_spoken_words()` skipping `[cues]`, `---`/`***` dividers, and `SPEAKER:` prefixes while counting `**bold**` words.
  - `parse_imported_script()` supporting:
    - `.txt` / `.md` — UTF-8 BOM handling, `\r\n` normalization, collapsing 3+ blank lines while preserving paragraphs, cues, emphasis, and dividers.
    - `.srt` — strips sequence indices, timestamps, and basic tags into readable paragraphs.
    - `.docx` — stdlib `zipfile` + `xml.etree.ElementTree` reading **only** `word/document.xml` (no external dependency), rejecting `<!DOCTYPE`/`<!ENTITY` in bytes and text, max 2 MB upload, max 64 zip entries, max 4 MB uncompressed XML stream cap, and >50× compression-ratio zip-bomb guard.
  - Added `_BodyAwareServerConnection` in `app/server.py` (working around `websockets 17.4`'s rejection of non-zero `Content-Length` before `process_request`) enabling bounded bodies **only** on loopback `/api/scripts*` `POST`/`PUT`/`DELETE` (`512 KB` scripts, `3 MB` import JSON, `411` on `Transfer-Encoding`, `413` before reading oversized payloads, `415` on non-JSON, `403` on mismatched `Host`/`Origin`, `CSP: default-src 'none'; frame-ancestors 'none'`).
  - `/api/scripts*` is strictly loopback-only (`404` GET / `405` POST on LAN).
- **Frontend ([public/index.html](public/index.html), [public/pace.js](public/pace.js)):**
  - Added `Write` / `Library` tabs inside `#editor` side panel.
  - `Write` view: Title & Folder inputs, Save to library, Import (`.txt,.md,.srt,.docx`), Export (`.md`/`.txt` Blob download with `URL.revokeObjectURL`), clean paste normalization, and drag-and-drop import on `#editor` and `#stage`.
  - `Library` view: search box, folder filter, `+ New`, safe `textContent` list items (title, folder badge, spoken word count, estimated read time, updated time), Open, Duplicate, and inline 2-step Delete confirm (no `window.confirm`).
  - Graceful degradation to `localStorage.paceScript` when API is unreachable.

### 2. Spoken vs. Non-Spoken Script Cues (Stage Directions)
- **Frontend ([public/index.html](public/index.html), [public/pace.js](public/pace.js)):**
  - Shared `render()` (used by both desktop reader and `lanDisplay`) styles:
    - `[PAUSE 2s]`, `[SMILE]`, `[SWITCH SLIDE]` as muted `.cue` pills — **skipped** by the voice aligner and spoken word count / WPM math.
    - `---` / `***` standalone lines as `.script-divider` horizontal rules — **skipped** by aligner and word count.
    - Leading `HOST:` / `GUEST:` prefixes as `.speaker` pills — **skipped** by aligner and word count.
    - `**bold**` emphasis as `.emph` bold/accent spans — **tracked word-for-word** by the aligner and clickable.
  - Added `nodeCharRange` tracking so voice-edit preview/removal handles outer `**` markers accurately.

### 3. Live Take Timer, Target Duration & Rolling WPM Pacing Gauge
- Added footer `#takeClock` (elapsed time + remaining time using rolling 15s actual WPM when speaking or target `wpm` when idle) and `#paceBadge` (`Too fast` / `On pace` / `Slow`).
- Added `#targetDuration` setting (minutes, `0 = off`, persisted as `paceTargetMin`) showing `+m:ss over` / `m:ss left`.
- Resets cleanly on `restart` (`Top`) or script change.

### 4. Remote & LAN Remote Parity
- **Backend ([app/wireless.py](app/wireless.py)):** Added `auto_toggle`, `wpm_up`, `wpm_down`, `read_all`, `width_lens`, `width_studio`, `width_wide` to `VALID_REMOTE_ACTIONS`.
- **Frontend ([public/index.html](public/index.html), [public/pace.js](public/pace.js)):** Added all 7 actions to `applyControlAction`, included `autoOn`, `wpm`, `width` in `publish()` and `BroadcastChannel` sync, and added compact **Auto**, **WPM −/+**, **Read all**, and **Lens / Studio / Wide** controls to both `#remote` and `#lanRemote`.

---

## Issues Caught & Handled During Build / QA

1. **`websockets 17.4` premature EOF on early HTTP errors (`app/server.py`)**
   - Caught by `backend-dev` during live HTTP tests: returning `411`/`413`/`400` early on requests with body bytes closed before `handshake()` flushed JSON.
   - **Fix:** Held `while protocol.state is CONNECTING: yield` before `Protocol.parse(protocol)` inside `_BodyAwareServerConnection`.
2. **Test environment `%APPDATA%` isolation (`tests/reader.test.cjs`)**
   - Caught by `frontend-dev`: sandboxed writes to real `%APPDATA%\Pace\scripts` returned HTTP 500 during Playwright runs.
   - **Fix:** Isolated `APPDATA`/`XDG_DATA_HOME` per test run to a temporary directory cleaned up in `t.after`.
3. **Minor non-blocking notes logged for future/P3 polish:**
   - Single-word voice-edit removal inside a multi-word `**bold span**` can leave a trailing `**` marker (whole-phrase removal is clean).
   - Mobile `#lanRemote` preview currently renders raw markers (`[SMILE]`, `**...**`) safely via `textContent` rather than stripping/styling them.

---

## Files Changed

| File | Summary |
|---|---|
| `app/scripts_store.py` | New hardened atomic script store, spoken word counter, and `.txt`/`.md`/`.srt`/`.docx` parsers |
| `app/server.py` | `_BodyAwareServerConnection` and loopback-only `/api/scripts*` endpoints with full validation & CSP |
| `app/wireless.py` | Added 7 parity actions to `VALID_REMOTE_ACTIONS` (LAN routes & CSP kept strictly locked down) |
| `public/index.html` | Editor `Write`/`Library` tabs, cue/speaker/divider/emphasis CSS, `#takeClock`/`#paceBadge`, `#targetDuration`, remote parity UI |
| `public/pace.js` | Library client + drag-and-drop/paste/import/export, cue-aware `render()` + `nodeCharRange`, live timer & rolling WPM, remote parity |
| `tests/test_scripts_store.py` | 10 new unit & live HTTP tests (CRUD, traversal, caps, `PermissionError`, `.docx` XXE/zip-bomb, 403/415/400/405/413/411) |
| `tests/test_security_regressions.py` | Added LAN isolation checks for `/api/scripts*` and forwarding tests for 7 new remote actions |
| `tests/reader.test.cjs` | Isolated `APPDATA` + new tests for Library CRUD/import, cues/bold/timer/pacing, and remote parity |

---

## Verification Results

- **Python unit tests:** `.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"` → **50/50 PASS** (`8.740s`)
- **Playwright E2E tests:** `npm test` → **10/10 PASS** (`5.74s`, `0` console errors, `0` page errors)
- **Live QA probe:** `failed: []`, `consoleErrors: []`, `pageErrors: []`, `stderr: ""`
- **Security/CSP check:** Loopback `/api/scripts*` strictly isolated from LAN; zero `innerHTML`, `window.confirm`, inline `onclick`, external URLs, or mojibake.
- **Visual audit:** Verified screenshots in both **Warm Paper** and **Cobalt Slate** (Write tab, Library tab, stage cues & timer, mobile LAN remote at `412×840`, local PC remote).
