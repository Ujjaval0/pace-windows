# Pace for Windows

A local, voice-following teleprompter for Windows. Read at your own pace, pause between takes, or say **“Prompter, top”** to start over. Use the Windows app window, pop out a local Remote window, or pair phones and tablets over your trusted Wi-Fi network as wireless displays or remotes.

English speech recognition runs offline using [sherpa-onnx Streaming Zipformer (int8)](https://github.com/k2-fsa/sherpa-onnx). No account, API key, or cloud transcription is required.

## Requirements

- Windows 10 or Windows 11 (x64)
- [Microsoft Edge WebView2 Runtime](https://developer.microsoft.com/en-us/microsoft-edge/webview2/) (preinstalled on Windows 11 and most Windows 10 systems)
- [uv](https://docs.astral.sh/uv/) for Python environment setup:

  ```powershell
  powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
  ```

  or with WinGet:

  ```powershell
  winget install astral-sh.uv
  ```

## Quick Start (Setup & Run)

From PowerShell inside `cue-windows\`:

```powershell
.\scripts\setup.ps1
.\scripts\run.ps1
```

`setup.ps1` will:
1. Create a Python 3.12 virtual environment in `.venv\`.
2. Install dependencies from `requirements.txt`.
3. Download `sherpa-onnx-streaming-zipformer-en-2023-06-26` (int8) and verify SHA-256 checksums for all 4 model files (`tokens.txt`, encoder, decoder, joiner).
4. Generate the multi-size app icon at `assets\pace.ico`.

> If PowerShell blocks local scripts, run with:
> `powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1`

### Run Flags

`scripts\run.ps1` forwards all arguments to `python -m app.main`:

```powershell
.\scripts\run.ps1                    # Native WebView2 window (default port 18769)
.\scripts\run.ps1 --browser          # Open in Edge/Chrome --app mode (default port 8769)
.\scripts\run.ps1 --headless         # Run local server only (default port 8769)
.\scripts\run.ps1 --port 19000       # Override the loopback port
```

## Build the Standalone Windows App

To package Pace into a standalone folder under `dist\Pace\`:

```powershell
.\scripts\build.ps1
```

Launch `dist\Pace\Pace.exe`. Distribute the entire `dist\Pace\` folder (it includes `_internal\`, the sherpa-onnx/ONNX runtime libraries, frontend assets, and the bundled English speech model).

## Using Pace

1. Click **Script**, paste your script, and select **Use script** (or press `Ctrl+Enter`). Leave blank lines between paragraphs.
2. Click **Start listening**, allow microphone access, and read the highlighted line. The mint highlight tracks your voice (numbers, currencies, percents, hyphenated words, and common homophones are normalized automatically).
3. Click any word to reposition immediately.
4. Use **Read all**, column width (**Lens** / **Studio** / **Wide**), **Auto** scroll, **Camera** preview (`C`), **Flip vertical** (`V`), or **Focus** mode to match your setup. Press `Escape` to restore hidden controls.
5. Open **Settings** (the gear icon) to choose your theme (**Warm Paper** / **Cobalt Slate**), input microphone, auto-scroll speed (WPM), voice calibration, and optional browser audio processing (echo cancellation, noise suppression, and auto-gain control are off by default for cleaner speech tracking).

### Keyboard Shortcuts

- `Space` — Toggle mic listening / stop auto-scroll
- `P` — Toggle auto-scroll
- `[` / `]` — Adjust auto-scroll speed (±10 WPM)
- `R` — Toggle Read all mode
- `C` — Toggle camera preview
- `Up` / `Down` — Move one line
- `V` — Toggle vertical flip (Mirror/Flip are also available from local & wireless Remotes)
- `S` — Open Script editor (`Ctrl+Enter` to apply)
- `Escape` — Close open dialog or exit focus mode

## Voice Commands

Start each command with **“Prompter”** and pause briefly afterward:

- “Prompter, scroll to the top.”
- “Prompter, back one paragraph.”
- “Prompter, go down three lines.”
- “Prompter, pause.” (The mic stays on for “Prompter, resume.”)
- “Prompter, let’s remove this part.” (Previews removing the current sentence.)
- “Prompter, replace this sentence with today we’re trying something new.”

Review the preview banner, then say **“Prompter, confirm”** or **“Prompter, cancel”**. Say **“Prompter, undo”** to restore up to 20 voice edits one at a time. Saving a new script or reloading clears undo history.

## Local Remote Window

Open **Script** and click the pop-out **Remote** icon to open a second `Pace Remote` window (`http://127.0.0.1:<port>/#remote`). It communicates with the reader in the same profile via `BroadcastChannel`, letting you paste and send a new script with `Ctrl+Enter` or pull the current text back with **Load current** while keeping the reader focused on your prompter monitor.

## Multi-Device Wireless Sharing (QR Display vs. Remote)

Click **Wireless** in Pace to start LAN sharing on TCP port `8770` (automatically falling back through `8779` if busy). Pace keeps your Windows display and system awake while sharing is active.

The pairing dialog has two tabs with separate capability links and QR codes:

- **Display QR** (`#display:<token>`) — Read-only viewer for phones, tablets, or secondary laptops. Multiple viewers can stay connected at once without kicking each other, and each gets the full current script immediately upon joining. A slow device will not stall faster viewers.
- **Remote QR** (`#remote:<token>`) — Touch-friendly controller for phones/tablets with live current-line preview, status badge, navigation/display controls (`↑ Line`, `↓ Line`, `↑ Para`, `↓ Para`, `Top`, `Pause/Resume`, `Focus`, `Mirror`, `Flip`, `A−`, `A+`, `Stop Mic`), voice-edit confirm/cancel banner, and a collapsible script editor (`Load current` / `Send to prompter`).

Additional pairing controls:
- **Network adapter dropdown** — Switch between detected private IPv4 adapters if you have multiple networks (virtual WSL/Hyper-V/Docker/VMware/VPN adapters are deprioritized or filtered out).
- **Connected Devices list** — Shows each connected device's role badge, IP, browser summary, and a **Kick** button.
- **Regenerate** — Rotates the Display or Remote token independently and disconnects existing devices of that role.
- On plain HTTP LAN devices, use the **Keep Awake** pill button to prevent the mobile screen from dimming.

## Windows Firewall & Network Troubleshooting

### Allow inbound wireless connections

Run this script from an **Administrator** PowerShell (accept the UAC prompt):

```powershell
.\scripts\add-firewall-rule.ps1
```

This adds an inbound Windows Defender Firewall rule named `Pace Wireless Display` for TCP ports `8770–8779` restricted to **Private** and **Domain** network profiles (Public networks stay blocked).

To remove the rule later:

```powershell
.\scripts\add-firewall-rule.ps1 -Remove
```

### Common issues

- **Phone/tablet cannot reach the QR URL**
  1. Ensure the PC’s Wi-Fi profile is set to **Private network** (*Settings → Network & internet → Wi-Fi → Properties*).
  2. Run `.\scripts\add-firewall-rule.ps1` as Administrator.
  3. Confirm both devices are on the same network and that the router does not enable client/AP isolation.
  4. Check the **Network adapter dropdown** in the Wireless dialog to make sure Pace isn’t bound to a VPN, Docker, Hyper-V, or WSL adapter.
- **Hotel/office Wi-Fi blocks device-to-device traffic**
  - Turn on **Windows Mobile Hotspot** (*Settings → Network & internet → Mobile hotspot*), connect the phone/tablet directly to the PC’s hotspot, and select the hotspot adapter in the Wireless dialog.
- **Microphone not detected or no signal**
  - Check *Settings → Privacy & security → Microphone* and verify the correct input device is selected in Pace’s audio settings.
- **Port already in use**
  - Close any other running instance of Pace, or pass `--port <num>` when running via `scripts\run.ps1`.
- **Setup interrupted or corrupt model**
  - Delete the incomplete `sherpa-onnx-streaming-zipformer-en-2023-06-26\` folder and rerun `.\scripts\setup.ps1` (which verifies SHA-256 checksums automatically).

## Security & Privacy

- **Audio stays local** — Microphone audio is streamed only over loopback (`127.0.0.1`) to the embedded sherpa-onnx engine and is never written to disk or sent to any external server.
- **Strict loopback isolation** — The main server validates `Host` and `Origin` headers, restricts HTTP routes to `GET`/`HEAD`, applies `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `X-Frame-Options: DENY`, `Permissions-Policy`, and a strict CSP, suppresses the `Server` header, caps concurrent `/voice` sessions and audio frame size, and never exposes `/voice`, `/cast`, or `/aliases` on the LAN port.
- **Trusted Wi-Fi warning** — Wireless display and remote traffic travels in **cleartext HTTP/WebSocket** on your local network. Use wireless sharing only on trusted private networks, and stop sharing when finished.
- **Separate Display & Remote tokens** — Display clients are enforced read-only server-side (any post-auth command frame closes the connection with code `1008`). Remote clients have strict auth timeouts, payload limits, server-side action allowlisting, separated pre-auth connection pools, adapter allowlist enforcement, and bounded per-IP failed-auth cooldowns.
- **Local app data** — WebView2 profile state (saved script, display settings) and personal voice aliases (`aliases.json`, atomically written and capped) are stored under `%APPDATA%\Pace`.

## Development & Tests

Python unit tests:

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"
```

End-to-end Playwright test (`PACE_NO_MODEL=1` is used automatically so it runs even without downloading the speech model):

```powershell
npm test
```
