# Pace

A free, offline voice-following teleprompter for Windows. It listens locally on your PC, waits when you pause, and never sends your audio or scripts to the cloud.

Offline speech recognition runs on your CPU with [Telegram TinyASR (INT4)](https://huggingface.co/TelegramMessenger/TinyASR) (English, Russian, and Ukrainian bundled; no account, API key, or internet connection required).

**[Website](https://ujjaval0.github.io/pace-windows/)** · **[Download `Pace-Setup.exe` (v1.0.0)](https://github.com/Ujjaval0/pace-windows/releases/latest/download/Pace-Setup.exe)**

---

## Install (Recommended)

1. Download **[Pace-Setup.exe](https://github.com/Ujjaval0/pace-windows/releases/latest/download/Pace-Setup.exe)** (~52 MB).
2. Run the installer. It installs per-user to `%LOCALAPPDATA%\Programs\Pace` (**no admin prompt required**).
   - *Note:* Because the installer is not yet code-signed, Windows SmartScreen may show an **Unknown publisher** warning — click **More info → Run anyway**.
3. Launch **Pace** from the Start Menu.

### Requirements
- Windows 10 or Windows 11 (x64)
- [Microsoft Edge WebView2 Runtime](https://developer.microsoft.com/en-us/microsoft-edge/webview2/) (preinstalled on Windows 11 and most Windows 10 PCs)

---

## Features

- **Offline voice tracking** — Follows your voice at your natural pace, waits during pauses, and widens its search automatically if you go off script. Click any word to jump immediately.
- **Script library & imports** — Save scripts permanently in folders on your PC. Import `.docx`, `.pdf`, `.md`, `.srt`, or `.txt` (or drag and drop onto the window), and export as Markdown (`.md`).
- **Camera preview & practice takes** — Three camera layouts (**Side**, **Top**, **PiP**) with selfie mirror. Record local `.webm` practice takes with optional countdown and instant WPM, pause, and filler stats.
- **Voice calibration** — A quick 6-line local calibration tunes recognition to your pronunciation.
- **Display customization** — **Warm Paper** and **Cobalt Slate** themes, **Lens** / **Studio** / **Wide** column widths, **Read all**, **Auto-scroll** (80–260 WPM), **Always on top**, **Mirror / Flip**, eyeline height, and **Focus** mode.
- **Local & wireless remotes** — Pop out a local **Remote** window on a second monitor, or share **Display** (read-only) and **Remote** (touch control) QR codes with phones and tablets on your trusted Wi-Fi.
- **Clickers & foot pedals** — Out-of-the-box `PageUp` / `PageDown` support plus 16 remappable hotkeys in **Settings → Keybinds & clickers**.

---

## Quick Start

1. Click **Script**, paste or import your script, and click **Use script** (`Ctrl+Enter`). Leave blank lines between paragraphs.
2. Click **Start mic**, allow microphone access, and read the highlighted line.
3. Click any word to reposition, or toggle **Auto** (`P`) to scroll without the mic.
4. Open **Settings** (gear icon) for theme, microphone, auto-scroll speed, target duration, voice calibration, and keybinds.

### Keyboard Shortcuts

| Key | Action |
|---|---|
| `Space` | Mic / Auto stop |
| `P` | Toggle Auto-scroll |
| `[` / `]` | Auto-scroll speed (−10 / +10 WPM) |
| `↑` / `↓` | Move one line |
| `R` | Toggle Read all |
| `C` | Toggle Camera preview |
| `H` / `V` | Mirror horizontally / Flip vertically |
| `T` | Toggle Always on top |
| `S` | Open Script editor (`Ctrl+Enter` to apply) |
| `Esc` | Close dialog or exit Focus mode |

---

## Wireless Sharing (Phone / Tablet)

Click **Wireless** to start LAN sharing on TCP port `8770` (falls back through `8779`). Pace keeps your PC awake while sharing is active.

- **Display QR** — Read-only viewer for one or more phones, tablets, or secondary laptops.
- **Remote QR** — Touch controller with live current-line preview, navigation, display toggles, auto-scroll controls, and a script editor.
- Use **Adapter** to pick the right Wi-Fi adapter, **Regenerate** to rotate tokens, or **Kick** to disconnect a device.

### Windows Firewall & Common Fixes
If your phone or tablet cannot reach the QR URL:
1. Set your PC’s Wi-Fi profile to **Private network** in Windows Settings.
2. Run this from an **Administrator** PowerShell (allows TCP `8770–8779` on Private/Domain profiles only):
   ```powershell
   .\scripts\add-firewall-rule.ps1
   ```
   Remove it anytime with `.\scripts\add-firewall-rule.ps1 -Remove`.
3. If hotel/office Wi-Fi blocks device-to-device traffic, turn on **Windows Mobile Hotspot** and select the hotspot adapter in the **Wireless** dialog.

---

## Run from Source & Build

Requires [uv](https://docs.astral.sh/uv/) (`winget install astral-sh.uv`). From PowerShell inside `Pace\`:

```powershell
.\scripts\setup.ps1    # Creates .venv, installs deps, downloads & verifies speech model, generates icon
.\scripts\run.ps1      # Launch desktop app (supports --browser, --headless, --port <num>)
```

Build the standalone app and Windows installer:

```powershell
.\scripts\build.ps1            # Outputs dist\Pace\Pace.exe
.\scripts\build-installer.ps1  # Outputs dist\installer\Pace-Setup.exe (requires Inno Setup 6)
```

> If PowerShell blocks scripts, run with `powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1`.

---

## Privacy & Security

- **Local audio & data** — Microphone audio streams only over loopback (`127.0.0.1`) to TinyASR and is never saved or uploaded. Scripts, WebView2 state, and voice aliases stay in `%APPDATA%\Pace` (preserved on uninstall).
- **Loopback isolation** — The main server validates `Host`/`Origin` headers and keeps `/voice`, `/cast`, and `/aliases` strictly off the LAN port.
- **Separate Display & Remote tokens** — Display clients are enforced read-only server-side. Wireless traffic uses **local HTTP/WebSocket**, so use it only on trusted private Wi-Fi networks and stop sharing when finished.

---

## Tests

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"
npm test
```
