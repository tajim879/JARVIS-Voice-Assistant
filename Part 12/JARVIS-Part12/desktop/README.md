# JARVIS PC Agent — Part 12 desktop application

A windowed replacement for the Part 11 console agent. **A phone paired with Part 11 keeps working**: same
HTTPS routes, same `X-Jarvis-Token` header, same pairing-code format, and it reuses `~/.jarvis_pc_agent`
(token + certificate), so you do not have to pair again.

## Run
    pip install cryptography          # once (OpenSSL CLI is the fallback)
    python main.py                    # opens the window and starts the agent
    python main.py --headless         # console mode; add --confirm-mode allow to trust the phone's own prompt
Windows .exe: `build_exe.bat` (PyInstaller, windowed). Linux/macOS: `./run_desktop.sh`.

## The window
Status + URL · pairing code (hidden until you click *Show code*, one-click copy) · Start/Stop · workspace
picker · safety settings · new token / reset certificate · live activity log · **Allow / Deny dialog** for
risky commands (auto-denies after 30 s) · open audit log.

## What changed vs Part 11 (from the audit)
| Audit | Fix |
|---|---|
| A-21 one idle client froze the agent | TLS handshake moved into the worker thread + 15 s socket timeout (regression test included) |
| A-01 regex blocklist bypassed by 12 variants | Token-based policy: **deny / confirm / allow**; obfuscated or encoded commands always need approval; approvals happen on this PC |
| A-07 listened on all interfaces | Binds the LAN address by default; drops clients that are not on a private network (both configurable) |
| A-08 secrets world-readable | `config.json`, `key.pem`, `pairing.txt`, `audit.log` are owner-only (POSIX; Windows ACLs not changed) |
| A-19 timeout left child processes | Whole process tree is killed (process group / `taskkill /T`) |
| — | Per-IP lockout after 10 wrong tokens in a minute; persistent JSONL audit log with rotation |

Risky = deletes, kills, moves/renames, sudo, registry/service/network tools, download-and-run, encoded commands.
Denied = recursive delete of roots, format, shutdown/reboot, disk tools, `reg delete`, fork bombs (unless *Unsafe mode*).
This is defence in depth, **not a sandbox**: anyone holding the token and passing your approval can run commands as you.

## Verified vs not verified
| Item | Status |
|---|---|
| Core server, policy, config, audit, approvals | **Tested** — 43 automated tests pass (`python -m unittest discover -s tests`) including TLS pinning, auth/lockout, path & symlink escape, timeout tree-kill, stalled-client regression, Part 11 config upgrade, file modes |
| Headless entry point | **Run end to end** (pair → info → run → risky refused → dangerous blocked → audit written) |
| Tkinter window | **NOT launched.** Sandbox has no Tkinter/display. Compile-checked and smoke-tested against a stub toolkit only (catches code slips, not layout or Tk-API misuse). A real-display test (`RealTkTests`) is included and runs automatically where Tkinter exists |
| Windows .exe | **NOT built** (no PyInstaller/network in sandbox). Spec and `build_exe.bat` are provided but untried |
| Real Android phone pairing | **NOT tested.** Compatibility is proven against a Python client that mimics `PhoneLink.kt`, not the app itself |
| Windows-specific paths (`taskkill`, `os.startfile`, ACLs) | Written, **not run** |
| System-tray icon / auto-start with Windows | Not implemented |
