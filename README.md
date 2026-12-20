# Aeromind - Bunny by Jugal Dakoria

**AeroMind ("Bunny")** is an open-source, Bring-Your-Own-API-Key (BYOK) real-time voice-and-screen computer-use agent for **Windows 10/11** and **Android**, powered by the **Gemini Multimodal Live API** (`gemini-4-live` over `v1beta` WebSockets). Speak naturally in **English, Hindi/Hinglish, or Gujarati/Gujlish**, and AeroMind watches your screen, adapts to your vocal tone in real time, highlights UI targets with click-through annotations, and operates apps smoothly using human-like cubic Bezier cursor/touch physics.

---

## Highlights

- **100% BYOK & Local Control:** Uses your own `GEMINI_API_KEY` stored locally (`.env` on Windows, Keystore-backed `EncryptedSharedPreferences` on Android) — zero middleman servers or telemetry.
- **Single Source of Truth (`shared/`):** Both Windows and Android share the same 12 normalized `[0, 1000]` tools, tone palette, and system persona (`protocol.json`, `tone_palette.json`, `system_prompt.md`).
- **Precision UI Grounding:** Combines high-resolution live screen frames with native OS accessibility trees (`UIAutomation` COM `FindAllBuildCache` on Windows, `AccessibilityNodeInfo` on Android) to locate in-page search inputs, tabs, folders, and buttons cleanly.
- **Tone-Reactive Floating Glass Pill:** Adapts accent state, pulse speed, and cursor/typing speed (`slow`, `balanced`, `fast`) across `calm`, `excited`, `brainstorming`, `rushed`, `confused`, and `guiding`.
- **Hardened Against Abuse & Prompt Injection:** See [SECURITY.md](SECURITY.md) for the complete 7-layer defense model.

---

## Repository Structure

```text
aeromind/
├── .github/                  # GitHub Actions CI, CodeQL scanning, Dependabot, templates
├── shared/                   # Single source of truth consumed by Windows & Android
│   ├── protocol.json         # Gemini Live config + canonical 12 normalized tools
│   ├── system_prompt.md      # Multilingual (EN/HI/GU) persona + anti-injection rules
│   └── tone_palette.json     # Visual theme & cursor speed mappings per tone
├── desktop-windows/          # Python 3.11+ Windows 10/11 desktop app (PyQt6 + google-genai)
├── android-app/              # Native Kotlin + Jetpack Compose Android project (minSdk 26)
├── LICENSE                   # MIT License
├── SECURITY.md               # Security architecture, threat mitigations & disclosure policy
├── CONTRIBUTING.md
└── README.md
```

### Shared Tool Contract (`0–1000` Normalized Coordinates)

| Tool | Purpose |
| --- | --- |
| `open_app(app_name)` | Opens allowlisted apps or validated `http`/`https` URLs |
| `tap_or_click(x_norm, y_norm, action_type)` | Cubic Bezier cursor move & click (Windows) or Accessibility gesture tap (Android) |
| `swipe_or_scroll(start_x, start_y, end_x, end_y, duration_ms)` | Smooth scroll wheel or Bezier touchscreen swipe |
| `type_text(text, press_enter, clear_first, x_norm, y_norm)` | Focuses optional field, optionally clears existing text, and inserts Unicode text cleanly |
| `system_nav(action)` | Safe OS shortcuts (`ctrl+l`, `alt+left`, `ctrl+s`) or Android nav (`back`, `home`, `recents`) |
| `draw_annotation(shape, x_norm, y_norm, w_norm, h_norm, label, duration_sec)` | Click-through transparent callouts (`circle`, `box`, `arrow`, `label`) |
| `update_tone_state(tone, status_text)` | Updates pill accent state and cursor speed dynamically |
| `request_confirmation(action_summary)` | Pauses execution with inline **Approve / Deny** prompt before high-risk actions |
| `locate_ui_element(query)` | Resolves normalized `[0, 1000]` coordinates from the OS accessibility tree |
| `read_screen_text(max_items)` | Extracts non-password visible window text for accurate comparison |
| `read_clipboard(max_chars)` | Read-only clipboard inspection with automatic secret scrubbing |
| `read_local_file(file_path)` | Strictly read-only safe text/code inspection (blocks symlinks, credentials, secrets) |

---

## Security & Safety Controls

- **Kill Switches:** Double-press `Esc` within `0.8s` (Windows), double-press `Volume-Down` within `0.8s` (Android), or hit the **STOP** button on the floating bar to immediately halt execution, flush audio, and cancel pending tool calls.
- **Human Mouse Override:** Moving your physical mouse `> 40px` while AeroMind is moving immediately pauses automation until you press **Resume**.
- **Prompt-Injection & Binary Allowlist:** Webpage/file text is marked `"untrusted_data": true`; `open_app` blocks scripts (`.bat`, `.ps1`, `.vbs`, `.hta`), LOLBins (`mshta`, `rundll32`, `regsvr32`, `certutil`), unsafe URI schemes (`javascript:`, `file:`, `ms-msdt:`), UNC shares, and metadata IPs (`169.254.169.254`).
- **Mandatory Confirmation Gate:** Financial, irreversible, external-send, interactive shell (`powershell`/`cmd`/`wt`), and high-risk system shortcuts (`Win+R`, `Win+X`, `Ctrl+Shift+Esc`) always wait for explicit user approval.
- **Log & Secret Scrubbing:** API keys, bearer tokens, and private keys are masked automatically before logging or tool return.

Full details: [SECURITY.md](SECURITY.md)

---

## 1. Windows 10/11 Desktop Quickstart (`desktop-windows/`)

Uses prebuilt Python wheels (`google-genai`, `PyQt6`, `qasync`, `mss`, `Pillow`, `sounddevice`, `numpy`, `PyAutoGUI`, `pyperclip`, `pynput`, `uiautomation`) — **no C++ build tools required**.

```powershell
cd desktop-windows
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
```

Edit `desktop-windows/.env` with your own Gemini API key:

```env
GEMINI_API_KEY=your_actual_gemini_api_key
```

### Run & Verify

```powershell
# Safe simulation (UI + overlay + Gemini Live audio/screen without moving OS mouse or typing)
python main.py --dry-run --demo-overlay

# Text-only simulation (no microphone required)
python main.py --dry-run --no-audio

# Full live desktop agent
python main.py --auto-start

# Run unit & security tests
.\.venv\Scripts\pytest.exe tests -v
```

---

## 2. Android Quickstart (`android-app/`)

Native Kotlin + Jetpack Compose project (`minSdk 26`, `targetSdk 35`) bundling `shared/` directly into APK assets.

1. Open `android-app/` in **Android Studio** (JDK 17+ / AGP 9.5.2) or run `gradle assembleDebug`.
2. Paste your `GEMINI_API_KEY` into the **Gemini API Key (BYOK)** card (stored encrypted via `EncryptedSharedPreferences`).
3. Grant **Microphone**, **Notifications**, **Display over other apps**, and enable **AeroMind UI Automation** in Accessibility settings.
4. Tap **Start Live Screen & Voice Agent** and accept screen sharing (`MediaProjection`).

---

## Contributing & License

Contributions are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md) and [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).
Released under the [MIT License](LICENSE).
