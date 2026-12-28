# API Reference

Public API exported by `puppetking` (`__all__` in `src/puppetking/__init__.py`) and the `python -m puppetking` CLI. All signatures and docstrings below match the source code directly.

See also the [Documentation Index](README.md).

## `Game`

```python
from puppetking import Game, HistoryEntry
```

Running Crusader Kings III session controlled through the debug console. Use `Game.launch(...)` as a context manager (`with Game.launch(...) as game:`) so `game.close()` always runs on exit.

### `Game.launch`

```python
@classmethod
def launch(
    cls,
    save: str,
    *,
    output: str | Path,
    ai: bool = False,
    mods: tuple[str, ...] = (),
    options: tuple[str, ...] = (),
    load_timeout: float = 600,
    mouse_policy: str = "shared",
    background: bool = True,
    console_scancode: int = 0x29,
    ocr_language: str = "auto",
    series: Series | None = None,
    cleanup: CleanupPolicy | None = None,
    user_dir: str | Path | None = None,
    wait: float = 3600,
) -> Game
```

Launch CK3, load `save` (name inside `save games` without `.ck3`), and wait.

| Parameter | Default | Description |
|---|---|---|
| `save` | *(required)* | Save filename inside `save games`, without `.ck3`; it can be in a subfolder, or be a full path inside `save games`. A save elsewhere is refused with `PilotError`. Kinds `00` (text) and `02` (zipped text, pause-menu saves) are read directly; kind `01` (binary autosave of a game run without `-debug_mode`) is accepted and its starting date is read with a date probe after loading; kind `03` (Ironman) and unmeasured kinds are refused (`[T]` CK3 1.21.1.1, 20 December 2026). See [docs/measured-facts.md](measured-facts.md#save-files-t) (Save Files). |
| `output` | *(required)* | Output directory for produced saves, `pilot_log.txt`, and `captures/`. Must not be inside `save games`. |
| `ai` | `False` | When `False`, passes `-disable_ai` to `ck3.exe`. |
| `mods` | `()` | Mod descriptors in `mod/<name>.mod` format (as in `dlc_load.json`, `[T]` CK3 1.21.1.1), written to `enabled_mods` before launch (preserving existing `disabled_dlcs`). After loading, each mod is confirmed by a `<name>|<mod>|Enabled` line in `debug.log`; otherwise `PilotError` is raised naming the missing mod(s), the game is closed, and player files are restored. On exit, an existing `dlc_load.json` is restored, and one created by Puppet King (when the player had none) is moved to `<output>/dlc_load.created.json` (listed under `Removed` in the report). |
| `options` | `()` | Extra command-line arguments appended to the `ck3.exe` launch command. |
| `load_timeout` | `600` | Maximum seconds to wait for `Setting idler 'In Game'` in `logs/debug.log`. The launch fails sooner if the game [stays on its main menu](faq.md#why-does-the-game-stay-on-its-main-menu). |
| `mouse_policy` | `"shared"` | Mouse loan policy: `"shared"`, `"autonomous"`, or `"keyboard_only"`. |
| `background` | `True` | Captures the current foreground window before launch and attempts to restore it once CK3 takes focus. |
| `console_scancode` | `0x29` | Hardware scancode (`0x01`..`0x7F`, `keys.SC_CONSOLE`) used to toggle the debug console. |
| `ocr_language` | `"auto"` | `"auto"` reads the game language from `pdx_settings.txt` (falling back to `"en"`), or pass a Windows OCR language tag (e.g. `"en"`, `"fr"`, `"de"`). See [Game languages](#game-languages). |
| `series` | `None` | A running [`Series`](#series): every completed step is written to its timing journal, tagged with the series, run and current scenario, and the series follows the steps for its progress line, `status.json` and stall warning. See [Timing a Series](timing.md). |
| `cleanup` | `None` | A [`CleanupPolicy`](#cleanup): delete or compress files of old runs in `output` before the launch. A cleanup that fails is written to `pilot_log.txt` and never stops the run. |
| `user_dir` | `None` | Existing CK3 user folder to use instead of the one in Documents. The game is launched with `-userdir=<user_dir>/` (`[T]` CK3 1.21.1.1), and the starting save, logs, mods, and guardian backups come from that folder. Cannot be combined with a `-userdir=` option. |
| `wait` | `3600` | Seconds to wait for the game when another program or you are using it, then [`GameBusy`](#gamebusy) is raised: at once with `0`. See [Sharing the Game Between Programs](queue.md). |

The launch is refused when the game and Puppet King would not use the same user folder: a `-userdir=` option that names another folder than the one in use, or `CK3_USER_DIR` set to another folder than the default one without `user_dir` or `-userdir=`. Links are followed and case is ignored.

Raises `ValueError` for an unknown `mouse_policy`, an invalid `console_scancode`, `user_dir` together with `-userdir=`, or a `-userdir=` that is not a full path, `FileExistsError` if `<output>/_guardian_backup/snapshot.json` already exists although the files of that run were put back, or was made by an earlier version, or `PilotError` if a pre-launch safety check fails (including [files left by an earlier run](safety.md#files-left-by-an-earlier-run), and kind `03` Ironman or unsupported save kinds), a requested mod is not loaded, the game stays on its main menu, CK3 fails to load, or the post-load date probe fails for a kind `01` binary save.

### `Game` Attributes

| Attribute | Type | Description |
|---|---|---|
| `process` | `subprocess.Popen` | Running `ck3.exe` subprocess. |
| `debug_log` | `DebugLog` | Incremental reader for `logs/debug.log`. |
| `error_log` | `DebugLog \| None` | Incremental reader for `logs/error.log`, positioned at the end of the file on launch. It leaves out the lines that Puppet King's own date probes write there. |
| `guardian` | `Guardian` | Backup and restoration guard for this session. |
| `output` | `Path` | Resolved output directory. |
| `date` | `str \| None` | In-game date (`YYYY.M.D`) tracked by the pilot. |
| `save_name` | `str \| None` | Name of the starting save passed to `Game.launch()` (without `.ck3`), or `None` if not launched via `Game.launch()`. |
| `save_date` | `str \| None` | Initial in-game date (`YYYY.M.D`) read from the starting save header on `Game.launch()`, or `None`. |
| `game_version` | `str \| None` | Version of the installed game read on `Game.launch()` (see [measured facts](measured-facts.md#not-yet-measured-)), or `None` when it cannot be read. Also written in the `game` field of the timing journal. |
| `hwnd` | `int \| None` | Win32 handle of the CK3 window. |
| `screen` | `Screen \| None` | Screen capture and OCR helper (`output_dir` set to `output / "captures"`). |
| `mouse` | `Mouse \| None` | Mouse loan coordinator initialized with `mouse_policy`. |
| `report` | `Report \| None` | Restoration summary populated by `close()`. |
| `history` | `list[HistoryEntry]` | Commands confirmed by `run()`, including automatic probes and separators sent by `run()` (repeated-command separator), `advance()`, and `response()`. Each `HistoryEntry` unpacks as `(timestamp, command)` and also exposes `.time`, `.command`, `.step`, `.step_path` (full active step path, outermost first), and `.probe` (`True` for automatic probes and separators, `False` for commands sent through `run()`). The step and probe attributes are not part of the tuple: comparing, slicing or serialising an entry as a tuple drops them, so read `.step`, `.step_path`, or `.probe` explicitly. |
| `current_step` | `str \| None` | Name of the active `step(...)` block, or `None` outside any step. |
| `current_step_path` | `tuple[str, ...]` | Path of active `step(...)` blocks, outermost first, or `()` outside any step. |
| `timings` | `tuple[StepRecord, ...]` | Timing records of this session, in completion order (`id` follows start order, so a `step` record appears after the actions inside it). Fields are described in [Timing a Series](timing.md#the-timing-journal). |

### `Game` Methods

#### `Game.step`

```python
@contextmanager
def step(self, name: str) -> Iterator[None]
```

Label commands recorded in `history` and failure captures recorded in `screen.captures` inside the `with` block. Steps can be nested: the inner step takes precedence in `current_step` and `.step`, while the full path of active steps (outermost first) is kept in `current_step_path` and each entry's `.step_path`, and the previous step state is restored on exit (even if an exception is raised). Logs `step start: <name>` and `step end: <name>` to `pilot_log.txt`. Raises `ValueError` if `name` is empty or whitespace-only.

```python
with game.step("open the console"):
    game.run("observe")
```

#### `Game.run`

```python
def run(self, command: str, timeout: float = 15) -> None
```

Type a command into the console and wait for confirmation.

Confirmation always comes from `console_history.txt` (flushed immediately). If `command` matches the last non-empty line already in the history, CK3 does not rewrite `console_history.txt`: Puppet King first sends a neutral separator (`effect debug_log_date = yes`, or `effect debug_log_date=yes` when repeating that probe) so the command is confirmed through `console_history.txt` like any other. The separator is also recorded in `history` with `probe=True` (and therefore appears in `report.md` marked `(probe)`). A repeated command therefore waits up to twice `timeout` and costs two console commands (about 3 s each for 70 characters `[T]`, less for a shorter one). The separator has only been measured in a loaded game (`[?]` outside a loaded game, to be verified, issue #97).

Raises `ValueError` if `command` is empty or contains a character that the console cannot take (line break, tab, other control or invisible character, emoji), or `PilotError` on timeout or process exit.

When a command does not arrive exactly as written, `PilotError` says what the game received, and the command is not sent a second time. Before the next command, Puppet King clears everything that may be left on the console line. `run("save ...")` is refused until another command is confirmed, because what is left could change the name of the save; [`Game.save`](#gamesave) first sends a harmless command by itself. Before `save`, the line is always cleared in full, in case somebody typed in the console.

A command that could overwrite one of your own saves raises `PilotError` and is not sent: `save` without a name (the game would choose the file), with a path, or with the name of a save that already exists in `save games` without a backup, or written in another way than `save <name>`; `autosave` and `pause_and_save_on` (the game would choose the file). Whether the console takes `;` as a separator is not measured `[?]`, so each part around a `;` is checked as a command, and a `save` must be alone on its line; a `;` in the text of an effect stays allowed. To save on a given date, use [`Game.advance_to`](#gameadvance_to) then `Game.save`. The loaded save and the autosaves have a backup, and a run may write its own saves again. Prefer [`Game.save`](#gamesave).

**In observe mode, name the target of an effect.** `effect add_gold = 1000` does not fail there: it changes a character led by the AI, without any error (`[T]` CK3 1.21.1.1, one launch). Write `effect title:k_france.holder = { add_gold = 1000 }`, or change the game before `observe`.

#### `Game.response`

```python
def response(self, command: str, timeout: float = 60) -> str
```

Return the console reply to the latest `run` of `command`, read from `debug.log`.

If `command` was sent N times through `run`, wait for the N-th `Running console command: <command>` line and read the reply on the next line. If it was never sent through `run`, read the reply to the last such line already in the log, or wait for the first one.

**Held-back `debug.log` lines.** While the game is paused, CK3 holds back some `debug.log` lines (`AI.Enabled`, `effect ...`, `run <file>`, and the reply of `save <name>`) until something else writes to the file; sending `effect debug_log_date = yes` flushes them within 2 s (`[T]` CK3 1.21.1.1). If the command line or its reply has not appeared after 2 s (and time remains within `timeout`), `response()` sends at most one `effect debug_log_date = yes` probe (or `effect debug_log_date=yes` when awaiting that probe) and waits the rest of `timeout`. The probe is recorded in `history` with `probe=True` (and appears in `report.md` marked `(probe)`), and its own reply is not awaited (it stays held back until the next command `[T]`).

A leading `console_success: ` is removed (`Game ticked 1 days.`); any other reply line, such as a warning or an error, is returned as it is. Raises `LogTimeout` if a line does not appear within `timeout` seconds (noting whether a probe was sent), or `PilotError` if the probe command is not confirmed.

**Silent `debug.log`.** CK3 can stop writing its normal lines to `debug.log`, usually for the rest of the session, while the game goes on and still confirms its commands (`[T]`, see [measured facts](measured-facts.md)). `response()` then raises `LogSilent`, a subclass of `LogTimeout` (both in `puppetking.debug_log`). It does so only when `console_history.txt` shows both the command and the probe sent after it, and `debug.log` does not show the probe at least 20 s later. A paused game writes that line within 2 s `[T]`, so neither a pause nor a slow computer is taken for a silence; with a `timeout` too short to tell (under about 25 s), you get a plain `LogTimeout`; a game that is closed, or that does not receive its commands, raises `PilotError`. The first time, the whole `timeout` is waited. Once the silence is known, `response()` sends its probe at once and fails within 5 s of its confirmation, or gives the reply if `debug.log` is written again. If the lines it had missed came in the meantime, the log was only late: it waits for the whole `timeout` again.

The reply is lost: **launch the game again for tests that read console replies.** A reload does not bring the log back `[T]`. Dates, saves, [live questions](#live-questions), and `error.log` still work. The silence has also been seen with open event windows (`[?]` whether they cause it).

#### `Game.errors`

```python
def errors(self) -> list[str]
```

Return the `logs/error.log` lines written since the game was launched (as a copy of the cumulative list; returns `[]` if `error_log` is `None` or the file does not exist).

```python
before = len(game.errors())
game.run("...")
new_errors = game.errors()[before:]
```

Lines caused by a [live question](#live-questions) are left out: the question reports them itself.

CK3 recreates `error.log` on every launch and writes errors while the game runs (`[T]` CK3 1.21.1.1). The base game already writes many lines there: compare before and after an action rather than expecting an empty list.

#### Live questions

```python
def is_true(self, condition: str, *, scope: str | None = None, timeout: float = 60) -> bool
def value(self, value: str, *, scope: str | None = None, timeout: float = 60) -> float
def values(self, wanted: Mapping[str, str | tuple[str, str]], *, timeout: float = 60) -> dict[str, float]
def explain(self, conditions: str | Iterable[str], *, scope: str | None = None, timeout: float = 60) -> Explanation
```

Read the running game without writing a save. See the guide [Asking the Running Game](live-questions.md) for examples, costs, and limits.

| Method | Returns |
|---|---|
| `is_true` | Whether all the triggers in `condition` are true in `scope` (default: the played character). |
| `value` | The number given by a numeric trigger or a script value block. |
| `values` | Several numbers from one file. Each entry of `wanted` is a value, or a `(scope, value)` pair. |
| `explain` | An `Explanation`: one answer per condition of a pasted trigger, or of a list of conditions. |

`timeout` is the longest wait for the answer, in seconds. All raise `ValueError` before sending anything when the text is not a condition, a value, or a scope, and `LiveQueryError` when the game gives no clear answer; `explain` only does so when the game answers nothing at all. They read `error.log` only, so they still work when `debug.log` is [silent](#gameresponse). Each call is one timing record of kind `run`; its commands are recorded in `history` with `probe=True`.

`Explanation` is a sequence of answers, each with `condition`, `result` (`True`, `False`, or `None` without a clear answer) and `error`. It has `ok` (the game's answer to the whole trigger, or `None`), `error` (why `ok` is `None`), `scope`, `blocking` (the false conditions) and `unknown`. `str()` gives one line per condition. `bool()` gives `ok`, and raises `ValueError` when it is `None`.

#### `Game.advance`

```python
def advance(self, days: int, timeout: float | None = None) -> None
```

Advance `days` in-game days while paused via `tick_day`. Works in observe mode (measured `[T]`, CK3 1.21.1.1). Raises `ValueError` if `days < 1`.

Advances of 10 days or fewer are not probed and return once `tick_day` is confirmed: only the next console command is guaranteed to see the new date (a screenshot taken right after may still fall while the advance is running). That command is typed at the earliest 0.5 s per day after `tick_day`, between 1 and 5 s, so that the days have passed. For longer advances (`days > 10`), if `self.date` is `None`, a probe is sent before `tick_day` to read the starting date and `advance` then populates `self.date`. Once `tick_day` is confirmed, Puppet King polls `debug.log` with `effect debug_log_date = yes` (alternating with `effect debug_log_date=yes`) until the target date is reached or exceeded (recording the actual date read). During a long advance with the AI on, CK3 can stop writing its normal lines to `debug.log` for good while the game goes on (`[T]`, see [measured facts](measured-facts.md)). When a probe gets no answer there within 30 s, Puppet King asks the date through a temporary `run/puppetking_date_<token>.txt` file, answered in `error.log`, until `debug.log` shows the command of the last question (older lines that the game held back, with older dates, are never used). The question covers dates that cannot all be true at once, and any answer other than exactly one is an error, so a date is never guessed. The `timeout` (default `120 + days` seconds when `None`) starts once `tick_day` is confirmed and may be exceeded by one probe. If waiting fails for any reason, `self.date` is set to `None` before the exception is re-raised. The probe commands are recorded in `self.history` with `probe=True` (and therefore appear in `report.md` marked `(probe)`).

During the wait, `advance` fails early with `PilotError` after 90 s (`_STALL_AFTER`) instead of waiting for the full `timeout` in two stall cases:

- **Silent logs:** probes are confirmed in `console_history.txt` but get no answer for 90 s, neither in `debug.log` nor in `error.log`. The game may be waiting on pending player event windows; close open player event windows in the foreground and retry.
- **Unchanged date:** the date read stays the same for 90 s (starting from the pre-`tick_day` date and resetting whenever a new date is read). Check that the in-game console is closed and that no event window is open. When the date is read from `error.log`, the first answer can be a range of days: it only counts as a new date if it does not overlap the previous one.

A slow advance whose date keeps moving is never stopped by these checks; `timeout` still caps the total wait, and `self.date` is reset to `None` on either error.

#### `Game.advance_to`

```python
def advance_to(self, date: str, timeout: float | None = None) -> None
```

Advance to the target CK3 `date` string (`YYYY.M.D`), passing `timeout` through to `advance`. Raises `PilotError` if `self.date` is unknown, `date` is before `self.date`, or the target date is not reached within `timeout`.

#### `Game.wait_until`

```python
def wait_until(
    self,
    condition: Callable[[], object],
    *,
    max_days: int,
    step_days: int = 1,
    message: str | None = None,
) -> int
```

Advance the game step by step until `condition()` returns a truthy value, and return the number of days advanced. Use it for mod events that fire "within N days" rather than on a known day:

```python
days = game.wait_until(lambda: game.screen.contains("My Event"), max_days=30)
```

`condition` takes no argument. It is called once before any advance (the method returns `0` without sending anything if it is already true), then after each step of `step_days` days. The total never goes past `max_days`: the last step is shortened. `max_days` and `step_days` must be integers of at least 1 (`ValueError` otherwise).

Each step of 10 days or fewer sends `tick_day <step>` then one date probe (`effect debug_log_date = yes`, alternating with `effect debug_log_date=yes`) before `condition` is called. The probe makes sure the days have passed, sets `self.date` to the real date, and, because the last command is no longer `tick_day`, keeps `run()` from adding a separator before the next identical `tick_day`. Steps longer than 10 days rely on the probes already sent by `advance()`.

When the budget is used up, it raises `WaitTimeout`, a subclass of both `PilotError` and `AssertionError` (pytest shows it as a failed check). Its message gives the condition description (`message`, or the callable's name), the start date, the last date read, the days advanced, and the `repr` of the last value returned by `condition` (cut to 200 characters). An exception raised by `condition` is not caught: it propagates at once.

The whole wait is one timing record of kind `wait` (label `wait_until <message>`, `days` = days advanced); the advances inside it are not recorded separately. The commands it sends, probes included, are recorded in `self.history` and therefore appear in `report.md`.

Cost: two console commands per step (`tick_day` and a probe), so about 14 s per one-day step when measured with `expect_text` on 18 December 2026, capture and OCR included `[T]`. Commands are typed faster since then, about 5 s less for each: about 5 s per step, or 2 to 3 minutes for 30 steps of 1 day, is expected, not measured yet `[?]`. Raise `step_days` when the condition stays true once it happens (for example a flag or a character state, not a window that may close) or when one-day precision is not needed: `step_days=5` divides the cost by about 5.

#### `Game.expect_text`

```python
def expect_text(
    self,
    text: str,
    *,
    within_days: int,
    step_days: int = 1,
    zone: tuple[int, int, int, int] | None = None,
    threshold: float = 0.8,
) -> int
```

Advance the game step by step until `text` is read on screen, and return the number of days advanced. It is `wait_until` with a screen check: each check captures the game window and matches the OCR lines of `zone` (whole client area by default) with the rules of [`Screen.contains`](#screencontains).

```python
game.expect_text("My Event", within_days=30)
```

Before anything is sent to the game, it raises `PilotError` if `game.screen` is `None` or if the `screen` extra is not installed (`pip install "puppetking[screen]"`). On timeout, it raises `WaitTimeout` whose message also gives the last lines read on screen, and saves the last capture as `failure_<timestamp>.png` in the output folder (recorded in `screen.captures`, so `report.md` links it under the test). The cost is the same as `wait_until`, plus one capture and OCR per check.

An event window that opens during a step is read at the check that follows that step, and `tick_day` keeps working while the window stays open `[T]` (CK3 1.21.1.1, see [measured facts](measured-facts.md#screen-capture-ocr-and-mouse-loans-t)). Each step costs two console commands (`tick_day` and the date probe), a capture and OCR: 14 s when measured, about 5 s expected since commands are typed faster `[?]`. `expect_text` does not close the event window: pressing `ESCAPE` opens the pause menu over it instead.

#### `Game.save`

```python
def save(self, name: str, timeout: float = 300, *, check_date: bool = True) -> Path
```

Write save `name`, wait for completion, verify its date, and move it to `output`.

If `output` already holds `<name>.ck3`, it is replaced only when an earlier run wrote it; any other file is renamed to `<name>_kept<N>.ck3` first (see [Files Already in the Output Folder](safety.md#files-already-in-the-output-folder)).

`name` must match `[A-Za-z0-9_\-]+` (`ValueError` otherwise). Raises `PilotError` if `<name>.ck3` already exists in `save games`, times out, has a `meta_date` mismatch against `self.date` (unless `check_date=False`, in which case `self.date` is updated to the save's date without raising), or cannot be moved.

#### `Game.reload`

```python
def reload(self, timeout: float = 120, menu_timeout: float = 10) -> None
```

Reload the starting save through the pause menu to isolate tests without restarting CK3.

Sends `Escape` until the pause menu opens (at most 4 times, each one after reading the screen for at least 3 s without finding the menu, because `Escape` also closes a window or a search box left open, and would close the menu itself) and performs three OCR-guided clicks via bounded mouse loans (`Load Game` → starting save entry → `Load`). After clicking `Load Game`, waits for `Show Invalid Savegames` as an anchor and searches the entries above it; if the starting save is not visible (the list may contain other saves, including account cloud saves), scrolls down with the mouse wheel up to 15 times until the entry appears or the list stops moving. Before clicking `Load`, reads the right-hand panel and verifies that `Filename: <save>` matches `self.save_name`: see [Checking the save name](#checking-the-save-name) below. On the third click loan (`Load`), parks the pointer above the client area if it started inside it: in windowed mode this places the cursor on the title bar and posts `WM_MOUSELEAVE` so CK3 closes any open map tooltip (`[T]`); in fullscreen mode Windows clamps the cursor to the top edge of the screen above the game's top bar (`[T]`). Once `Load` is clicked, waits for `Setting idler 'Load Save'` followed by `Setting idler 'In Game'` in `debug.log`, waits briefly for the map to settle, then probes the in-game date (recorded in `self.history`) and verifies it matches `self.save_date`. When `debug.log` is silent, these two lines never come, and it can go silent during the reload itself (`[T]`). So before opening the menu, `reload()` always sets a global variable with a new name (`puppetking_reload_<token>`) in the running game, which the loaded save does not contain. Without the lines, it accepts the reload only once that variable is gone and the date read from `error.log` is `self.save_date`. The date alone would prove nothing if the game was already on that date. The game is asked at least 30 s after the click (the time the save took to load at launch if it was longer, half of `timeout` at most), or only at the end of `timeout` if `Load Save` was written, because the game is then known to be loading. Either way, a reload that fails can take about 30 s more than `timeout`. Lines written before the command that sets the variable do not count: they may belong to an earlier reload. If `Load` was not clicked, the variable is removed. If the variable cannot be set while `debug.log` works, the reload goes on and relies on `debug.log` alone; after two such reloads in a row, `reload()` no longer tries. Setting the variable costs one more console command per reload (about 6 to 13 s `[T]`, or 15 s when the game does not answer). The game returns paused at the starting save's date.

A refused mouse loan raises [`MouseRefused`](#mouserefused), also when `Pause` is pressed right after the click on `Load`.

Measured `[T]` (CK3 1.21.1.1, one run with `-disable_ai`, 1920×1080 fullscreen, English UI): about 7.5 s after clicking `Load` (`Load Save` at 4.0 s, `In Game` at 7.5 s).

Raises `PilotError` if the starting save is unknown (`save_name` or `save_date` is `None`), the game process exited, the game window is not initialized, `mouse.policy == "keyboard_only"` or another save has a look-alike name (both checked before any keystroke), a menu entry or `Load` button is not found within `menu_timeout`, the starting save is not found in the load list (list stops moving or after 15 scrolls), `Filename:` names a different save until `menu_timeout`, or is missing in both tries (`Load` is not clicked), the load is confirmed neither by `Load Save` / `In Game` in `debug.log` nor through `error.log`, or the probed date differs from `self.save_date`. If an error occurs after clicking `Load`, `self.date` is reset to `None` before re-raising.

If `reload()` fails after opening the pause menu and before clicking `Load`, it reads the screen with OCR before each `Escape` and sends one (at most 3 presses, about 0.7 s apart; measured `[T]` on 16 December 2026: 2 presses closed the load screen then the pause menu, and each menu closed within 0.25 s) while the pause menu or the load screen is read — never when no menu is read, because `Escape` on the map reopens the pause menu. It then re-raises the original error; if the menus are still read (or cleanup fails), the message ends with `the pause or load menu may still be open` (or is attached as an exception note for non-`PilotError` exceptions). `self.date` is not modified in this case. After a failure following the click on `Load`, no cleanup `Escape` is sent and `self.date` is reset to `None`.

##### When the load menu is too dark

The panel of the load menu appears little by little, and OCR cannot read the small `Filename:` line while it is still dark (`[T]`, see [measured facts](measured-facts.md)). Reading one image can take longer than `menu_timeout`, so `reload()` never gives up after a single image. If none had a `Filename:` line, `reload()` closes the menus, writes `reload: second try` in `pilot_log.txt`, and starts again from the pause menu, once:

- The second try makes the same checks as the first one: `Load` is only clicked if the name of the save is read during that try.
- It borrows the mouse again, two or three times.
- There is no second try after any other failure: a `Filename:` line was read, even without a clear name, the menus could not be closed, or the mouse was refused.
- If the second try fails too, whatever the reason, the message starts with `both tries failed` and gives both errors. The image of a try that could not read the name is kept in `captures/`, also when the second try succeeds.

##### Checking the save name

The panel is read again every 0.4 s until it names the starting save, or until `menu_timeout`, and at least once more if the first image does not name it. The label and the name may be in two OCR boxes on the same row, and the label may lack its colon or have a misread letter. The name itself must be the expected one, ignoring case:

- If another save in `save games` looks the same to OCR (`PK_1` and `PK_l`, `pk_lab` and `pk lab`, `Comté` and `Comte`, `test_a` and `test_g`), `reload()` raises `PilotError` before any key is sent: rename or move one of them.
- If the first reading of the whole window does not give the expected name, or if that name is a part of the name of another save (`PK` and `PK 2`: OCR may miss the end), only that line is read again, at 3 and 4 times its size (the right half of the window if no label was read). The name is accepted if the readings that agree outnumber those that do not, and none of them looks like another save of the user folder, or is a longer name. A name that is a part of another one must be read at least twice.
- A `_` read as a space, `0` mixed with `O`, and `1`, `l`, `I`, `|` mixed with each other are accepted.
- In the italics of the panel, OCR reads some letters as another sign each time: `pk_/ab` or `pk_/Gb` for `pk_lab` (`[T]`, 1366×768 window). A `/` in place of `l`, `i`, `1` or `|`, and a `G` in place of `a`, only say that a character is there. Such readings are used only when the clear ones are not enough. Two readings must then agree (one of them clear if the name is a part of another one), none may fit another save with anything at that place, and no other save may be one character away from the expected name. With `save_1` and `save_2` in the folder, `save_/` is therefore refused: give the starting save a name of its own.
- The panel lets the map show through, and some parts of the map blur the larger readings: `Filename:` or a thin letter is lost (`pk_Gb`), or `a` becomes `c` or `o` (`[T]`). When nothing else is missing, the block of text around the name is read twice more, in black and white with more contrast. This is done only if the whole window gave the expected name, if no reading shows another letter or fits another save, and if no other save is one character away from the expected name or contains it. Both new readings must then agree, and the readings that agree must still outnumber the others.
- If the name is still not clear, `Load` is not clicked and the error says what to change: a name of its own if another save has a very close name, or a name without `l`, `i` or `1`. In these italics `l` was read as another sign, and `demo` was read correctly on all 26 images tried (`[T]`); `i` and `1` are advised against because they look like `l`. Some parts of the map still lead to this refusal, and trying again over the same part changes nothing.
- These checks only know the saves of the `save games` folder: a save that exists only in the cloud is not seen; the date check after loading still applies.

When the starting save is not found in the list, or the panel does not name it, the image is kept in `captures/` in the output folder and the text read in `pilot_log.txt`. Both can show the names of your other saves: look at them before sharing them.

**Measured (`[T]`):** Scrolling the save list with posted `WM_MOUSEWHEEL` messages works (CK3 1.21.1.1, Windows 11, English UI): in 1920×1080 fullscreen (15 December 2026), 3 notches moved the list down by 2 entries and `reload()` scrolled twice to find a save below 8 others; in a 1280×720 window (16 December 2026), `reload()` scrolled 3 times and found the save below 8 others.

**Limitations (`[?]`):**
- English UI only (`Load Game`, `Show Invalid Savegames`, `Filename:`, `Load`).
- When a playthrough has multiple saves, CK3 groups them by playthrough in the load list; `reload()` clicks the entry matching `self.save_name` and refuses to click `Load` if the `Filename:` guard does not match.
- In fullscreen, the parked cursor position (top edge, horizontal centre) sits just above the top alert icons: no tooltip appeared on 16 December 2026, but an icon directly under the pointer could still open one. Exclusive fullscreen and multi-monitor layouts have not been measured separately.
- Ironman saves and keyboard-only navigation through the load menu have not been measured.

#### `Game.refresh_mods`

```python
def refresh_mods(self, timeout: float = 60) -> ModRefresh
```

Say which files of the enabled mods changed since the launch, or since the last call, and whether the running game now uses them. CK3 reads some files again by itself when they are saved (`[T]` CK3 1.21.2, see [measured facts](measured-facts.md)): this method waits for that, and never takes a file for used without the line that the game writes in `debug.log`. The mod folders are only read. It needs a game launched with `mods`. Call it while the game is paused, and not in the middle of an advance.

```python
found = game.refresh_mods()
if not found.ready:
    raise SystemExit("Launch the game again, or correct the files")
game.reload()  # the state of the game is not reset by refresh_mods
```

The result is a `ModRefresh` (in `puppetking.mod_refresh`). Each list holds `ModFile` objects, with `file` (path in the mod folder), `mod` (its descriptor), `kind`, and `reason`:

| Attribute | Files |
|---|---|
| `used` | The game wrote that it read this version: events, on-actions, texts, and interface files. |
| `unconfirmed` | Scripted effects, scripted triggers, and decisions. The game read them again each time it was measured, but it writes nothing when it does. The method leaves it 8 s; it never took more than 7.7 s. |
| `needs_restart` | A descriptor (`.mod`), or a new, renamed, or deleted file. The game goes on using a deleted file (`[T]`). It read a new event file and a new scripted effect file by itself, but this was tried only twice each (`[T]`): they are still listed here. |
| `not_known` | Any other kind of file, a file that another mod loaded later replaces, a file with a date older than the change (a copy put back), and a text, scripted effect, scripted trigger, or decision changed while the game was starting. None of these was measured. |
| `mistakes` | A `{`, a `}`, or a quote is missing, with the line. Checked by Puppet King itself: CK3 accepted an event file without its last `}` and wrote nothing about it, neither while it was open nor at a new launch (`[T]` CK3 1.21.2). Only the changed files of `common`, `events`, `gui`, and `history` are checked, not the texts (`.yml`), and only brackets and quotes: a wrong name is for the game to report, in `errors`. |

- An interface file was read again with its window open, and also with its window closed (`[T]`, one try). If the game writes nothing, the call raises after `timeout` seconds.
- An editor that replaces the file by a new one ("safe write") changes nothing: event files, scripted effects, scripted triggers, and decisions saved that way were read each time, 30 times in all (`[T]`).
- `ready` is true when the last three lists are empty.
- `errors` lists the `error.log` entries written because the files were read. A file can be `used` and have errors: the game then uses what it understood. An old error that names a file that did not change is not written again (`[T]`), so it is not in this list. A remark about the whole mod, without a file, comes back each time: `Variable 'x' is used but is never set` (`[T]`).
- A file stays in `needs_restart` or `not_known` until the game is launched again, even if you undo the change, because the game may have read it in between. It stays in `mistakes` until it is corrected.
- Files that the game never reads are ignored: names that start with a dot (`.git`, `.vscode`), `.md`, `.py`, and `.toml` files, temporary files of editors, `Thumbs.db` and `desktop.ini`, and files beside the folders of the mod, such as `thumbnail.png`.

It took 8 to 8.5 s for the kinds that have a line, and 13 to 13.5 s when a kind without one was among them (`[T]` CK3 1.21.2, 16 calls, small mod). It is immediate when nothing changed. If a file changes again during the wait, it starts again with the new version. Raises `PilotError` when a file that should be in `used` has no line after `timeout` seconds, when files are still changing by then, or when the game was launched without `mods`, and [`LogSilent`](#gameresponse) when `debug.log` is silent.

#### `Game.shortcut`

```python
def shortcut(self, name: str) -> None
```

Send a named shortcut from `game/gui/shortcuts.shortcuts`. Raises `PilotError` if the shortcut name is unknown (with close-match suggestions) or uses an unsupported modifier such as `shift`. See [Keyboard Handling](keyboard.md).

#### `Game.close`

```python
def close(self) -> Report
```

Terminate CK3 and restore all player files through the guardian. Called automatically when exiting a `with` block (`__enter__` / `__exit__`). Idempotent: subsequent calls return the existing `self.report`.

---

### Steps in the report data

With `--run-game`, the pytest plugin also builds the ordered list of what each test did, in `TestRecord.steps` (`puppetking.report`), as `TraceStep` objects (`puppetking.trace`). `report.md` does not show it; it is the data of the HTML report. Nothing more is sent to the game to collect it, and an error while collecting never changes a test result.

- One entry per `reload`, `run`, `response`, `advance`, `wait` (`wait_until` and `expect_text`) or `save`, in the order they started, those of the test's fixtures included. An action called by another one belongs to the outer entry: the commands of an `advance` are in its `commands`. A `step(...)` block is not an entry; its name is in `TraceStep.steps`.
- Each entry has its kind, label, phase (`setup`, `body` or `teardown`), duration, usual duration when known, result, error, in-game dates before and after as tracked by Puppet King, commands (with their probe mark), and the name and size of a file it saved.
- `TestRecord.failed_step` is the last step started before the test failed, and `failed_in_step` says whether that step caused the failure. Steps sent later by the teardown of a fixture do not move it. The failure save is not a step.
- `TraceStep.game_errors` holds the lines that appeared in `error.log` by the end of the step (at most 50). The game writes that file late `[T]`, so **a line can be attached to the step after the one that caused it**. Lines that arrive after the last step of a test are only in `TestRecord.game_errors`.
- `TraceCommand.reply` is the console reply of a command: the first `console_...` line after its `Running console command:` line, without the `console_success: ` prefix. `response()` returns the first line of any kind, so `TraceStep.result` can differ from it (after a date probe, for example). `TraceStep.log` holds the first 20 lines that `debug.log` got from the commands or the reload of the step (`log_left_out` counts the others). Both are read after the game is closed, because the paused game holds some lines back until a later command `[T]`. Commands and `Running console command:` lines are paired in order and by text, so one missing line does not shift the others.
- `TraceCommand.reply_status` is `"found"`, `"missing"` when the reply never appeared, or `"unknown"` when `debug.log` could not be read. **The reply of the last command of a run can be missing**: lines still held back when the game is closed are probably lost `[?]`.
- `RunInfo.silences` lists the times when `debug.log` was [silent](#gameresponse), as `LogSilence` objects: `start` and `end` are `LogPlace` objects (`test`, `step`, `label`), and `end` is `None` when the log never came back. It is read after the game is closed, from the commands that the game confirmed but that `debug.log` does not have. Lines missing at the very end count only when Puppet King saw the silence during the run or when at least 3 commands in a row are missing, because the game may just have been holding them back.
- With `--ck3-trace`, `image_before` and `image_after` are the captures around the step (WebP, at most 1920 pixels wide). `save` and `response` reuse the image before them, and a step has no image after a capture error or once the game has exited. `TestRecord.image_start` is the screen when the test started, and `TestRecord.images` is `"kept"`, `"deleted"` or `"none"`.
- Folder paths are cleaned the same way as in `report.md`.

---

## `Series`

```python
from puppetking import Series
```

A named run of scenarios, one after another, used as a context manager. See [Timing a Series](timing.md) for the full guide.

```python
Series(
    name: str,
    *,
    scenarios: Iterable[str] | None = None,
    output: str | Path | None = None,
    journal: str | Path | Journal | None = None,
    printer: Callable[[str], None] | None = None,
    on_event: Callable[[SeriesEvent], None] | None = None,
    milestones: Iterable[int] = (),
    discord_webhook: str | None = None,
)
```

| Parameter | Default | Description |
|---|---|---|
| `name` | *(required)* | Short series name (one line, not a path). |
| `scenarios` | `None` | Planned scenario names, used for the estimate, the `[2/5 ...]` counter and the time left. Without it, the scenarios of the last recorded run of the series are used. |
| `output` | `None` | Folder for `status.json` and `pilot_log.txt`. Without it, no file is written but progress lines are still printed. |
| `journal` | `None` | Timing journal path or `Journal`; default `%LOCALAPPDATA%\puppetking\timings.jsonl`. |
| `printer` | `None` | Function that receives each progress line; default: standard output. |
| `on_event` | `None` | Function called with each `SeriesEvent` (`kind`, `series`, `run`, `scenario`, `data`). Its errors are logged and ignored. |
| `milestones` | `()` | Percentages (integers from 1 to 99) that emit a `milestone` event; off by default. Other values raise `ValueError` or `TypeError`. |
| `discord_webhook` | `None` | Discord webhook address; default: the `PUPPETKING_DISCORD_WEBHOOK` environment variable. An address that does not start with `https://discord.com/api/webhooks/` or `https://discordapp.com/api/webhooks/` raises `ValueError` (the message never shows it). |

Attributes: `name`, `scenarios`, `output`, `journal`, `run` (run id set on entry, `YYYYMMDD-HHMMSS`), `current_scenario`, `milestones`.

#### `Series.scenario`

```python
@contextmanager
def scenario(self, name: str) -> Iterator[None]
```

Run one named scenario inside `with Series(...)`. Nested scenarios raise `RuntimeError`. On exit, a summary record is written with the outcome (`passed`, `failed` or `interrupted`); the exception, if any, is not swallowed.

#### `Series.estimate`

```python
def estimate(self) -> SeriesEstimate
```

Estimate the duration of this series from past runs in its journal, without launching the game. The result has `seconds` (total), `lower_bound` (true when a scenario was never measured), `overhead` (median time outside scenarios, or `None`), `scenarios` (one `ScenarioEstimate` each: `name`, `seconds`, `measurements`, `message`), `message` (for example `about 42 min`, `at least 12 min`, or `not known yet (needs a passed run)` when no scenario was measured) and `lines()`. Rules: [Estimating a Series](timing.md#estimating-a-series).

### `read_status`

```python
from puppetking import read_status

def read_status(folder: str | Path) -> dict[str, Any] | None
```

Return the content of `status.json` in `folder` plus a `stale` flag (true when the file says `running` or `stalled` but the process that wrote it is gone, or its process id now belongs to another program), or `None` when there is no readable `status.json`. Fields: [Following a Running Series](timing.md#following-a-running-series).

## Cleanup

Delete or compress the files of old runs in an output folder. What is concerned and what is never touched: [Disk Space and Old Runs](disk-space.md).

### `CleanupPolicy`

```python
CleanupPolicy(
    max_runs: int | None = None,
    max_age_days: float | None = None,
    max_size: int | str | None = None,
    compress: bool = False,
    keep: tuple[str, ...] = (),
)
```

`max_size` is a number of bytes or a text such as `"5GB"`; `keep` holds file name patterns. Raises `ValueError` or `TypeError` for an invalid limit. A policy without any limit does nothing.

### `plan_cleanup`

```python
def plan_cleanup(folder: str | Path, policy: CleanupPolicy) -> CleanupPlan
```

Return what a cleanup would do, without changing anything. `CleanupPlan` has `folder`, `blocked` (why nothing can be cleaned, or `None`), the lists `delete`, `compress`, `over_size`, `kept` and `unknown`, `recorded_size`, and `excess` (bytes over `max_size` that cannot be freed). Each item has `path`, `size` and `reason`.

### `run_cleanup`

```python
def run_cleanup(folder: str | Path, policy: CleanupPolicy) -> CleanupResult
```

Make the plan again and apply it, checking each file again just before touching it. `CleanupResult` has `folder`, `blocked`, the lists `deleted`, `compressed` and `kept`, and `freed` (bytes). Raises `ValueError` when the policy has no limit or the folder cannot be an output folder, and `OSError` when it cannot be read.

---

## `compare` and `compare_launches`

```python
from puppetking import Experiment, compare, compare_launches, read_experiment
```

Repeat a scenario and compare several cases. No Windows-only module is imported. See [Measuring a Mechanic](experiments.md) for examples, the meaning of each result, and the limits.

### `compare`

```python
def compare(
    game: Game,
    arms: Mapping[str, Callable[[Game], object] | None],
    measure: Callable[[Game], Mapping[str, object]],
    *,
    days: int,
    repeat: int = 10,
    vary_start: int = 0,
    path: str | Path | None = None,
    mouse_wait: float = 30 * 60,
    printer: Callable[[str], None] = print_line,
) -> Experiment
```

| Parameter | Default | Description |
|---|---|---|
| `game` | *(required)* | A game started by `Game.launch`. Its starting save is reloaded before every run. |
| `arms` | *(required)* | One function per case, called right after the reload (`None` does nothing). It must not advance time. The first arm is the baseline; a single arm is only described. |
| `measure` | *(required)* | Called at the end of each run. Returns a non-empty dict of finite numbers, `True`/`False` (1 and 0), or `None` for a missing value. |
| `days` | *(required)* | Days to advance between the preparation and the measure (`0` or more). The date is checked. |
| `repeat` | `10` | Runs per arm. Fewer than 5 give no conclusion. With the AI off, runs of one arm are copies of each other `[T]`: 2 are enough to check it. |
| `vary_start` | `0` | Days added before the preparation at each new round. Adds one run that checks whether the game replays the same chance. |
| `path` | `None` | JSON Lines results file, continued when it exists. By default, a new file in `game.output`. |
| `mouse_wait` | `1800` | Seconds given to one run, from its first refused loan, to get a free mouse. After that the experiment stops and can be continued. `0` stops at the first refusal. |
| `printer` | standard output | Receives the cost, one line per run, and the warnings. |

A run that raises an exception is recorded as failed and the next one starts. The experiment stops after 3 failed runs in a row or when the game has exited. When a mouse loan is [refused](#mouserefused) because the mouse is in use, nothing is recorded: the experiment waits for the mouse and makes the same run again; when `Pause` was pressed, it stops at once: see [When You Use the Mouse](experiments.md#when-you-use-the-mouse). Raises `ValueError` or `TypeError` before anything is sent to the game for a bad argument, an unknown starting save, a game launched with `mouse_policy="keyboard_only"`, or a file that belongs to another experiment.

### `compare_launches`

```python
def compare_launches(
    launch: Mapping[str, Callable[[Path], Game]],
    measure: Callable[[Game], Mapping[str, object]],
    *,
    days: int,
    repeat: int = 10,
    output: str | Path,
    printer: Callable[[str], None] = print_line,
) -> Experiment
```

Same comparison with one launch per run, for arms that need different mods or options. Each function receives the output folder of the run and returns `Game.launch(..., output=folder)`; the game is always closed after the run. Results are in `<output>/experiment.jsonl`, and calling again with the same `output` continues. A run that starts on another date, or with other mods than the earlier runs of its arm, is recorded as failed. The experiment stops before the next launch when the player files may not be fully restored, and raises `RuntimeError` at the start if such a backup is still in `output`.

### `read_experiment`

```python
def read_experiment(path: str | Path) -> Experiment
```

Read a results file, finished or not. Never needs the game. Raises `ValueError` if it is not an experiment file.

### `Experiment`

| Member | Description |
|---|---|
| `runs`, `failed` | Every run in order, and the failed ones. A run has `round`, `arm`, `values`, `error`, `date`, `seconds`, `at`, `start_day`, `check`, `mods`, and `ok`. |
| `arms`, `measures` | Names of the arms and of the measured values. |
| `path`, `planned`, `stopped` | Results file, number of runs planned (`None` when read from a file), and why the experiment stopped early (`None` otherwise). |
| `replayed` | `True` when runs made in the same conditions always gave the same values, `False` when they differed, `None` when there is nothing to compare. |
| `copies` | Arms in which a run repeated exactly the values of another run made in the same conditions, with at least one number that is not whole. Their comparisons give no conclusion. |
| `values(arm, measure)`, `missing(arm, measure)` | Values of the successful runs, and how many of these runs had none. |
| `summary(arm, measure)` | `count`, `mean`, `median`, `minimum`, and `maximum`. |
| `comparisons()` | One item per measure and arm, with `measure`, `arm`, `baseline`, `verdict`, and `difference` (`value`, `low`, `high`). `low` and `high` are `None` when no interval can be given. |
| `by_start_day(arm, measure)` | Difference with the baseline for each start day (`vary_start`). |
| `notes()` | What to know before trusting the tables. |
| `to_markdown()`, `str(...)` | Tables, failed runs, and notes as Markdown. |
| `to_csv(path)` | One line per run, failed runs included (UTF-8 with BOM). |

### `measure_speed`

```python
def measure_speed(game: Game, days: int = 1825, *, timeout: float | None = None) -> Speed
```

Advance `days` days (more than 10) and return a `Speed` with `days`, `seconds`, `days_per_second`, and `low` and `high`, the range allowed by the one-second clock of `debug.log`. The days measured stop at the last date read during the advance, so `days` in the result is lower than the days asked for. Raises `SpeedError` (a `RuntimeError`) when less than 20 s could be measured, or when `debug.log` is [silent](#gameresponse). If the silence was already known, it is raised before advancing. Launch the game again to measure the speed.

---

## `check_load` and `LoadCheckResult`

```python
from puppetking import LoadCheckResult, check_load
```

Launch CK3 without a window (`-gdpr-compliant -debug_mode -nographics -shutdown_after_history`, no `-loadsave`), wait for it to finish building history and exit on its own, and return a summary. Because the game runs without a window in this mode, it cannot be scripted or driven (no console input, mouse, or screen capture); use `Game.launch()` for interactive sessions.

Measured `[T]` on CK3 1.21.1.1 (Windows 11): the game exits by itself with code 0 in about 36 s, and `debug.log` ends with `Completed running through post-history.` then `Quit: Quit from inside game`. Third-party reports say `-nographics` crashed on launch on CK3 1.16 to 1.20 (`[?]`, not measured): the call then returns `ok=False` with the exit code.

```python
from puppetking import check_load

result = check_load(output="results", mods=("mod/my_mod.mod",))
assert result.ok
print(f"Loaded in {result.duration:.1f}s ({len(result.errors)} error.log lines)")
```

### `check_load`

```python
def check_load(
    *,
    output: str | Path,
    mods: tuple[str, ...] = (),
    options: tuple[str, ...] = (),
    timeout: float = 300,
    user_dir: str | Path | None = None,
    temporary_user_dir: bool = False,
    wait: float = 3600,
) -> LoadCheckResult
```

| Parameter | Default | Description |
|---|---|---|
| `output` | *(required)* | Output directory for guardian backups and any saves moved out of `save games`. Must not be inside `save games`. |
| `mods` | `()` | Mod descriptors in `mod/<name>.mod` format, written to `dlc_load.json` (`enabled_mods`, preserving existing `disabled_dlcs`) before launch. Each mod is checked against `<name>|<mod>|Enabled` lines in `logs/debug.log` (`[T]` CK3 1.21.1.1). With `()`, `dlc_load.json` is left as is: the game loads the player's current playset, and no mod is checked. |
| `options` | `()` | Extra command-line arguments appended to the `ck3.exe` launch command. Options starting with `-loadsave` (case-insensitive) are refused with `ValueError`: `check_load` never loads a save. |
| `timeout` | `300` | Maximum seconds to wait for CK3 to exit on its own. |
| `user_dir` | `None` | Existing folder to use instead of the player's CK3 user folder. The game is launched with `-userdir=<user_dir>/`, and logs, `dlc_load.json`, and guardian backups come from that folder. Cannot be combined with a `-userdir` option (`ValueError`). Two different folders for the game and Puppet King are refused as in [`Game.launch`](#gamelaunch). Measured `[T]` on CK3 1.21.1.1, also with a path that contains spaces; `result.log_written` tells whether the game used the folder. |
| `temporary_user_dir` | `False` | `True` when `user_dir` was made for this launch only and holds no file of the player. If the launch is stopped abruptly, it then does not prevent [the next ones](safety.md#files-left-by-an-earlier-run). |
| `wait` | `3600` | As in [`Game.launch`](#gamelaunch). |

Runs the same pre-launch safety checks as `Game.launch()` (no CK3 already running once its [turn](queue.md) has come, `output` outside `save games`, sufficient free disk space, no [files left by an earlier run](safety.md#files-left-by-an-earlier-run)) and protects player files with `Guardian`.

- A non-zero exit code does **not** raise: `result.exit_code` records it and `result.ok` is `False`.
- If the game does not exit within `timeout` seconds, `check_load` force-terminates `ck3.exe`, restores player files, and raises `LoadTimeout` (`from puppetking.load_check import LoadTimeout`), a kind of `PilotError`. If the files could not all be restored, it raises a plain `PilotError`.
- Player files backed up by the guardian are restored once the process exits, unless another CK3 instance is running (then `PilotError`, backups kept; see docs/safety.md), and a `dlc_load.json` created for the run (when the player had none) is moved to `<output>/dlc_load.created.json` (listed under `Removed` in the report). If no anomalies are reported, `<output>/_guardian_backup` is removed.

### `LoadCheckResult`

```python
@dataclass(frozen=True)
class LoadCheckResult:
    exit_code: int
    duration: float
    history_done: bool
    missing_mods: list[str]
    errors: list[str]
    report: Report
    log_written: bool = True
```

| Field / Property | Type | Description |
|---|---|---|
| `exit_code` | `int` | Process exit code. |
| `duration` | `float` | Elapsed wall-clock seconds from launch to exit. |
| `history_done` | `bool` | `True` if `Completed running through post-history.` appeared in `logs/debug.log` (`[T]` CK3 1.21.1.1). |
| `missing_mods` | `list[str]` | Requested mods without a matching `...\|<mod>\|Enabled` line in `logs/debug.log` (`[T]` CK3 1.21.1.1). |
| `errors` | `list[str]` | Lines written to `logs/error.log` by this launch (pre-launch lines ignored). |
| `report` | `Report` | Restoration summary returned by `Guardian.restore()`. |
| `log_written` | `bool` | `True` if this launch wrote `logs/debug.log` in the user folder. |
| `ok` *(property)* | `bool` | `True` when `exit_code == 0 and history_done and not missing_mods`. |

---

## `Screen`

```python
from puppetking import CaptureEntry, Screen, text_matches
```

Windows Graphics Capture and OCR over the game's client area (experimental; requires `pip install "puppetking[screen]"`). Accessible as `game.screen` on a launched `Game`.

All `zone` tuples use client-area pixel coordinates `(left, top, right, bottom)`.

#### Game languages

When `ocr_language="auto"` is passed to `Game.launch()`, the language set in `pdx_settings.txt` chooses the one given to Windows OCR (`OCR_LANGUAGE_MAP` in `game.py`). Windows can only read a language whose OCR pack is installed. The nine languages are those of CK3 1.21.2; `[?]` means that reading the game in that language was never measured.

| Game language | `pdx_settings.txt` | `ocr_language` | Windows OCR pack | Reading the load menu |
|---|---|---|---|---|
| English | `l_english` | `"en"` | `en-US` | `[T]` read |
| French | `l_french` | `"fr"` | `fr-FR` | `[T]` read, also with `"en"` |
| German | `l_german` | `"de"` | look it up (below) | `[?]` |
| Spanish | `l_spanish` | `"es"` | `es-ES` | `[?]` |
| Russian | `l_russian` | `"ru"` | look it up (below) | `[?]` |
| Korean | `l_korean` | `"ko"` | look it up (below) | `[?]` |
| Simplified Chinese | `l_simp_chinese` | `"zh-Hans"` | look it up (below) | `[?]` |
| Japanese | `l_japanese` | not known: `"en"` is used | | `[?]` |
| Polish | `l_polish` | not known: `"en"` is used | | `[?]` |

**This table is only about reading text.** Whatever it says, [`Game.reload()`](#gamereload) needs the game in English: it looks for the English words of the menus (`Load Game`, `Load`...).

If the pack is missing, the first read raises `PilotError`, which says how to install it. For French, in PowerShell opened as an administrator:

```powershell
Add-WindowsCapability -Online -Name "Language.OCR~~~fr-FR~0.0.1.0"
```

It can take several minutes. The table only gives the names written in the documentation of Microsoft. For another language, this command lists the packs that Windows offers and those already installed; use the name you find in the command above (see the [Microsoft documentation](https://learn.microsoft.com/en-us/windows/powertoys/text-extractor#query-for-ocr-language-packs)):

```powershell
Get-WindowsCapability -Online | Where-Object { $_.Name -Like 'Language.OCR*' }
```

### `Screen.__init__`

```python
def __init__(
    self,
    hwnd: int,
    output_dir: Path | None = None,
    ocr_command: list[str] | None = None,
    log=None,
    language: str = "en",
    *,
    step: Callable[[], str | None] | None = None,
    step_path: Callable[[], tuple[str, ...]] | None = None,
    capture_command: list[str] | None = None,
)
```

`step` is an optional zero-argument callable returning the current step name (`Game.launch()` passes `lambda: game.current_step`). `step_path` is an optional zero-argument callable returning the full active step path, outermost first (`Game.launch()` passes `lambda: game.current_step_path`); if omitted, it falls back to `(step,)` when `step` is set, or `()`.

### `Screen` Attributes

| Attribute | Type | Description |
|---|---|---|
| `captures` | `list[CaptureEntry]` | Screenshots saved to disk (such as timeout captures from `wait_for_text()`), each recorded as `CaptureEntry(time, path, step, step_path)`. |

### `Screen` Methods

#### `Screen.capture`

```python
def capture(self) -> Image.Image
```

Capture the game window client area as an RGB PIL image.

The capture runs in a separate process, started at the first capture, so that a native crash of `windows-capture` cannot stop your script before the game is closed and the player files are restored. A process that dies, or gives no image within 20 s, is replaced and the capture is tried again, up to 3 times in all; each restart is written to `pilot_log.txt`. After that, or when the window gives no image (closed or minimized), it raises `PilotError`.

#### `Screen.read`

```python
def read(
    self,
    zone: tuple[int, int, int, int] | None = None,
    image: Image.Image | None = None,
) -> list[str]
```

Run OCR on a client-coordinate `zone` (upscaled 2x). If `image` is omitted, captures a fresh frame first.

#### `Screen.positions`

```python
def positions(
    self,
    zone: tuple[int, int, int, int] | None = None,
    image: Image.Image | None = None,
) -> list[tuple[str, tuple[int, int, int, int]]]
```

Run OCR on a client-coordinate `zone` (upscaled 2x) and return `(text, (x, y, w, h))` entries with bounding boxes converted back to client coordinates. Raises `PilotError` if the OCR worker returns no text positions.

#### `Screen.find`

```python
def find(
    self,
    expected: str,
    zone: tuple[int, int, int, int] | None = None,
    image: Image.Image | None = None,
    *,
    exact: bool = True,
    threshold: float = 0.8,
) -> tuple[int, int] | None
```

Return the client-coordinate center `(x, y)` of the first OCR line matching `expected`, or `None`. With `exact=True` (default), compares normalized full lines (so `"Load"` does not match `"Load Game"`); with `exact=False`, uses `text_matches(line, expected, threshold)`.

#### `Screen.contains`

```python
def contains(
    self,
    expected: str,
    zone: tuple[int, int, int, int] | None = None,
    image: Image.Image | None = None,
    threshold: float = 0.8,
) -> bool
```

Return `True` if any OCR line (or the joined lines) matches `expected`.

#### `Screen.wait_for_text`

```python
def wait_for_text(
    self,
    expected: str,
    zone: tuple[int, int, int, int] | None = None,
    timeout: float = 10.0,
    poll: float = 0.4,
    threshold: float = 0.8,
) -> Image.Image
```

Poll screen captures until `expected` is read, or raise `PilotError`. If `output_dir` is set, saves a `failure_<timestamp>.png` screenshot on timeout and includes its path in the error message.

#### `Screen.wait_for_position`

```python
def wait_for_position(
    self,
    expected: str,
    zone: tuple[int, int, int, int] | None = None,
    timeout: float = 10.0,
    poll: float = 0.4,
    *,
    exact: bool = True,
    threshold: float = 0.8,
) -> tuple[int, int]
```

Poll screen captures until `expected` is found (using the same matching rules as `Screen.find`), returning its client-coordinate center `(x, y)`. On timeout, saves a `failure_<timestamp>.png` screenshot in `output_dir` (recorded in `self.captures`) and raises `PilotError`.

#### `Screen.close`

```python
def close(self) -> None
```

Stop the out-of-process capture and OCR workers.

### `text_matches`

```python
def text_matches(observed: str, expected: str, threshold: float = 0.8) -> bool
```

Fuzzy-compare OCR text against an expected string.

---

## `Mouse`

```python
from puppetking import Mouse
```

Coordinate bounded mouse loans according to the chosen policy (experimental; uses only the Python standard library). Accessible as `game.mouse` on a launched `Game`.

### Policies (`mouse_policy`)

- **`"shared"`** *(default)*: waits until the physical mouse has been idle for `idle` seconds (up to `max_wait`), emits a beep and logs a `warning`-second notice (cancelable by pressing `Pause`), freezes physical mouse input for at most `max_duration` seconds, then restores the cursor. `Pause` also refuses the loan during the wait. Low-level hooks (`WH_MOUSE_LL`, `WH_KEYBOARD_LL`) are installed lazily on the first `borrow()` call and removed by `Mouse.close()` / `Game.close()`. See [Security Policy](../SECURITY.md) for exact hook behavior.
- **`"autonomous"`**: grants the loan immediately without waiting for inactivity or warning (for dedicated test machines), while keeping the `max_duration` safety timer, `Pause` abort, and cursor restoration.
- **`"keyboard_only"`**: refuses every `borrow()` call with [`MouseRefused`](#mouserefused) without installing any hooks.

### `Mouse.__init__`

```python
def __init__(
    self,
    hwnd: int,
    policy: str = "shared",
    log=print,
    idle: float = 2.0,
    max_wait: float = 30.0,
    warning: float = 3.0,
)
```

### `Mouse` Methods

#### `Mouse.borrow`

```python
@contextmanager
def borrow(
    self,
    reason: str,
    max_duration: float = 3.0,
    *,
    park: tuple[int, int] | None = None,
    always_park: bool = False,
) -> Iterator[Loan]
```

Borrow the mouse for the duration of the block and always restore it. Yields a `Loan` object. When `park` (client coordinates `(x, y)`) is given and the pointer started inside the game window's client area, moves the pointer to `park` at the end of the loan instead of restoring its original position (useful to avoid leaving the cursor over the map where it triggers tooltips). With `always_park`, it is moved there wherever it started, also from another screen, and `WM_MOUSEMOVE` tells the game so. Logs `loan: pointer parked at (x, y)` using the actual cursor position and posts `WM_MOUSELEAVE` if that position is outside the client area. Raises [`MouseRefused`](#mouserefused) if refused by the policy, by user activity, or by the `Pause` key, and `PilotError` if low-level hooks fail to install. `Pause` counts from the call to the end of the loan: if it is pressed after the last gesture, the error is raised at the end of the block.

#### `Mouse.wait_until_free`

```python
def wait_until_free(
    self, timeout: float, idle: float, *, stop: Callable[[], object] | None = None
) -> bool
```

Wait until the physical mouse has not been used for `idle` seconds, without borrowing or blocking it. Returns `False` when it is still in use after `timeout` seconds, or as soon as `stop()` is true. Raises `MouseRefused` if `Pause` is pressed, or was pressed since the last loan was asked for. Installs the low-level hooks if needed.

#### `Mouse.close`

```python
def close(self) -> None
```

Uninstall low-level hooks if they were installed.

### `Loan`

Permitted gestures during an active mouse loan (client coordinates). Yielded by `Mouse.borrow(...)`. Every gesture verifies the loan is still active and raises `PilotError` if cut by `max_duration`, or `MouseRefused` if cut by the `Pause` key.

#### `Loan.move`

```python
def move(self, x: int, y: int) -> None
```

Move the cursor to client coordinates `(x, y)` and wake the game.

#### `Loan.hover`

```python
def hover(self, x: int, y: int, wait: float = 1.0) -> None
```

Move the cursor to `(x, y)` and wait `wait` seconds.

#### `Loan.click`

```python
def click(self, x: int, y: int) -> None
```

Move the cursor to `(x, y)`, wait 0.15 s, then post a left click.

#### `Loan.scroll`

```python
def scroll(self, x: int, y: int, notches: int) -> None
```

Move the cursor to `(x, y)`, wait 0.15 s, and post `WM_MOUSEWHEEL` (with screen coordinates in `lParam`) for `notches` steps (`> 0` scrolls down, `< 0` scrolls up, `0` posts nothing), waiting 0.05 s between notches. CK3 handles these posted messages: measured `[T]` on the list of saves (CK3 1.21.1.1).

---

## `Guardian` and `Report`

```python
from puppetking import Guardian, Report
```

### `Guardian`

Back up and restore CK3 player files around an automated session. See [Save Safety and Crash Recovery](safety.md) for full behavior and recovery steps.

#### `Guardian.__init__`

```python
def __init__(self, user_dir: Path, backup_dir: Path, *, temporary_user_dir: bool = False)
```

`temporary_user_dir` is for a user folder made for a single launch, which holds no file of the player: `protect` then neither looks for [files left by an earlier run](safety.md#files-left-by-an-earlier-run) nor records the session.

#### `Guardian.files_to_copy`

```python
def files_to_copy(self, loaded_save: Path | None = None) -> list[Path]
```

Return the existing files that `protect` will back up.

#### `Guardian.protect`

```python
def protect(self, loaded_save: Path | None = None) -> None
```

Snapshot and back up player files. Must be called while CK3 is closed. Raises `FileExistsError` if `snapshot.json` already exists in `backup_dir`, or its subclass `puppetking.leftovers.LeftoverFiles` if an earlier run of the same user folder still has files to put back. Raises `puppetking.guardian.RestoreBusy` when another session is starting at the same time for more than a minute.

The session is recorded in `%LOCALAPPDATA%\puppetking\sessions` until its files are put back.

`snapshot.json` records the copies, the user folder, and the process number and start time of this Python session (`session`) and of the process that watches over it, if any (`watcher`).

#### `Guardian.resume`

```python
@classmethod
def resume(cls, user_dir: Path, backup_dir: Path) -> Guardian
```

Reload a guardian from its saved snapshot after an interrupted run. Because you may have played since, `restore` then moves each file it replaces to `<output>/_replaced_by_restore/` instead of overwriting it (listed in `Report.kept`).

Raises `FileNotFoundError` without a backup, or `ValueError` when `snapshot.json` is damaged or names a file that the guardian does not look after in `user_dir`.

#### `Guardian.locked`

```python
@contextmanager
def locked(self, wait: float | None = None) -> Iterator[None]
```

Keep every other process from restoring this backup inside the `with` block. Call `restore`, then `discard`, inside it. Raises `puppetking.guardian.RestoreBusy` (an `OSError`) when another process still holds the lock after `wait` seconds (60 by default), and `puppetking.guardian.AlreadyRestored` (a `FileNotFoundError`) when this backup is no longer there or when all its files were already put back.

#### `Guardian.preview`

```python
def preview(self) -> Preview
```

Return what `restore` would do now, without changing anything: `put_back`, `aside` (files whose current version would be kept in the output folder), `moved`, `removed`, `cleaned`, and `anomalies`.

#### `Guardian.discard`

```python
def discard(self) -> bool
```

Delete the backup once the files are restored. Returns `False` when it could not be deleted.

#### `Guardian.restore`

```python
def restore(self, output_dir: Path, *, commands: Iterable[str] = ()) -> Report
```

Restore player files and move newly produced saves. Call while CK3 is closed. A new save that cannot be moved, or a backed-up file that cannot be copied back (disk full, file open in another program), is reported in `anomalies`, and the other files are still restored.

`commands` are the console commands typed during the run (`Game.close()` passes its history): a save written by one of them is recorded, so that the next run can replace it. When `keep_replaced` is true, none is recorded, because you may have written it since: this is the case after `Guardian.resume`, and once `Game.close()` has raised without restoring.

### `Report`

```python
@dataclass
class Report:
    restored: list[str]
    moved: list[Path]
    anomalies: list[str]
    removed: list[str]
    kept: list[Path]
    cleaned: list[str]
    already_restored: bool
    unrestored: list[str]
```

Summary returned by `Guardian.restore`. `restored` lists the names of the files put back, with their subfolder of `save games` if any. `cleaned` lists the temporary effect files deleted from `run`. `already_restored` is true when `Game.close()` or `check_load()` found that another process had restored the files, and changed nothing. `kept` lists the files of the output folder that were renamed because a file of the same name was moved there, and the files replaced after `Guardian.resume`. `unrestored` lists those of the `anomalies` about a file that could not be put back or moved: without any, the restoration is over, even if the backup is kept.

---

## `PilotError`

```python
from puppetking import PilotError
```

```python
class PilotError(RuntimeError):
    """Raised when an automation step fails or a safety check refuses an operation."""
```

### `LiveQueryError`

```python
from puppetking import LiveQueryError

class LiveQueryError(PilotError):
    """The running game gave no answer, or an answer that cannot be trusted."""
```

Raised by the [live questions](#live-questions) (`is_true`, `value`, `values`, `explain`).

### `MouseRefused`

```python
from puppetking import MouseRefused

class MouseRefused(PilotError):
    """The mouse was not lent, or the person took it back with the ``Pause`` key."""
```

Raised by `Mouse.borrow`, the gestures of a `Loan`, and `Game.reload`. `refusal` says why:

| `refusal` | Meaning |
|---|---|
| `"in use"` | The mouse was still in use after `max_wait` seconds. |
| `"pause"` | `Pause` was pressed, before or during the loan. |
| `"keyboard_only"` | The mouse policy lends nothing (`Mouse.borrow` only). |

When `Game.reload` could not close the menus after the refusal, it raises a plain `PilotError` instead, with the refusal as its `__cause__`.

### `WaitTimeout`

```python
from puppetking import WaitTimeout

class WaitTimeout(PilotError, AssertionError):
    """Raised when a wait in game days ends without its condition becoming true."""
```

Raised by `Game.wait_until` and `Game.expect_text` when its budget in game days is used up. Being an `AssertionError`, it is reported by pytest as a failed check rather than an error; `except PilotError` catches it too.

---

### `GameBusy`

```python
from puppetking import GameBusy

class GameBusy(PilotError):
    queue: dict
```

Raised by `Game.launch()`, `check_load()`, and `game_turn()` when the game was not free in time. Nothing was launched or changed. `queue` holds what `python -m puppetking queue --json` shows: see [Sharing the Game Between Programs](queue.md).

## Helper Functions

```python
from puppetking import find_exe, find_user_dir, game_turn, is_game_running, save_date
```

#### `find_exe`

```python
def find_exe() -> Path
```

Locate `ck3.exe` via `CK3_EXE`, Steam libraries, or the default Steam path.

#### `game_turn`

```python
def game_turn(
    what: str | None = None,
    *,
    wait: float = 3600,
    user_dir: str | Path | None = None,
    options: Iterable[str] = (),
    series: Series | None = None,
    say: Callable[[str], None] | None = None,
    on_news: Callable[[Waiting], None] = ...,
    stop: Callable[[], bool] = ...,
    before_waiting: Callable[[], None] = ...,
) -> Turn
```

Wait until the game is free, then keep it for this process until the end of the `with` block, or `Turn.release()`. `Game.launch()` and `check_load()` already do it for each launch: call it to [keep the game between several launches](queue.md#keep-the-game-between-several-launches).

`what` is the name that the other programs see. `user_dir` and `options` are those of the launches to come. With `series`, the others also see how long it usually takes. `say` receives the news as text instead of the error output, and `on_news` every look at the queue. `stop` ends the wait with `puppetking.game_queue.Stopped` once it returns true. `before_waiting` is called once if there is something to wait for. Raises [`GameBusy`](#gamebusy) after `wait` seconds.

#### `find_user_dir`

```python
def find_user_dir() -> Path
```

Locate the CK3 user directory via `CK3_USER_DIR` or Windows Known Folder. The game itself does not read `CK3_USER_DIR`: to launch it with another folder, use `user_dir` of [`Game.launch`](#gamelaunch).

#### `is_game_running`

```python
def is_game_running() -> bool
```

Return `True` if a `ck3.exe` process is currently running.

#### `save_date`

```python
def save_date(path: Path) -> str | None
```

Extract `meta_date` from the plaintext header of a save (kinds `00` and `02`; returns `None` for binary saves such as kind `01` or kind `03`).

---

## `soft_checks` and `SoftCheck`

```python
from puppetking import SoftCheck, SoftCheckError, soft_checks
```

Collect every failed check inside a block and report them together on exit instead of stopping at the first `assert`. No Windows-only module is imported.

```python
from puppetking import soft_checks

with soft_checks() as check:
    check.equal(culture, 162, "culture id")
    check.at_least(gold, 100, "gold after the event")
    check.true("brave" in traits, "brave trait")
# raises SoftCheckError (a subclass of AssertionError) listing every failure
```

### `soft_checks`

```python
def soft_checks() -> SoftCheck
```

Return a new `SoftCheck` collector. Use it in a `with` block or call `check.raise_if_failed()` directly.

### `SoftCheck`

Context manager and check collector. On leaving a `with` block:

- If no check failed, it exits cleanly.
- If the block finished normally and any check failed, it raises `SoftCheckError`.
- If the block raised another exception and checks had already failed, the formatted failure list is attached to that exception via `add_note(...)` and the original exception propagates.

Each check method returns `True` when the check passes and `False` when it fails. `label` is optional and defaults to the method name. If a comparison raises an exception (for example `at_least(None, 100)`), the check records a failure with the error text and returns `False` instead of stopping the block.

#### `SoftCheck` Attributes

| Property | Type | Description |
|---|---|---|
| `failures` | `list[Failure]` | Copy of the recorded failures in run order. Each `Failure` is a frozen dataclass with `index`, `label`, `expected`, `actual`, `file`, and `line`. |
| `passed` | `int` | Number of checks that passed so far. |
| `total` | `int` | Total number of checks run so far. |

#### `SoftCheck` Methods

| Method | Check | Failure text (`expected`) |
|---|---|---|
| `true(value, label=None)` | `bool(value)` | `expected true` |
| `false(value, label=None)` | `not bool(value)` | `expected false` |
| `equal(actual, expected, label=None)` | `actual == expected` | `expected <expected>` |
| `not_equal(actual, expected, label=None)` | `actual != expected` | `expected not <expected>` |
| `at_least(actual, minimum, label=None)` | `actual >= minimum` | `expected at least <minimum>` |
| `at_most(actual, maximum, label=None)` | `actual <= maximum` | `expected at most <maximum>` |
| `between(actual, low, high, label=None)` | `low <= actual <= high` | `expected between <low> and <high>` |
| `approx(actual, expected, label=None, rel=1e-6, abs=1e-9)` | `math.isclose(actual, expected, rel_tol=rel, abs_tol=abs)` | `expected about <expected>` |
| `contains(container, item, label=None)` | `item in container` | `expected to contain <item>` |
| `not_contains(container, item, label=None)` | `item not in container` | `expected not to contain <item>` |

#### `SoftCheck.raise_if_failed`

```python
def raise_if_failed(self) -> None
```

Raise `SoftCheckError` if any recorded check failed (for use outside a `with` block).

### `SoftCheckError`

```python
class SoftCheckError(AssertionError):
    """Raised when one or more checks recorded by SoftCheck failed."""
```

Subclass of `AssertionError`, so `except AssertionError` catches it and pytest (and `report.md`) reports it as a failed assertion. Its message starts with `<N> of <M> checks failed:` followed by up to 15 failure lines (each showing the number, label, expected text, actual `repr` cut to 200 characters, file name, and line number) and `… and <K> more` when more than 15 checks failed.

---

## `Save`

```python
from puppetking import Change, Character, Save, SaveDiff, SaveError, SaveFormatError, SavePathError
```

Open a Crusader Kings III save file and inspect its `meta_data` header without reading the rest of the file. Uses only the Python standard library and imports no Windows-only module, so it can run offline on any platform.

```python
from puppetking import Save

with Save.open(t1) as save:
    print(save.meta.date)     # "1066.9.15"
    print(save.meta.version)  # "1.21.1.1"
    me = save.character(save.player_id)
    assert me.alive and me.gold > 100 and "brave" in me.traits

    with save.check() as check:
        check.at_least(me.prestige, 50, "prestige")
```

### `Save.open`

```python
@classmethod
def open(cls, path: str | os.PathLike[str]) -> Save
```

Open `path`, validate the 24-byte `SAV` header line (`SAV` + 2-character version + 2-character kind + two 8-character hexadecimal fields, the second giving the byte length of `meta_data`), and parse only `meta_data`:

- **Plain-text saves** (`[T]` CK3 1.21.1.1): reads the header, the `meta_data` section, and 4 bytes after it; never reads the rest of the game state on open.
- **Compressed (zip) saves** (`[?]`): detected by the `PK\x03\x04` signature after the header line or after the plain-text `meta_data` section (not by file extension). Reads `gamestate`'s uncompressed size from the zip central directory without decompressing it; when no plain-text `meta_data` precedes the zip, reads `meta_data` from the `meta` zip member if present, or streams only the leading `meta_data` block from `gamestate`.

`Save` keeps no file handle open and never memory-maps the file. The full game state is loaded into memory (decompressed for a zip) only when needed, and released when exiting a `with Save.open(...) as save:` block.

Raises `FileNotFoundError` if `path` does not exist, or [`SaveFormatError`](#saveerror-saveformaterror-and-savepatherror) if the `SAV` header is missing or malformed, the `meta_data` length is invalid, the file is truncated, `meta_data` is absent, or binary/Ironman content is detected. For binary header kinds (`01`, `03`, `05`), `Save.open` rejects the file right after reading the header with a `SaveFormatError` (`offset=None`) whose message names the kind and links to [Which Saves Work](saves.md#which-saves-work).

### `Save` Attributes

| Attribute | Type | Description |
|---|---|---|
| `path` | `Path` | Path to the save file. |
| `meta` | `SaveMeta` | Frozen header metadata parsed from `meta_data`. |
| `size` | `int` | Size in bytes of the uncompressed game state. |
| `compressed` | `bool` | `True` when the game state is stored in a zip archive, `False` for plain text. |
| `player_id` *(property)* | `int \| None` | Played character's id (`played_character.character`, `[T]` CK3 1.21.1.1), or `None` if absent or in observe mode, where the game writes `4294967295` (no character, `[T]` CK3 1.21.1.1). Raises `SaveFormatError` if present and not an integer. |

`repr(save)` shows the file name, date, and version, for example `Save('pk_test.ck3', date='1066.9.15', version='1.21.1.1')`.

### `Save` Methods

Read any value from the save by its path without relying on fixed field names (paths below measured in a CK3 1.21.1.1 save `[T]`):

```python
with Save.open(t1) as save:
    save.raw("living", "36884", "alive_data", "gold", "value")   # 28.51557
    save.raw("played_character", "character")                     # 45137
    save.raw("living", "36884")                                   # a Block
```

Each path segment is a `str` key or an `int` index into a list; an `int` given where a block is found is looked up as `str(n)` (for example `save.raw("living", 36884)`). Dotted strings are not split because keys can contain dots such as dates. Only blocks along the path are lazily indexed (cached until the `with` block exits), and parsed results (`Block`, `list`, `int`, `float`, `str`, `bool`, `Tagged`, `Op`) are not cached beyond the block index.

#### `Save.raw`

```python
def raw(self, *path: str | int) -> Any
```

Return the single value at `path`, parsing only the target value (or the first list encountered on the path).

Raises `TypeError` if `path` is empty or contains a segment that is neither `str` nor `int`, `SavePathError` if a segment is missing (listing up to 10 closest keys at that level), out of range, non-descendable, or repeated (reporting the occurrence count and suggesting `raw_all()`), or `SaveFormatError` if the save content is malformed.

#### `Save.raw_all`

```python
def raw_all(self, *path: str | int) -> list[Any]
```

Return the list of all values matching the final segment of `path` in order of appearance (a one-element list when the final key appears once or indexes a list). Raises `SavePathError` if an intermediate key is repeated or if any segment cannot be resolved, `TypeError` for an empty or invalid path, and `SaveFormatError` on malformed save content.

#### `Save.has`

```python
def has(self, *path: str | int) -> bool
```

Return `True` if `path` resolves to at least one value, or `False` when a `SavePathError` occurs (missing key, out-of-range list index, non-block descent, or ambiguous intermediate key). Does not catch `SaveFormatError` or `TypeError`.

#### `Save.get`

```python
def get(self, *path: str | int, default: Any = None) -> Any
```

Return the single value at `path`, or `default` when a `SavePathError` occurs while locating it. Raises `SavePathError` if the final key appears more than once (matching `Block.get`; use `raw_all()` instead), and does not catch `SaveFormatError` or `TypeError`.

#### `Save.character`

```python
def character(self, char_id: int | str) -> Character
```

Return a read-only [`Character`](#character) view for `char_id`, searching `living` first and then `dead_unprunable` (`[T]` CK3 1.21.1.1). Lazily reads only the top-level index, the `living` (or `dead_unprunable`) index, `traits_lookup` (at most once per call, not cached globally), and that character's block.

Raises `SavePathError` (`character <id> does not exist or was pruned by the game`) if `char_id` is absent from both blocks, `SaveFormatError` if the character entry, its fields, or `traits_lookup` are malformed (including out-of-range trait indexes), `TypeError` for non-`int`/`str` ids, or `ValueError` for non-numeric strings.

#### `Save.check`

```python
def check(self) -> SoftCheck
```

Return a new [`SoftCheck`](#softcheck) collector for use in a `with save.check() as check:` block or with `raise_if_failed()`.

#### `Save.diff`

```python
@staticmethod
def diff(
    a: Save | str | os.PathLike[str],
    b: Save | str | os.PathLike[str],
    *,
    scope: Sequence[str | int],
    max_changes: int = 200,
) -> SaveDiff
```

Compare `scope` between two saves and return a [`SaveDiff`](#savediff) sorted by path.

```python
changes = Save.diff(t0, t1, scope=("character", 36884))
print(changes)
# character.36884.alive_data.gold.value: 28.51557 -> 128.51557
# character.36884.traits: added 'brave'
```

- `a` and `b` may be paths (`str` or `os.PathLike`) or open `Save` instances. Any path is opened with `Save.open()` and closed before `Save.diff()` returns; caller-owned `Save` objects stay open.
- `scope` is a non-empty path tuple (only that block is parsed in each save through `raw()`).
- **Character shortcut**: `scope=("character", id)` locates the character in `living` or `dead_unprunable` (`[T]` CK3 1.21.1.1) using `find_character_block`, prefixes every reported path with `character.<id>`, adds `character.<id>.alive: True -> False` (or `False -> True`) when the character moves between `living` and `dead_unprunable`, and resolves trait indexes through each save's own `traits_lookup` (`[T]`; whether `traits_lookup` keeps the same order across two saves is `[?]`).
- **Comparison rules**: blocks are compared key by key (repeated keys by position), lists of blocks or nested structures by position, and lists of plain values as multisets (order ignored, one `added`/`removed` entry per differing element). Floats (and `int`/`float` pairs) are equal within `1e-9` (`abs_tol=1e-9`); `bool` is never equal to `int` or `float`.
- **Missing scope**: when `scope` is missing in one save, the whole scope is reported as a single `added` or `removed` change. When `scope` is missing in both saves (or resolves to a repeated key), `SavePathError` is raised.
- **Limits**: a `scope` is required (diffing two whole saves is out of scope), and values that change on their own every game day are not filtered out (narrow `scope` instead).
- Raises `TypeError` for an invalid `scope`, `max_changes`, or save argument, `ValueError` for a negative `max_changes` or non-numeric character id string, `FileNotFoundError` for a missing path, `SavePathError` when `scope` is absent in both saves or ambiguous, and `SaveFormatError` on malformed save data or trait indexes.

### `SaveMeta`

```python
from puppetking.save import SaveMeta

@dataclass(frozen=True, slots=True)
class SaveMeta:
    date: str | None
    version: str | None
    save_game_version: int | None
    player_name: str | None
    title_name: str | None
    raw: Block
```

| Field | Type | Source key in `meta_data` |
|---|---|---|
| `date` | `str \| None` | `meta_date` (`None` if absent). |
| `version` | `str \| None` | `version` (`None` if absent). |
| `save_game_version` | `int \| None` | `save_game_version` (`None` if absent). |
| `player_name` | `str \| None` | `meta_player_name` (`None` if absent). |
| `title_name` | `str \| None` | `meta_title_name` (`None` if absent). |
| `raw` | `Block` | Full parsed `meta_data` block (`puppetking.paradox_text.Block`). |

### `Character`

```python
from puppetking import Character

@dataclass(frozen=True, slots=True)
class Character:
    id: int
    first_name: str | None
    birth: str | None
    alive: bool
    death_date: str | None
    dynasty_house: int | None
    culture: int | None
    faith: int | None
    gold: int | float | None
    prestige: int | float | None
    piety: int | float | None
    stress: int | float | None
    health: int | float | None
    traits: tuple[str, ...]
    skills: Mapping[str, int]
    raw: Block = field(compare=False, repr=False)
```

Frozen view of a character from `living` (`alive=True`) or `dead_unprunable` (`alive=False`), returned by [`Save.character`](#savecharacter). `raw` holds the character's parsed `Block` for fields not exposed directly on the view and is excluded from `__eq__` and `__repr__`. `skills` is a read-only `Mapping[str, int]`.

The table below mirrors `_FIELDS` in `src/puppetking/save_views.py` (all paths are relative to the character block under `living.<id>` or `dead_unprunable.<id>`):

| Field | Type | Source path | Default when missing | Living only | Notes |
|---|---|---|---|---|---|
| `id` | `int` | *(character block key)* | — | No | Character id in `living` or `dead_unprunable` (`[T]`). |
| `first_name` | `str \| None` | `first_name` | `None` | No | Raw localization key or name (`[T]`); not localized. |
| `birth` | `str \| None` | `birth` | `None` | No | Date string `YYYY.M.D` (`[T]`). |
| `alive` | `bool` | *(section name)* | — | No | `True` under `living`, `False` under `dead_unprunable` (`[T]`). |
| `death_date` | `str \| None` | `dead_data.date` | `None` | No | Always `None` when `alive` is `True`; read under `dead_unprunable` (`[T]`). |
| `dynasty_house` | `int \| None` | `dynasty_house` | `None` | No | Dynasty house id (`[T]`). |
| `culture` | `int \| None` | `culture` | `None` | No | Culture id (`[T]`). |
| `faith` | `int \| None` | `rite` | `None` | No | Faith id stored under `rite` (`[T]`). |
| `gold` | `int \| float \| None` | `alive_data.gold.value` | `0` | Yes | Path `[T]`; omitting default `0` is `[?]`. Always `None` when dead. |
| `prestige` | `int \| float \| None` | `alive_data.prestige.currency` | `0` | Yes | Path `[T]`; omitting default `0` is `[?]`. Always `None` when dead. |
| `piety` | `int \| float \| None` | `alive_data.piety.currency` | `0` | Yes | Path `[T]`; omitting default `0` is `[?]`. Always `None` when dead. |
| `stress` | `int \| float \| None` | `alive_data.stress` | `0` | Yes | Path `[T]`; omitted on one measured character with no stress (`[?]`). Always `None` when dead. |
| `health` | `int \| float \| None` | `alive_data.health` | `None` | Yes | Path `[T]`. Always `None` when dead. |
| `traits` | `tuple[str, ...]` | `traits` | `()` | No | 0-based indexes resolved through top-level `traits_lookup` (`[T]`). |
| `skills` | `Mapping[str, int]` | `skill` | `{}` | No | Base values in game order (`[T]`): `diplomacy`, `martial`, `stewardship`, `intrigue`, `learning`, `prowess` (no trait or other modifiers; modifiers outside `common/traits` are `[?]`). |
| `raw` | `Block` | *(character block)* | — | No | Excluded from `__eq__` and `__repr__`. |

When a character is dead (`alive=False`, no `alive_data`), every living-only field (`gold`, `prestige`, `piety`, `stress`, `health`) is `None`, never `0`.

#### Helper Functions in `puppetking.save_views`

```python
from puppetking.save_views import find_character_block, trait_names
```

- **`find_character_block(save: Save, char_id: int | str) -> tuple[str, Block]`**: locate `char_id` in `living` first, then `dead_unprunable`, returning `(section, block)`. Raises `SavePathError` if absent from both sections or `SaveFormatError` if the entry is not a `Block`.
- **`trait_names(indexes: Iterable[int], lookup: Sequence[str]) -> tuple[str, ...]`**: turn 0-based trait indexes into trait names using a save's `traits_lookup` sequence in order. Raises `SaveFormatError` (never `IndexError`) if any index is not an integer, negative, or out of range, or if a referenced lookup entry is not a string.

### `SaveDiff`

```python
from puppetking import SaveDiff

class SaveDiff(list[Change]):
    truncated: int
```

Ordered list of [`Change`](#change) records returned by [`Save.diff`](#savediff), sorted by path and capped at `max_changes`.

- `truncated` (`int`): number of additional changes found beyond `max_changes` that were not kept.
- `str(diff)`: formats one line per change (`<dotted.path>: <before> -> <after>`, `<dotted.path>: added <after>`, or `<dotted.path>: removed <before>`, with each value formatted via `repr()` and cut to 80 characters with `…`). Appends `… and <N> more changes` when `truncated > 0`, or returns `no change` when empty with `truncated == 0`.

### `Change`

```python
from puppetking import Change

@dataclass(frozen=True, slots=True)
class Change:
    path: tuple[str | int, ...]
    kind: Literal["added", "removed", "changed"]
    before: Any
    after: Any
```

Frozen dataclass describing one difference inside a [`SaveDiff`](#savediff):

| Field | Type | Description |
|---|---|---|
| `path` | `tuple[str \| int, ...]` | Full path of the differing value (keys and list/repeated-key indexes, or `("character", id, ...)` for a character scope). |
| `kind` | `Literal["added", "removed", "changed"]` | Kind of change. |
| `before` | `Any` | Previous value (`None` when `kind == "added"`). |
| `after` | `Any` | New value (`None` when `kind == "removed"`). |

### `SaveError`, `SaveFormatError`, and `SavePathError`

```python
from puppetking import SaveError, SaveFormatError, SavePathError
```

- **`SaveError`**: base exception for Paradox save reading, parsing, and lookup errors.
- **`SaveFormatError(SaveError)`**: raised when a save container or Paradox text is malformed, truncated, binary, or Ironman (for binary header kinds `01`, `03`, and `05`, the message names the kind and links to [Which Saves Work](saves.md#which-saves-work); other format errors note that Ironman and binary saves cannot be read). Exposes `.offset: int | None` with the byte offset when known.
- **`SavePathError(SaveError, LookupError)`**: raised by `Save.raw`, `Save.raw_all`, `Save.get`, or `Block` lookups when a key or path segment is missing (with the full path, last part found, and up to 10 closest keys at that level), a list index is out of range, a non-block value is descended into, or a repeated key makes a single-value lookup ambiguous (reporting the occurrence count and suggesting `raw_all()` / `get_all()`).

---

## `read_values`

```python
def read_values(
    save: Save | str | os.PathLike[str],
    values: Mapping[str, Sequence[str | int] | Callable[[Save], Any]],
) -> dict[str, Any]
```

Read several named values from one save, in the order given. A path is opened, then closed; an open `Save` stays open. Each entry is a path for [`Save.raw`](#saveraw), a `("character", id, field)` shortcut where `id` can be `"player"`, or a function receiving the open `Save`. Entries are checked before the save is opened. Raises `TypeError` or `ValueError` for an invalid entry and `SavePathError` for a value that is not in the save, with the name of the entry as a note. Guide: [Checking and Following Values](values.md).

---

## `check_snapshot`

```python
def check_snapshot(
    values: Mapping[str, Any],
    reference: str | os.PathLike[str],
    *,
    update: bool = False,
    tolerance: float | Mapping[str, float] = 0.0,
    received: str | os.PathLike[str] | None = None,
) -> Literal["matched", "created", "updated"]
```

Compare `values` with the reference text file `reference`. In pytest, use the [`ck3_snapshot`](#reference-files-ck3_snapshot) fixture instead.

- `values`: names mapped to numbers, text, booleans, `None`, lists, sets, mappings, a `Character`, or parsed save blocks. Nested values get one line each, named `me > skills > diplomacy`.
- `update`: `False` never writes to `reference`. `True` writes it when it is missing or different, and leaves a matching file untouched.
- `tolerance`: largest accepted difference between two numbers, for all values or per name.
- `received`: file that gets the values read when the check fails, and is removed once the check passes.
- Raises **`SnapshotError`** (a subclass of `AssertionError`) when the reference is missing or different, listing up to 12 differences; **`SnapshotFormatError`** (a subclass of `ValueError`) when an existing file is not a snapshot (it is never replaced, even with `update=True`) or, without `update`, has a line that cannot be read; `TypeError` or `ValueError` for values that cannot be written and for an invalid tolerance.

---

## `track_values`, `track_saves`, and `Track`

### `track_values`

```python
def track_values(
    game: Game,
    values: Mapping[str, Sequence[str | int] | Callable[[Save], Any]],
    *,
    days: int,
    every: int = 30,
    csv: str | os.PathLike[str] | None = None,
    keep_saves: bool = False,
    name: str = "track",
    max_points: int = 100,
    printer: Callable[[str], None] | None = None,
) -> Track
```

Advance `game` by `days` days and read `values` (same form as [`read_values`](#read_values)) at the start, then every `every` days, then at the end. Each point writes a full save, reads it, and deletes it unless `keep_saves=True`; see [What It Costs](values.md#what-it-costs).

- Each value must be a single number, text, boolean, or `None`; anything else raises `TypeError`.
- A value missing at the first point raises `SavePathError` before any advance. Missing later, it is `None`. `"player"` is the character played at the first point, for the whole track.
- `csv`: file written point by point, replaced if it exists.
- `name`: start of the save names (`<name>_001_1066_9_15.ck3`). An existing file is never overwritten.
- `printer`: receives the messages about cost and missing values. Default: print them.
- Raises `ValueError` when more than `max_points` points are asked for, before anything is sent to the game, and `TrackError` when `keep_saves=True` and the disk is too small for the saves to come.

### `track_saves`

```python
def track_saves(
    saves: Iterable[str | os.PathLike[str]],
    values: Mapping[str, Sequence[str | int] | Callable[[Save], Any]],
) -> Track
```

Build a `Track` from existing saves, sorted by in-game date, without the game. Raises `TrackError` when a save has no date or two saves have the same one.

### `Track`

| Member | Meaning |
|---|---|
| `track[name]` | List of the values of `name`, `None` where there was none. |
| `names` | Names followed, in order. |
| `dates` | In-game date of each point. |
| `points` | List of `TrackPoint(date, day, values)`; `day` counts from the first point. |
| `to_csv(path)` | Write a UTF-8 (with BOM) CSV file with the columns `date`, `day`, then one per value; return its path. |
| `to_svg(path, names=None, *, title=None)` | Write an SVG line chart with one panel per value; return its path. `names` selects and orders the panels. Raises `ValueError` when there is no number to draw. |

`TrackError` is a subclass of `RuntimeError`.

---

## pytest plugin

```bash
pip install "puppetking[pytest]"
```

The `[pytest]` extra only installs pytest itself. The plugin is registered by any install of `puppetking`, through the `pytest11` entry point, and pytest then loads it in every project of that environment (see [Loading and turning off the plugin](#loading-and-turning-off-the-plugin)). It adds the `game` and `fresh_save` markers, a `game` fixture, a [`ck3_snapshot`](#reference-files-ck3_snapshot) fixture, and these options:

| Option | Meaning |
|---|---|
| `--run-game` | Run the tests that use the game. Without it, they are skipped. |
| `--ck3-save NAME` | Throwaway save to load (name inside `save games`, without `.ck3`). Defaults to `PUPPETKING_TEST_SAVE`. Required with `--run-game`. |
| `--ck3-output FOLDER` | Folder for saves and guardian backups, relative to the rootdir. Default: `puppetking-results`. |
| `--ck3-mods NAME` | Mod to enable. Repeat for several mods. |
| `--ck3-option OPTION` | Extra command-line option passed to the game (repeat for several; write with `=`). |
| `--ck3-user-dir FOLDER` | Existing CK3 user folder to use instead of the one in Documents, relative to the rootdir: `user_dir` of [`Game.launch`](#gamelaunch). |
| `--ck3-console-scancode CODE` | Code of the console key, when it is not the one left of `1`. Default: `0x29`. See [Keyboard Handling](keyboard.md#3-console-toggle-key-console_scancode-t). |
| `--ck3-wait MINUTES` | How long to wait while another program or you use the game. Default: `60`; `0` gives up at once. See [Sharing the Game](queue.md). |
| `--ck3-no-failure-save` | Do not save the game when a test fails. |
| `--ck3-no-failure-capture` | Do not capture the screen when a test fails. |
| `--ck3-trace {off,on,on-failure}` | Capture the screen at the start of each game test and after each of its steps (needs the screen extra). `on` keeps every image, `on-failure` keeps those of failed tests and deletes the others. Default: `off`. See [Testing a Mod with pytest](pytest.md#capture-every-step---ck3-trace). |
| `--ck3-fail-on-errors` | Fail a test that adds lines to the game's `error.log`. |
| `--ck3-fail-on-mod-loading-errors` | Fail the run (exit code 1) when `error.log` lines written while loading name a file of a mod given with `--ck3-mods`. See [Testing a Mod with pytest](pytest.md#game-errors). |
| `--ck3-no-tiger` | Do not check the mod files with ck3-tiger, if it is installed, before the launch. See [Checking Before Each Launch](mods.md#checking-before-each-launch). |
| `--ck3-tiger-baseline FILE` | Show only the ck3-tiger remarks that are not in this record, saved by `python -m puppetking tiger`. |
| `--ck3-tiger-stop` | Do not launch the game when ck3-tiger has a new `error` or `fatal` remark, or could not check. Needs `--ck3-tiger-baseline`. |
| `--ck3-isolation {none,reload}` | `reload` reloads the starting save before every test that uses `game`, as if each one were marked [`fresh_save`](#starting-a-test-from-the-starting-save-fresh_save). Default `none`: only marked tests are reloaded. |
| `--ck3-retries N` | Try a failed game test again, up to `N` times, each time from the starting save (needs the screen extra). A test that then passes is flaky, and the run still fails. Default: `0`. See [Testing a Mod with pytest](pytest.md#try-a-failed-test-again---ck3-retries). |
| `--ck3-allow-flaky` | Do not fail the run because of flaky tests. |
| `--ck3-keep-open` | After the first failed game test, leave the game open until you press Enter or quit the game (30 minutes at most), then restore the player files and end the run. See [Testing a Mod with pytest](pytest.md#look-around-after-a-failure---ck3-keep-open). |
| `--ck3-update-snapshots` | Write the reference files of [`ck3_snapshot`](#reference-files-ck3_snapshot) that are missing or different, instead of failing. |
| `--ck3-series NAME`, `--ck3-journal FILE`, `--ck3-milestones 25,50,75` | Name of the series, timing journal and progress milestones. See [Timing a Series, Progress and Notifications](timing.md). |
| `--ck3-results FILE` | Results file to compare with another run. Default: `results.json` in the output folder. An existing file is kept under a dated name. See [Compare Two Runs](report.md#compare-two-runs). |
| `--ck3-max-runs N`, `--ck3-max-age-days DAYS`, `--ck3-max-size SIZE`, `--ck3-compress` | Before the launch, clean the output folder with this [`CleanupPolicy`](#cleanup). Off by default. |

```python
def test_console_answers(game):
    game.run("observe")
```

```bash
python -m pytest --run-game --ck3-save MyThrowaway_1066_09_15
```

The `game` fixture is session-scoped: the game is launched once and **all tests that use it share the same running game**, so a change made by one test (date, console commands, characters) is still there in the next one. Keep such tests independent of their order, or mark a test with [`fresh_save`](#starting-a-test-from-the-starting-save-fresh_save) (or pass `--ck3-isolation=reload`) to reload the starting save before it. The game is closed and the player files restored at the end of the session, also after a failed test or Ctrl+C.

### Starting a test from the starting save (`fresh_save`)

Mark a test with `@pytest.mark.fresh_save` to have the plugin call [`Game.reload()`](#gamereload) before it runs, so it starts from the starting save whatever the earlier tests did. The marker can be set on a test, a class or a module (`pytestmark = pytest.mark.fresh_save`), and works with `--strict-markers`.

```python
import pytest

@pytest.mark.fresh_save
def test_gold_is_added(game):
    game.run("add_gold 100")
```

- The reload happens during the test's setup, after the `game` fixture and the class-, module- and session-scoped fixtures, and before the test's own function-scoped fixtures. What a class, module or session fixture changes in the game is therefore undone by the reload.
- The test whose setup launched the game is not reloaded when `game.history` is still empty at that point, since the game is already on the starting save. Keyboard shortcuts and mouse actions are not in `game.history`: a session fixture that only used them is not detected.
- The marker does nothing on a test that does not use the plugin's `game` fixture, and marked tests are still skipped without `--run-game`.
- A reload takes about 45 s to over a minute depending on the machine and on how far down the list the save is (measured on a laptop: 46 to 74 s `[T]`, and up to 1 min 50 s when CK3 stops writing to `debug.log`, see [measured facts](measured-facts.md)), borrows the mouse three times (plus brief scroll loans if the save is further down the list) and needs the English UI and the screen extra. With `--run-game`, the run stops before the game is launched if a collected game test carries the marker (or `--ck3-isolation=reload` is passed) and the screen extra is missing (`pip install "puppetking[screen]"`).
- `--ck3-isolation=reload` applies the same rules to every test that uses `game`, without marking each one; with the default `--ck3-isolation=none`, marked tests are still reloaded. Because each reload takes about 45 s to over a minute (roughly 15 to 25 minutes for 20 isolated tests), this suits nightly runs better than quick checks. See [One Game for the Whole Run](pytest.md#one-game-for-the-whole-run) for the full guide.
- In `report.md`, the header shows the isolation mode, the number of tests reloaded and the total time (`Isolation: reload (12 tests reloaded, 7 min 40 s)`). The commands sent by the reload are listed under the test with `(step: reload)`, followed by a `Fresh save: reloaded in 38 s` line (or the error). Lines written to `error.log` during the reload are listed under **Game errors during reload** and do not count for `--ck3-fail-on-errors`.
- If the reload fails, the test is reported as an error in setup, and every remaining test that uses `game` fails at setup with `game not trusted after a failed reload in <test>`, without sending anything to the game. The game is still closed and the player files restored at the end of the session.

Tests that use the fixture get the `game` marker, so `-m "not game"` leaves them out. The fixtures `ck3_save`, `ck3_output`, `ck3_mods` and `ck3_options` give the option values.

When `--run-game` is passed, the plugin writes a Markdown report (`report.md`) in the output folder at the end of the session, listing each test's status, duration, commands, failure captures and error. It writes `report.html` next to it from the same data (see [Reading the HTML Report](report.md)); if one of the two cannot be written, the other still is. When the body of a test that uses `game` fails and the screen extra is installed, the plugin captures the screen to `report-files/captures/<test>_failure.webp` and links to it (pass `--ck3-no-failure-capture` to turn this off); without a capture, the report gives the reason. It then saves the game to the output folder (`failure_<test>_<n>.ck3`, waiting at most 120 s per save) and links to it in `report.md` (pass `--ck3-no-failure-save` to turn this off). If the game process has exited, the report notes that no save could be written; if saving fails, the error is recorded in `report.md` and in pytest's output without masking the test failure, and no further failure saves are attempted for the rest of the session.

With `--ck3-retries`, a test tried again is one `TestRecord`: its last attempt, numbered `attempt`, with the failed ones before it in `earlier_attempts`. Its `outcome` is `"flaky"` unless the last attempt failed too, and `last_outcome` says how that attempt ended (`"passed"`, `"skipped"`, or `"interrupted"` by Ctrl+C).

### Scenario files

The plugin collects `*.ck3test.toml` files as tests that use `game`. See [Running Scenarios with pytest](scenarios.md#running-scenarios-with-pytest).

### Reference files (`ck3_snapshot`)

```python
ck3_snapshot(values, name=None, *, tolerance=0.0)
```

Function-scoped fixture that compares `values` with `snapshots/<test file>/<test>.txt`, next to the test file, using [`check_snapshot`](#check_snapshot). `name` (letters, digits, `_`, `-`) tells apart several checks in one test: calling it twice with the same name raises `ValueError`. A missing or different reference fails the test, unless `--ck3-update-snapshots` is passed; the files written are listed at the end of the run. On failure, the values read are written under `<--ck3-output>/snapshots/`. The fixture does not launch the game by itself, so it also works on existing saves. Characters of the test name that do not fit in a file name are replaced, and a short code is then added to keep the name unique. See [Snapshots](values.md#snapshots).

### Loading and turning off the plugin

Python entry points cannot depend on an extra, so the plugin is active wherever `puppetking` and `pytest` are installed together, even in a project that never uses Puppet King. In every pytest run of that environment it adds:

- the options above, listed in `pytest --help`;
- the `game` and `fresh_save` markers;
- the `game`, `ck3_save`, `ck3_output`, `ck3_mods`, `ck3_options` and `ck3_snapshot` fixtures.

Loading it imports no Windows-only module, and a project that uses no marker and no fixture named `game` is not affected in practice. Watch for these cases:

- If your own `conftest.py` or plugin already adds an option with the same name (for example `--run-game`), pytest stops at startup with an error saying that the option is already added (the exact message depends on the pytest version).
- Any test marked `@pytest.mark.game` is skipped without `--run-game`, even in another project, because the plugin owns that marker name.
- A test that uses your project's own fixture named `game` (defined in a `conftest.py` that does not request the plugin's `game`) is left alone: it is neither marked nor skipped.

To turn the plugin off for one run:

```bash
python -m pytest -p no:puppetking
```

To turn it off for a whole project, add it to the pytest configuration, for example in `pyproject.toml`:

```toml
[tool.pytest.ini_options]
addopts = "-p no:puppetking"
```

---

## CLI

`python -m puppetking COMMAND --help` lists the options of a command. An option that does the same thing has the same name in every command, and the same name with `--ck3-` in front in pytest, where the options of all plugins share one list:

| Option | pytest | Meaning |
|---|---|---|
| `--save NAME` | `--ck3-save` | Starting save, without `.ck3`. |
| `--mod mod/NAME.mod` | `--ck3-mods` | Mod to load. Repeat it for several mods. |
| `--output FOLDER` | `--ck3-output` | Folder for what the command writes. |
| `--option=OPTION` | `--ck3-option` | Extra option for the game. Repeat it for several. |
| `--wait MINUTES` | `--ck3-wait` | How long to wait for [a game in use](queue.md). Default: 60. |
| `--series NAME` | `--ck3-series` | Series name in the [timing journal](timing.md#the-timing-journal). |
| `--no-failure-save` | `--ck3-no-failure-save` | Do not save the game after a failure. |
| `--max-runs`, `--max-age-days`, `--max-size`, `--compress` | the same with `--ck3-` | [Cleanup of old runs](disk-space.md). |

```bash
python -m puppetking doctor
```

Print environment diagnostics without launching CK3. Returns `0` when `ck3.exe` and the user directory exist (even if optional screen/OCR dependencies are absent), or `1` otherwise.

```bash
python -m puppetking saves [--all] [--user-dir FOLDER]
```

List the saves of the `save games` folder, newest first, and say for each one if `Game.launch()` accepts it, with the same check, and if `Save.open()` can read its header. Reads at most the first 4 KB of each file, writes nothing, and works while the game is running. Shows the 20 newest saves, or all of them with `--all`. Exit code: `0`, or `1` when there is no save or when the folder cannot be read. See [List your saves](saves.md#list-your-saves).

```bash
python -m puppetking init --mod MOD [--mod MOD ...] --save NAME [--output FOLDER] [--user-dir FOLDER]
```

Write a first test for the last `--mod`, as `<mod>.ck3test.toml`, and print the command that runs it. Never launches the game and never replaces a file. Without `--mod`, lists the mods of the user folder; the save is checked as by `Game.launch()`. Returns `0` when the test was written, or `1` otherwise. See [Let Puppet King Write the First Test](scenarios.md#let-puppet-king-write-the-first-test).

```bash
python -m puppetking selfcheck --save NAME [--output FOLDER] [--option=OPTION ...] [--user-dir FOLDER] [--console-scancode CODE] [--wait MINUTES] [--no-mouse]
```

Launch the game once and check, step by step, that Puppet King works in it. Returns `0` when no step failed, `1` when a step or the launch failed, or `130` after Ctrl+C; the game is closed and the player files are restored in every case. Returns `2` when an option or the user folder is refused, or `3` when the game was still in use after `--wait` (nothing was launched). `--no-mouse` skips the reload, the only step that borrows the mouse. See [Check that everything works in the game](setup-checks.md#check-that-everything-works-in-the-game).

```bash
python -m puppetking estimate --series NAME [--scenario NAME ...] [--journal FILE]
```

Print the estimated duration of a series, one line per scenario and the total. Never launches the game. Returns `1` when the journal cannot be read.

```bash
python -m puppetking timings --csv [--journal FILE] [--output FILE]
```

Write the timing journal as CSV, to `FILE` (UTF-8 with BOM) or to standard output (no BOM). Never launches the game.

```bash
python -m puppetking status FOLDER
```

Print the progress of a series from `FOLDER/status.json`, with a `stale` line when the run is no longer alive. Returns `1` when there is no readable `status.json`.

```bash
python -m puppetking compare-runs OLD NEW
```

Show which tests changed between two pytest runs, from their `results.json` files or their output folders. Never launches the game. Returns `1` when a test is newly failing or missing, `2` when a file cannot be read, `0` otherwise. See [Compare Two Runs](report.md#compare-two-runs). To repeat an experiment and compare its cases, see [`compare`](#compare-and-compare_launches) instead.

```bash
python -m puppetking restore FOLDER [--apply] [--user-dir FOLDER]
```

Put back the player files left by a run that was stopped abruptly; `FOLDER` is its output folder. Without `--apply`, only shows what would be done. Never launches the game. Returns `0` when everything was restored or only shown, or `1` when it was refused or when something could not be restored. See [Recovery After a Crash](safety.md#recovery-after-a-crash-or-interrupted-script).

```bash
python -m puppetking support-file FOLDER [--user-dir FOLDER]
```

Write `puppetking-support.zip` in the current folder (`puppetking-support-2.zip` if it exists, and so on) with the text files that explain a problem, from the output folder of a run and the logs of the game. User name, computer name, folders and webhook addresses are hidden; no save or image is included, and nothing is sent. Returns `0` when the file was written, or `1` otherwise, for example while the run is still going on. See [How do I report a problem?](faq.md#how-do-i-report-a-problem).

```bash
python -m puppetking run FILE [FILE ...] [--check] [--save NAME] [--output FOLDER] [--option=OPTION ...] [--user-dir FOLDER] [--console-scancode CODE] [--wait MINUTES] [--series NAME] [--no-failure-save] [--no-tiger] [--tiger-baseline FILE] [--tiger-stop]
```

Run no-code scenario files (`*.ck3test.toml`, or folders of them), with one game launch per file. Every file is checked first; `--check` stops there and never launches the game. If ck3-tiger is installed, it then checks the files of the mods: see [Checking Before Each Launch](mods.md#checking-before-each-launch). Returns `0` when every scenario passed, `1` when one failed, `2` when a file was refused or `--tiger-stop` stopped the run (nothing was launched), `3` when none failed but the game was still in use after `--wait`, or `130` after Ctrl+C. See [Testing a Mod Without Writing Code](scenarios.md).

```bash
python -m puppetking watch FILE [--restart] [--save NAME] [--output FOLDER] [--option=OPTION ...] [--user-dir FOLDER] [--console-scancode CODE] [--wait MINUTES]
```

Launch the game, run a scenario file, and run it again in the same game each time a file of its mods or the scenario is saved. Uses [`Game.refresh_mods`](#gamerefresh_mods), then [`Game.reload`](#gamereload), which borrows the mouse. Needs the screen extra. Returns `0` when it ended normally, whatever the results (Ctrl+C, game closed, or 30 minutes without a change), `1` when the game did not start or did not close, `2` when something was refused and nothing was launched, or `3` when the game was still in use after `--wait` (nothing was launched). See [Running Again After Each Change](scenarios.md#running-again-after-each-change).

```bash
python -m puppetking record FILE --save NAME [--mod MOD ...] [--ai] [--output FOLDER] [--option=OPTION ...] [--user-dir FOLDER] [--console-scancode CODE] [--wait MINUTES] [--overwrite]
```

Launch the game, follow the commands typed in its console until Ctrl+C, and write them to `FILE` as a scenario (`.ck3test.toml`) or a Python script (`.py`). Doubtful places are marked `CHECK`. Returns `0` when the file was written, `1` when nothing usable was recorded or the game did not start or close cleanly, `2` when it was refused (nothing was launched), `3` when the game was still in use after `--wait` (nothing was launched), or `130` after Ctrl+C while the game was loading. See [Recording a Test](recording.md).

```bash
python -m puppetking clean FOLDER [--max-runs N] [--max-age-days DAYS] [--max-size SIZE] [--compress] [--keep PATTERN ...] [--apply]
```

Show which files of old runs a cleanup of `FOLDER` would delete or compress, or do it with `--apply`. See [Disk Space and Old Runs](disk-space.md).

```bash
python -m puppetking unpack ARCHIVE [--output FILE]
```

Write back the save held in a `.ck3.gz` archive. Never replaces a file, and keeps the archive.

```bash
python -m puppetking errors [--mod MOD ... | --no-mods] [--baseline FILE] [--save-baseline FILE] [--overwrite] [--output FOLDER] [--timeout SECONDS] [--wait MINUTES]
```

Load mods without a window, in a separate user folder, and show the errors grouped by mod and file; with `--baseline`, only the new ones. Returns `0`, `1` when `--baseline` is given and there are new errors, `2` when the load failed, `3` when the game was still in use after `--wait` (nothing was launched), or `130` after Ctrl+C. See [Showing Only the New Errors](mods.md#showing-only-the-new-errors).

```bash
python -m puppetking find-mod [--error TEXT] [--mod MOD ...] [--always-load MOD ...] [--without MOD ...] [--output FOLDER] [--timeout SECONDS] [--wait MINUTES]
```

Launch the game with fewer and fewer mods to find the smallest group that makes it crash while loading, or write a given error. The same command resumes an interrupted search. Returns `0` when a group is found, `1` when there is no sure answer, `2` on an error, `3` when the game was still in use after `--wait`, or `130` after Ctrl+C. See [Finding Which Mods Cause a Crash](mods.md#finding-which-mods-cause-a-crash).

```bash
python -m puppetking events --mod MOD [--json] [--user-dir FOLDER]
```

List the events of a mod from its files, without launching the game: identifier, file and line, type, hidden or not, and scope when it is not a character. Returns `0`, `1` when a file could not be read to its end (the others are listed), or `2` when the mod was not found. `--json` also gives the localization key of the title. See [Listing the Events of a Mod](mods.md#listing-the-events-of-a-mod).

```bash
python -m puppetking try-events --mod MOD --save NAME [--only NAME ...] [--always-load MOD ...] [--no-captures] [--output FOLDER] [--option=OPTION ...] [--user-dir FOLDER] [--console-scancode CODE] [--wait MINUTES]
```

Launch the game, fire every event of a mod once, keep an image of each window, close it, and write a page with all of them, without saying whether an event is good or broken. Borrows the mouse for a moment to close each window; needs the screen extra and the game in English. Returns `0` when the run went to its end whatever the errors, `1` when it stopped before, `2` when it was refused and nothing was launched, `3` when the game was still in use after `--wait`, or `130` after Ctrl+C; the game is closed and the player files are restored in every case. See [Looking at the Window of Every Event](mods.md#looking-at-the-window-of-every-event).

```bash
python -m puppetking tiger --mod MOD [--mod MOD ...] [--baseline FILE | --save-baseline FILE] [--overwrite] [--all] [--timeout SECONDS] [--user-dir FOLDER]
```

Check the files of mods with ck3-tiger, a separate program that you install yourself, without launching the game; with `--baseline`, show only the remarks that are not in the record. The program is found through the `PUPPETKING_TIGER` environment variable (its full path), then in `PATH`. Returns `0` when the check ran, `1` when `--baseline` is given and a new remark is an `error` or a `fatal`, `2` when the check could not run, or `130` after Ctrl+C. See [Checking the Mod Files with ck3-tiger](mods.md#checking-the-mod-files-with-ck3-tiger).

```bash
python -m puppetking queue [--json]
python -m puppetking queue reserve [--minutes N] [--wait]
python -m puppetking queue release
python -m puppetking queue first NUMBER
```

Show which program has the game and which ones wait, reserve the game for yourself, end the reservation, or let a waiting program go next. Never launches or closes the game. Returns `0`, `1` when the queue cannot be read or no waiting program has this number, or `130` after Ctrl+C. See [Sharing the Game Between Programs](queue.md).

```bash
python -m puppetking mcp --save NAME [--save NAME ...] --output FOLDER [options]
```

Serve the MCP tools for an AI agent on standard input and output (needs `pip install "puppetking[mcp]"`). An MCP client starts this command; it launches the game only when the agent asks. Returns `1` when the extra is missing and `2` when an option is refused. See [Driving the Game from an AI Agent](mcp.md).
