# Security Policy

## Supported Versions

Puppet King is pre-1.0 (`0.x`). Only the latest minor release receives security fixes; older releases are not patched. Fixes are made on `main` and shipped in a new release.

| Version | Supported |
| ------- | --------- |
| 0.3.x   | ✅ Yes    |
| < 0.3   | ❌ No     |

When a new minor version is released (for example `0.4.0`), it replaces `0.3.x` in this table.

## Transparency About Windows Hooks and Input Injection

Puppet King automates Crusader Kings III using standard Windows APIs that security software sometimes flags heuristically:

- **Posted window messages (`PostMessageW`)**: sent directly to the CK3 window handle (`hwnd`) to type console commands and trigger shortcuts.
- **Low-level input hooks (`WH_MOUSE_LL`, `WH_KEYBOARD_LL`)**: installed lazily on the **first** call to the experimental `Mouse.borrow()` API (never under `mouse_policy="keyboard_only"` and never if `Mouse.borrow()` is not called), and kept installed until `Game.close()` or `Mouse.close()` removes them:
  - **Outside a loan**, neither hook blocks or modifies any input: `WH_MOUSE_LL` only records the timestamp of the last physical mouse event (used by `mouse_policy="shared"` to wait for user inactivity), and `WH_KEYBOARD_LL` reads the key code of each keystroke only to compare it with the **`Pause`** key; it never records, modifies or blocks any keystroke and passes every one on unchanged.
  - **During a loan**, physical mouse input is blocked for at most `max_duration` seconds (default `3.0` s) so cursor movements do not collide with the user, pressing the **`Pause`** key aborts the loan immediately and releases the mouse, and the cursor is always restored to its original position in a `finally` block.
- **No pre-built executables**: Puppet King is distributed strictly as readable Python source code and never ships `.exe` binaries. You can inspect every Win32 call directly in `src/puppetking/keys.py` and `src/puppetking/mouse.py`.

## Scope and Intended Use

Puppet King is intended strictly for single-player testing, mechanics analysis, and mod development with `-debug_mode`. It refuses Ironman saves and is not meant for multiplayer.

## Reporting a Vulnerability

If you discover a security issue (for example, path traversal in backup/restore handling, unsafe subprocess execution, or hook cleanup bugs), please report it privately via **GitHub Security Advisories** ("[Report a vulnerability](https://github.com/aThorigny/puppetking/security/advisories/new)" in the repository's Security tab) rather than opening a public issue.

Please include:

- a description of the issue and its impact,
- minimal steps to reproduce,
- your Python and Windows versions (`python -m puppetking doctor`).

Please do not include saves, game files, or screenshots of the game in your report.

### What to expect

Puppet King is maintained by one person in their spare time. These are targets, not guarantees:

- **Acknowledgement** within 7 days of your report.
- **Status update** (confirmed, needs more information, or declined, with the reason) within 30 days.
- **Fix**: for a confirmed issue, a fix is prepared in the advisory's temporary private fork, released in a new version, and the advisory is then published with a CVE when it applies.
- **Credit**: you are credited in the advisory and in `CHANGELOG.md`, unless you prefer to stay anonymous.

Please keep the issue private until the advisory is published. If you get no answer within 7 days, you may open a public issue that only asks for contact, **without any vulnerability details**.

## Verifying a release

From `v0.2.0` on, each GitHub release carries the wheel, the sdist and GitHub's source archives (`vX.Y.Z.tar.gz`, `vX.Y.Z.zip`), with a Sigstore bundle (`<file>.sigstore.json`) for each, signed in CI by the release workflow (no long-lived key).

To verify a downloaded file, put its `.sigstore.json` bundle next to it and run (example for the wheel of version `X.Y.Z`):

```shell
python -m pip install sigstore
python -m sigstore verify github --repository aThorigny/puppetking --cert-identity "https://github.com/aThorigny/puppetking/.github/workflows/release.yml@refs/tags/vX.Y.Z" puppetking-X.Y.Z-py3-none-any.whl
```

Files on PyPI also carry attestations, visible on the PyPI project page.
