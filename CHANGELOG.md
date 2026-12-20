# Changelog

## [1.0.0] - 2026-12-20

### Added
- Cross-platform BYOK **AeroMind ("Bunny")** voice-and-screen computer-use agent for **Windows 10/11** (`PyQt6` + `google-genai`) and **Android** (Kotlin + Jetpack Compose + AccessibilityService).
- Shared single-source-of-truth contract in `shared/` (`protocol.json`, `tone_palette.json`, `system_prompt.md`) supporting 12 canonical tools in `[0, 1000]` normalized screen coordinates.
- Smooth cubic Bezier cursor/touch physics (`slow`, `balanced`, `fast`) with ease-in-out timing and click/tap visual ripples.
- Multilingual natural voice & command support (English, Hindi/Hinglish, Gujarati/Gujlish) with tone-adaptive glass bar (`calm`, `excited`, `brainstorming`, `rushed`, `confused`, `guiding`).
- Windows UI Automation in-page locator & text reader (`core/ui_inspector.py`, `core/agent_tools.py`) and focus-safe floating bar (`core/window_focus.py`).

### Security
- Double-Esc kill switch (Windows), Volume-Down double-press emergency stop (Android), `>40px` human mouse override pause, and PyAutoGUI corner failsafe.
- URL scheme & metadata IP validation, script/LOLBin execution blocks in `open_app`, forced confirmation for shells (`PowerShell`/`cmd`) and high-risk hotkeys (`Win+R`), symlink/credential-store blocks in `read_local_file`, and `SecretRedactingFilter` log scrubbing.
- Added automated GitHub Actions CI, CodeQL static analysis, Dependabot updates, `SECURITY.md`, `CONTRIBUTING.md`, `LICENSE`, and issue/PR templates.
