# Contributing to Puppet King

Thank you for your interest in contributing to Puppet King.

## Development Setup

Requires Windows and Python 3.11+.

Contributors work from a clone of the repository, installed in editable mode with the development tools:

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

Coverage is measured in CI and fails below the floor set in `pyproject.toml` (`fail_under`); raise the floor when coverage goes up, never lower it. Run it locally with `coverage run` rather than `pytest --cov`, so the Puppet King pytest plugin, which pytest loads early, is measured too:

```bash
python -m coverage run -m pytest -q
python -m coverage report
```

CI also sends the result to [Codecov](https://app.codecov.io/gh/aThorigny/puppetking), which feeds the README badge and may comment on a pull request when new lines are not covered. Codecov never blocks a pull request: only `fail_under` does. The figure counts unit tests only, not the [in-game tests](#in-game-tests), so an uncovered line may still be exercised in the real game.

CI runs on Python 3.11, 3.12, 3.13, and 3.14. On each version it also installs the `screen`, `pytest`, and `mcp` extras from wheels only and imports them, so a dependency that does not support a version yet is noticed.

All unit tests must run offline without launching Crusader Kings III (using temporary files and monkeypatched Win32 calls).

Puppet King only works on Windows, but its unit tests also run on Linux and macOS: `tests/windows_stubs.py` stands in for the Windows modules there, and the few tests that need the real ones are skipped. Only the CI, on Windows, decides.

### In-game tests

Tests that launch the real game are marked `game` and are skipped by default. CI never runs them. The maintainer runs them by hand before each release:

```bash
python -m pytest -m game --run-game --ck3-save MyThrowaway_1066_09_15
```

- `--ck3-save` is the name of a save inside `save games`, without `.ck3`. You can set `PUPPETKING_TEST_SAVE` instead.
- Use a throwaway, non-Ironman save made for testing, never one of your campaigns.
- Close Crusader Kings III first: Puppet King refuses to start a second instance.
- Player saves stay protected: the guardian backs up your files before the launch and restores them on close (see [docs/safety.md](docs/safety.md)). Test saves and guardian backups go to `puppetking-results/` at the repository root (change it with `--ck3-output`), never to `save games`. The folder is ignored by git.

Mark a new in-game test with `@pytest.mark.game` (or `pytestmark = pytest.mark.game` for a whole file), or use the shared `game` fixture. Keep each one short and independent. The marker, the options and the fixtures come from the package's pytest plugin (`src/puppetking/pytest_plugin.py`, see [docs/api.md](docs/api.md#pytest-plugin)), so install the package with `pip install -e .` before running the tests.

### Release build tools

The release workflow installs its build tools from `requirements/release.txt`, pinned with hashes for Linux and Python 3.12 (the platform of the release build job). Only wheels are accepted (`--only-binary :all:`), so installing them runs no setup script. The build backend (`hatchling`) is in this file too, and the build runs with `--no-isolation`, because `python -m build` would otherwise download its latest version. Dependabot updates this file monthly; after editing `requirements/release.in`, regenerate it with:

```shell
uv pip compile requirements/release.in --generate-hashes --python-platform linux --python-version 3.12 -o requirements/release.txt
```

## Workflow

Several contributions are often in progress at the same time. These rules keep them from colliding.

### 1. Start from an issue

- Every change starts from an issue. Small fixes can use a bug report; planned work uses the **Development task** form.
- Larger goals are written as an **Epic**: a user story ("As a mod author, I want ..., so that ...") with acceptance criteria. Each piece of work is a **Development task** attached to the epic as a GitHub sub-issue. Technical sub-steps stay as checkboxes inside a task, not as separate issues.
- Task titles follow Conventional Commits with the area as scope, for example `feat(screen): read the date from the top bar`.
- A task lists its acceptance criteria, its area and the files it is likely to touch. If you cannot fill those in, the task is not ready yet: discuss it first.
- Issues labelled `status: ready` can be picked up. Comment on the issue before starting so it can be marked `status: in progress`; this avoids two people working on the same thing.
- Two tasks in progress should not touch the same files. If they must, the second one waits (`status: blocked`, with "Depends on #N" in the issue).

#### UX/UI mockups first

Any feature with a graphical part (a report, a viewer, a chart, a window...) gets a UX/UI pass before development: mockups are added to the epic (or the task) in its **UX/UI mockups** field and approved by the maintainer. Development tasks with a graphical part are not marked `status: ready` before that. Mockups must not use generative AI or images from the game.

### 2. Branch

- Branch from an up-to-date `main`, one branch per issue.
- Name: `<type>/<issue-number>-<short-topic>`, for example `feat/14-markdown-report` or `fix/21-qwerty-console-key`.
- Never commit directly to `main`; it is protected.
- Fixes for a version already published, when `main` holds unfinished work, go to a branch named `release/<major>.<minor>` made from its tag, for example `release/0.3` from `v0.3.0`. The CI only runs by itself on `main`, on `release/**`, and on pull requests.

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
- Mark the PR ready for review only when `pytest` and `ruff` pass locally and in CI (Windows, Python 3.11 to 3.14), and add a short comment saying what was done, what was tested, and what is still open.
- All review conversations must be resolved before merging. The maintainer merges.

## Labels

| Label | Meaning |
|---|---|
| `bug`, `enhancement`, `documentation` | Kind of change |
| `epic` | User-facing goal split into tasks (sub-issues) |
| `task` | Scoped piece of work: one branch, one pull request |
| `priority: P1`, `priority: P2`, `priority: P3` | P1: needed for the next release; P2: planned; P3: nice to have |
| `needs: ux-ui` | Has a graphical part: mockups must be approved before development |
| `game-update` | Behavior changed after a Crusader Kings III patch |
| `area: core`, `area: guardian`, `area: screen`, `area: mouse`, `area: docs`, `area: ci` | Part of the code base touched; used to spot overlapping work |
| `status: needs triage` | New issue, not reviewed yet |
| `status: ready` | Scoped and ready to be picked up |
| `status: in progress` | Someone is working on it (see the linked branch or draft PR) |
| `status: blocked` | Waiting on another issue or on a measurement |
| `needs-game` | Needs a measurement in the real game; cannot be finished with unit tests alone |
| `good first issue`, `help wanted` | Good entry points for new contributors |

Milestones (`v0.4`, `v0.5`) follow [`ROADMAP.md`](ROADMAP.md): one milestone per version, set on epics and tasks.

## Game Facts Rule

Puppet King relies on exact CK3 behaviors (command-line flags, `debug.log` markers, window messages, file formats). Any claim or code change that depends on how CK3 behaves must cite its source:

- `[V]` **Verified in a game file** (include the relative file path, e.g. `game/gui/shortcuts.shortcuts`, and the game version).
- `[T]` **Measured in-game** (include the CK3 version, Windows version, and what was observed).
- `[?]` **Not yet measured** (state clearly what remains unverified).

Never copy copyrighted game files, player saves, or screenshots into the repository.
