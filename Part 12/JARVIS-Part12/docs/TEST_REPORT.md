# Test report - JARVIS Part 12.0.0

Environment: Linux sandbox, Python 3.12.3, Node.js 22.23.5, ffmpeg present, **no Tkinter, no display, no Gradle/Android SDK, no internet**.
Command: `python scripts/run_tests.py` (runs with `-W error::ResourceWarning`, so leaked files/sockets fail the run).

## Result: 265 tests, 264 passed, 1 skipped, 0 failed

| Suite / module | Tests | What it covers |
|---|---|---|
| `tests/test_jsr_validation` | 29 | manifest rules; hostile archives (path traversal, absolute/backslash/drive paths, symlinks, executables by name and by content, zip bomb, entry count, duplicates, corrupt/truncated/empty files, bad manifests); integrity, tampering, forged/invalid signatures. Defences were mutation-checked (disabling each one made its test fail) |
| `tests/test_jsr_runtime` | 65 | installer, update, rollback, interrupted install, hook failure rollback, dependencies, uninstall, export, integrity re-check, trust, permission review; host API permission enforcement and revocation, per-extension memory isolation, SSRF/redirect/https rules; **JS sandbox** (all escape attempts blocked, permission denial through the bridge, runaway loop interrupted at the limit, hung promise timeout, memory-bomb isolated to the child process, OS-level fs/exec/worker/network blocking verified under a Linux network namespace); HTML UI server (token, CSP, traversal, rebinding, CSRF/origin); declarative HTTP; Part 11 plugin migration (the 4 real example plugins); launcher (voice phrases, ambiguity, permissions, integrity, workflow, tool calls) |
| `tests/test_core_data` | 46 | personas (7 built-ins, create/edit/duplicate/delete, import/export incl. hostile files, safety footer cannot be removed, history unaffected by persona changes), conversations, memory (search incl. injection strings, sensitive refusal, private mode, backups encrypted/plain, export/import), workflows (validation, conditions without code execution, permission review, scheduling), notifications (quiet hours, DND, deep-link validation, rate limit), FCM (JWT signature verified, request shape, errors) |
| `tests/test_core_ai` | 27 | real adapters against local servers speaking the OpenAI/Anthropic/Gemini/Ollama wire formats (headers, bodies, streaming, usage, key never in URL), error classification, timeouts, dropped connections; router (ordering, capability, **private data never reaches a cloud provider**, local-only, offline, fallback, rejected-key handling, health cache, mid-stream failure not retried); key stores; local model assessment/discovery/import/resumable download |
| `tests/test_core_voice_devices` | 31 | Voice Lab on synthetic signals (pitch, pauses, rate, noise, clipping, formats, ffmpeg decoding, profiles, consent, secure delete); speech planning and session state machine; **device pairing** (code, approval, brute force, replay, tampering, skew, scopes, removal, lockout) including through the real HTTPS server |
| `tests/test_services` | 11 | chat with persona + memory + routing; cloud-safe memory rule; private conversations; extension/device flows through notifications |
| `tests/test_hub_smoke` | 12 | Hub code paths against the real services using a **stub toolkit** (see limits) |
| `desktop/tests/test_core` | 39 | desktop agent: Part 11 wire compatibility with a client mimicking `PhoneLink.kt`, TLS pinning, auth/lockout, path and symlink escape, command policy (20 hostile + 11 benign commands), approvals, timeout tree-kill, stalled-client regression, config upgrade, file modes |
| `desktop/tests/test_gui_smoke` | 5 (1 skipped) | classic window against a stub toolkit; the skipped test needs real Tkinter + display |

## Also run (not unit tests)
- Empirical probes of the Part 11 agent (blocklist bypasses, idle-client freeze) - `docs/audit/`.
- End-to-end headless run of `desktop/main.py` from a clean environment; `scripts/jsr_tool.py` validate/build/sign/migrate/install/list.
- The final ZIP was extracted to a fresh folder and the whole suite re-run from there.

## NOT run
Android compile and all Android tests; the Tk windows on a real display; Windows and macOS; `.exe`/APK builds; OS speech engines and OS toast notifications; Python 3.9-3.11; any real cloud AI/Firebase service; a real phone pairing; keyring backend.
## Limits of what the passing tests prove
Stub-toolkit tests prove the GUI's own Python logic, not layout or Tk API usage. Provider tests prove request/response handling against servers that mimic documented formats, not against the live services.
