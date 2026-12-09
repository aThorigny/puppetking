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

## Workflow

Several contributions are often in progress at the same time. These rules keep them from colliding.

### 1. Start from an issue

- Every change starts from an issue. Small fixes can use a bug report; planned work uses the **Development task** form.
- A task lists its acceptance criteria, its area and the files it is likely to touch. If you cannot fill those in, the task is not ready yet: discuss it first.
- Issues labelled `status: ready` can be picked up. Comment on the issue before starting so it can be marked `status: in progress`; this avoids two people working on the same thing.
- Two tasks in progress should not touch the same files. If they must, the second one waits (`status: blocked`, with "Depends on #N" in the issue).

### 2. Branch

- Branch from an up-to-date `main`, one branch per issue.
- Name: `<type>/<issue-number>-<short-topic>`, for example `feat/14-markdown-report` or `fix/21-qwerty-console-key`.
- Never commit directly to `main`; it is protected.

### 3. Commits

- **Conventional Commits**: write commit messages in English, in the imperative mood, without a trailing period:
  - `feat: add Steam library discovery`
  - `fix: restore dlc_load.json when launch fails`
  - `docs: document console scancode override`
  - `test: cover low disk space launch guard`
- Commits on branches must be **signed** (SSH or GPG); `main` rejects unsigned commits.
- Keep the branch up to date by rebasing on `main`, not by merging `main` into it.

### 4. Pull request

- **One pull request per issue**: keep changes focused and reviewable. Open it as a **draft** early, with `Closes #N` in the description.
- The PR title follows Conventional Commits: it becomes the commit message on `main`, because pull requests are **squash-merged**.
- Fill in the **Changelog entry** section of the template instead of editing `CHANGELOG.md`. Entries are gathered into `CHANGELOG.md` when a release is prepared, so parallel pull requests do not conflict on that file.
- Mark the PR ready for review only when `pytest` and `ruff` pass locally and in CI (Windows, Python 3.11 and 3.12), and add a short comment saying what was done, what was tested, and what is still open.
- All review conversations must be resolved before merging. The maintainer merges.

## Labels

| Label | Meaning |
|---|---|
| `bug`, `enhancement`, `documentation` | Kind of change |
| `game-update` | Behavior changed after a Crusader Kings III patch |
| `area: core`, `area: guardian`, `area: screen`, `area: mouse`, `area: docs`, `area: ci` | Part of the code base touched; used to spot overlapping work |
| `status: needs triage` | New issue, not reviewed yet |
| `status: ready` | Scoped and ready to be picked up |
| `status: in progress` | Someone is working on it (see the linked branch or draft PR) |
| `status: blocked` | Waiting on another issue or on a measurement |
| `needs-game` | Needs a measurement in the real game; cannot be finished with unit tests alone |
| `good first issue`, `help wanted` | Good entry points for new contributors |

Milestones (`v0.2`, `v0.3`) follow [`ROADMAP.md`](ROADMAP.md).

## Game Facts Rule

Puppet King relies on exact CK3 behaviors (command-line flags, `debug.log` markers, window messages, file formats). Any claim or code change that depends on how CK3 behaves must cite its source:

- `[V]` **Verified in a game file** (include the relative file path, e.g. `game/gui/shortcuts.shortcuts`, and the game version).
- `[T]` **Measured in-game** (include the CK3 version, Windows version, and what was observed).
- `[?]` **Not yet measured** (state clearly what remains unverified).

Never copy copyrighted game files, player saves, or screenshots into the repository.
