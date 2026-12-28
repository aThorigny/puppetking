import pytest

from puppetking import main_menu

FRONTEND = "[12:53:28][D][gameapplication.cpp:584]: Setting idler 'Frontend' with NO init options"
LOAD_SAVE = "[12:53:31][D][gameapplication.cpp:584]: Setting idler 'Load Save' with init options"
STORE_ERROR = "[12:52:13][E][dlc.cpp:881]: Could not find item in store backend."
# As error.log had it, with fewer names (CK3 1.21.2, Steam closed)
MISSING = [
    "[12:53:00][E][jomini_effect.cpp:1181]: Variable 'x' is used but is never set.",
    '[12:53:04][E][x.cpp:216]: Error: "\x16warning_icon! \x15X Missing DLCs:\x15!',
    "\x15indent_newline:2 • Coronations\x15!",
    "\x15indent_newline:2 • Silk & Silver\x15!",
    '\x15indent_newline:2 • Wards & Wardens\x15!: }, near line: 546" in file: "" near line: 546',
    "[12:53:05][E][other.cpp:1]: indent_newline:2 • Not a DLC!",
]


@pytest.fixture
def clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(main_menu.time, "monotonic", lambda: now[0])
    return now


def _wait(clock, menu, seconds):
    """Let ``seconds`` pass with one look at the log each second, as in a launch."""
    for _ in range(seconds):
        clock[0] += 1
        menu.seconds()


def test_a_game_that_starts_is_not_on_its_menu(clock):
    menu = main_menu.MainMenuWatch(lambda: ["[12:52:12][D][x.cpp:1]: startup"])
    clock[0] += 500
    assert menu.seconds() is None
    assert not menu.is_stuck()


def test_the_game_is_stuck_after_a_minute_on_its_menu(clock):
    lines = []
    menu = main_menu.MainMenuWatch(lambda: lines)
    _wait(clock, menu, 76)
    lines.append(FRONTEND)
    assert not menu.is_stuck()
    _wait(clock, menu, 60)
    assert not menu.is_stuck()
    _wait(clock, menu, 1)
    assert menu.is_stuck()
    assert menu.seconds() == 61


def test_the_time_that_the_computer_slept_does_not_count(clock):
    menu = main_menu.MainMenuWatch(lambda: [FRONTEND])
    _wait(clock, menu, 5)
    clock[0] += 3600
    assert not menu.is_stuck()
    _wait(clock, menu, 57)
    assert menu.is_stuck()


def test_a_shorter_wait_still_gives_more_time_to_a_slow_computer(clock):
    lines = []
    menu = main_menu.MainMenuWatch(lambda: lines)
    _wait(clock, menu, 560)
    lines.append(FRONTEND)
    menu.seconds()
    _wait(clock, menu, 40)
    assert not menu.is_stuck(main_menu.SHORT_WAIT)


def test_a_slow_computer_gets_more_time(clock):
    lines = []
    menu = main_menu.MainMenuWatch(lambda: lines)
    _wait(clock, menu, 400)
    lines.append(FRONTEND)
    assert not menu.is_stuck()
    _wait(clock, menu, 199)
    assert not menu.is_stuck()
    _wait(clock, menu, 2)
    assert menu.is_stuck()


def test_a_save_that_loads_is_never_stuck_even_slowly(clock):
    lines = [FRONTEND]
    menu = main_menu.MainMenuWatch(lambda: lines)
    assert not menu.is_stuck()
    clock[0] += 12
    lines.append(LOAD_SAVE)
    _wait(clock, menu, 500)
    assert not menu.is_stuck()


def test_a_load_that_goes_back_to_the_menu_counts_from_there(clock):
    lines = [FRONTEND, LOAD_SAVE]
    menu = main_menu.MainMenuWatch(lambda: lines)
    clock[0] += 100
    assert not menu.is_stuck()
    lines.append(FRONTEND)
    assert menu.seconds() == 0
    _wait(clock, menu, 61)
    assert menu.is_stuck()


def test_a_load_given_up_does_not_make_the_computer_look_slower(clock):
    """The times are those of a launch with Steam closed (CK3 1.21.2)."""
    lines = []
    menu = main_menu.MainMenuWatch(lambda: lines)
    _wait(clock, menu, 135)
    lines.append(FRONTEND)
    assert not menu.is_stuck()
    _wait(clock, menu, 3)
    lines.append(LOAD_SAVE)
    _wait(clock, menu, 49)
    assert not menu.is_stuck()
    lines.append(FRONTEND)
    assert menu.seconds() == 0
    _wait(clock, menu, 67)
    assert not menu.is_stuck()
    _wait(clock, menu, 1)
    assert menu.is_stuck()


def test_a_log_started_again_is_read_from_its_beginning(clock):
    lines = ["startup", FRONTEND]
    menu = main_menu.MainMenuWatch(lambda: lines)
    assert menu.seconds() == 0
    lines[:] = ["startup"]
    assert menu.seconds() is None


def test_missing_items_are_read_from_error_log():
    assert main_menu.missing_items(MISSING) == {
        "Missing DLCs": ["Coronations", "Silk & Silver", "Wards & Wardens"]
    }


@pytest.mark.parametrize("end", [":!", " : !", "!", ":\t! "])
def test_the_title_ends_before_its_colon(end):
    lines = [f'Error: "warning_icon! X Missing DLCs{end}', "indent_newline:2 • Coronations!"]
    assert main_menu.missing_items(lines) == {"Missing DLCs": ["Coronations"]}


def test_missing_items_do_not_depend_on_the_language():
    lines = [MISSING[1].replace("Missing DLCs:", "DLC manquants :"), MISSING[2]]
    assert main_menu.missing_items(lines) == {"DLC manquants": ["Coronations"]}


@pytest.mark.parametrize(
    "line",
    [
        STORE_ERROR,
        "indent_newline:2 • Coronations!",
        # Seen in error.log while a game runs, for other reasons
        "warning_icon! Pú is female",
        "cannot change faith: indent_newline:0 !indent_newline:6 warning_icon! X Need one:!!",
    ],
)
def test_other_errors_list_nothing_missing(line):
    assert main_menu.missing_items([line, "indent_newline:3 • Something!"]) == {}


def test_explain_names_the_dlcs_and_steam():
    text = main_menu.explain("PK_1", 61.4, MISSING, False)
    assert text == (
        "the game stayed on its main menu for 61 s and did not load 'PK_1'. "
        "The game says 'Missing DLCs': Coronations, Silk & Silver, Wards & Wardens. "
        "Steam is not running, and the game can then start without its DLCs: "
        "start Steam, sign in, and try again."
    )


def test_explain_shortens_a_long_list():
    lines = [MISSING[1], *(f"\x15indent_newline:2 • DLC {n}\x15!" for n in range(26))]
    text = main_menu.explain("PK_1", 61, lines, True)
    assert "DLC 0, DLC 1, DLC 2, DLC 3, DLC 4 and 21 more." in text


@pytest.mark.parametrize("steam_runs", [True, None])
def test_explain_does_not_blame_a_steam_that_runs(steam_runs):
    text = main_menu.explain("PK_1", 61, MISSING, steam_runs)
    assert "Steam is not running" not in text
    assert "Check that Steam is open" in text


def test_explain_without_a_list_of_dlcs():
    text = main_menu.explain("PK_1", 61, [STORE_ERROR], True)
    assert "could not check which DLCs you own" in text


def test_explain_says_when_the_logs_do_not_tell_why():
    text = main_menu.explain("PK_1", 61, [], True)
    assert "The logs do not say why" in text
    assert "Steam" not in text


def test_explain_does_not_take_a_closed_steam_for_the_cause():
    text = main_menu.explain("PK_1", 61, [], False)
    assert "The logs do not say why" in text
    assert "if you own the game on Steam" in text
    assert "by hand" in text
