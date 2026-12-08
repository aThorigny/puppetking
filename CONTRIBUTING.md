# Contributing to Puppet King

Thank you for your interest in contributing to Puppet King.

## Development Setup

Requires Windows and Python 3.11+.

Puppet King is not yet published on PyPI (planned for v0.2). Clone the repository first:

```bash
git clone https://github.com/aThorigny/puppetking.git
cd puppetking
pip install -e ".[screen,dev]"
```

Run the offline test suite and linter before opening a pull request:

```bash
python -m pytest -q
ruff check
```

All unit tests must run offline without launching Crusader Kings III (using temporary files and monkeypatched Win32 calls).

## Pull Requests and Commits

- **One pull request per topic**: keep changes focused and reviewable.
- **Conventional Commits**: write commit messages and PR titles in English, in the imperative mood, without a trailing period:
  - `feat: add Steam library discovery`
  - `fix: restore dlc_load.json when launch fails`
  - `docs: document console scancode override`
  - `test: cover low disk space launch guard`
- **Update `CHANGELOG.md`** under the relevant section for user-visible changes.

## Game Facts Rule

Puppet King relies on exact CK3 behaviors (command-line flags, `debug.log` markers, window messages, file formats). Any claim or code change that depends on how CK3 behaves must cite its source:

- `[V]` **Verified in a game file** (include the relative file path, e.g. `game/gui/shortcuts.shortcuts`, and the game version).
- `[T]` **Measured in-game** (include the CK3 version, Windows version, and what was observed).
- `[?]` **Not yet measured** (state clearly what remains unverified).

Never copy copyrighted game files, player saves, or screenshots into the repository.
