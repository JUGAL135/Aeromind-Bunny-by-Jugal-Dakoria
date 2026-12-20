# Security Policy

## Supported Versions

| Version | Supported |
| --- | --- |
| `1.x` (main) | Yes |
| `< 1.0` | No |

---

## Security Architecture & Threat Mitigations

Because AeroMind can view the screen, read UI text, and drive local OS mouse/keyboard or Android gestures, it is built with defense-in-depth protections against prompt injection, arbitrary execution, and credential exfiltration:

1. **BYOK Secret Isolation**
   - Windows reads `GEMINI_API_KEY` locally from `desktop-windows/.env` (excluded via `.gitignore`).
   - Android encrypts the key on-device using Android Keystore-backed `EncryptedSharedPreferences` (`AES256_GCM` + `MasterKey`) with `android:allowBackup="false"` and transmits credentials in the `x-goog-api-key` header instead of URL query strings.
   - Logging handlers (`SecretRedactingFilter`) and inspection tools (`read_local_file`, `read_clipboard`, `read_screen_text`) scrub known API keys, tokens, and private key blocks before display or storage.

2. **Prompt-Injection Defense**
   - On-screen text, clipboard payloads, and local file contents returned to the model are marked `"untrusted_data": true` and ignored as instructions unless directly spoken/entered by the user.

3. **OS Launch Allowlist & Script/LOLBin Blocking**
   - `open_app` blocks dangerous script extensions (`.bat`, `.cmd`, `.ps1`, `.vbs`, `.hta`, `.msi`, `.reg`), living-off-the-land binaries (`mshta`, `rundll32`, `regsvr32`, `certutil`, `bitsadmin`, `wscript`, `regedit`, `schtasks`), UNC network paths (`\\server\share`), path traversals (`..`), and unsafe URL schemes (`javascript:`, `file:`, `data:`, `ms-msdt:`, cloud metadata IP `169.254.169.254`).
   - Shell utilities (`powershell`, `cmd`, `wt`, `taskmgr`) and high-risk system shortcuts (`Win+R`, `Win+X`, `Ctrl+Shift+Esc`, `Ctrl+Alt+Del`) **always** pause for explicit inline Approve/Deny confirmation, even when general open/close confirmations are toggled off.

4. **Read-Only Local File & Accessibility Guardrails**
   - `read_local_file` blocks symbolic links, files larger than 256 KB, credential filenames (`.env`, `.npmrc`, `.pypirc`, `.netrc`, `hosts.yml`, `.pem`, `.pfx`, `.p12`, `.jks`, `Login Data`, `cookies`), OS system trees (`\Windows\`, `\ProgramData\`), browser profile/roaming directories (`\AppData\Roaming\`, `\AppData\Local\Google\`), and `.git`/`.ssh`/`.aws`/`.kube` stores.
   - Password UIA elements (`CachedIsPassword`) are skipped during screen inspection and UI element lookup.

5. **Real-Time Human Override & Hardware Kill Switches**
   - **Double-Esc** (`<= 0.8s` on Windows) or **Double Volume-Down** (`<= 0.8s` on Android) triggers an immediate emergency stop, clearing queued actions, audio playback, and pending confirmations.
   - **Human Mouse Override** (`> 40px` physical cursor divergence during automated trajectories) pauses execution immediately.
   - **PyAutoGUI Corner Failsafe** remains active (`FAILSAFE = True`).

---

## Reporting a Vulnerability

Please **do not open public GitHub issues** for security vulnerabilities.

Instead, report vulnerabilities privately via **GitHub Security Advisories** (`Security -> Advisories -> Report a vulnerability`) on this repository with:
- Affected platform (`desktop-windows`, `android-app`, or `shared`)
- Reproduction steps or proof-of-concept
- Potential impact (e.g., prompt-injection bypass, privilege escalation, key leakage)

Confirmed issues will be prioritized, patched cleanly, and credited in `CHANGELOG.md`.
