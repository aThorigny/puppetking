# Security Policy

## Transparency About Windows Hooks and Input Injection

Puppet King automates Crusader Kings III using standard Windows APIs that security software sometimes flags heuristically:

- **Posted window messages (`PostMessageW`)**: sent directly to the CK3 window handle (`hwnd`) to type console commands and trigger shortcuts.
- **Low-level input hooks (`WH_MOUSE_LL`, `WH_KEYBOARD_LL`)**: installed **only** when the experimental `Mouse.borrow()` API is used (never under `mouse_policy="keyboard_only"` and never when `Mouse.borrow()` is not called). During a loan:
  - physical mouse input is blocked for at most `max_duration` seconds (default `3.0` s) so cursor movements do not collide with the user;
  - pressing the **`Pause`** key aborts the loan immediately and releases the mouse;
  - the cursor is always restored to its original position in a `finally` block.
- **No pre-built executables**: Puppet King is distributed strictly as readable Python source code and never ships `.exe` binaries. You can inspect every Win32 call directly in `src/puppetking/keys.py` and `src/puppetking/mouse.py`.

## Scope and Intended Use

Puppet King is intended strictly for single-player testing, mechanics analysis, and mod development with `-debug_mode`. It refuses Ironman saves and is not meant for multiplayer.

## Reporting a Vulnerability

If you discover a security issue (for example, path traversal in backup/restore handling, unsafe subprocess execution, or hook cleanup bugs), please report it privately via **GitHub Security Advisories** ("Report a vulnerability" in the repository's Security tab) rather than opening a public issue.

Please include:

- a description of the issue and its impact,
- minimal steps to reproduce,
- your Python and Windows versions (`python -m puppetking doctor`).
