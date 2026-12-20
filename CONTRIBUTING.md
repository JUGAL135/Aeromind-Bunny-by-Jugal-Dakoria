# Contributing to AeroMind

Thanks for helping make **AeroMind** faster, safer, and more capable across Windows and Android!

## Ground Rules
1. **BYOK & Zero Secrets:** Never commit API keys, `.env` files, personal logs (`*.log`), or keystores (`.jks`, `.keystore`).
2. **Security-First Changes:** Any PR touching OS automation (`core/os_actions.py`, `core/agent_tools.py`, `AeroAccessibilityService.kt`) must preserve allowlists, confirmation gates, and secret redaction.
3. **Single Source of Truth:** Cross-platform tool definitions, tone colors, and system instructions belong in `shared/` first.

## Local Development Setup (Windows)

```powershell
cd desktop-windows
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
```

Run the test suite before submitting a PR:

```powershell
cd desktop-windows
.\.venv\Scripts\pytest.exe tests -v
```

Test UI and voice safely without moving your OS cursor:

```powershell
python main.py --dry-run --demo-overlay
```

## Pull Request Checklist
- All existing and new unit tests pass (`pytest tests -v`).
- Security boundaries and safety tests are updated if new tools or actions are added.
- Documentation (`README.md`, `SECURITY.md`) reflects user-facing changes.
