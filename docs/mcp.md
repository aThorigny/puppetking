# Driving the Game from an AI Agent (MCP Server)

Puppet King can serve its features to an AI agent through the [Model Context Protocol](https://modelcontextprotocol.io) (MCP): launch a test session, send console commands, let time pass, read the screen and the saves. It works with any MCP client that can start a local server.

The server follows the same safety rules as a script, plus limits that **you** set when you configure it. The agent can see these limits but has no tool to change them.

> Experimental. One full session was made in the real game `[T]` (22 December 2026, CK3 1.21.1.1): launch, commands, saves, comparison, closing, player files restored. Three sudden stops were also tried in the game, once each (client closed, client killed, server killed): the game was closed and the player files were back within 5 s `[T]` (24 December 2026, CK3 1.21.2), with one client, the one of the official Python SDK. After a sudden stop, look at `pilot_log.txt` in the session folder before you play, and keep a copy of the saves you care about.

## Install

```bash
pip install "puppetking[mcp,screen]"
```

The `mcp` extra installs the [official Python SDK](https://github.com/modelcontextprotocol/python-sdk) (version 2). The `screen` extra is only needed to read the screen. The core of Puppet King still has no required dependency.

## Configure Your Client

Your client starts the server itself; you only give it the command. Two options are required:

- `--save`: a save the agent may start from (name without `.ck3`). Use a throwaway, non-Ironman save, never your campaign. Repeat the option for several saves, or use a pattern such as `PK_*`.
- `--output`: the folder where sessions, collected saves, and logs are written.

Use full paths: a client does not start the server from your current folder, and may not find `python`. This command prints the full path to use:

```bash
python -c "import sys; print(sys.executable)"
```

Most clients read a JSON file with this content; your client's documentation says where the file goes, and some clients name the top-level key `servers` instead of `mcpServers`:

```json
{
  "mcpServers": {
    "puppetking": {
      "command": "C:/Path/To/python.exe",
      "args": [
        "-m", "puppetking", "mcp",
        "--save", "PK_*",
        "--output", "C:/ck3-agent/output"
      ]
    }
  }
}
```

Clients that add servers from a terminal take the same command: `C:/Path/To/python.exe -m puppetking mcp --save "PK_*" --output C:/ck3-agent/output`.

`CK3_EXE` works as usual; set it in the client's `env` field. For the strongest separation, use [a separate copy of the game](safety.md#running-tests-on-a-separate-copy-of-the-game) and give its user folder with `--user-dir`, such as `--user-dir C:/ck3-test/user`. The server refuses to start when the game would use another folder than the one it protects.

Then ask, for example: *"Launch PK_Test_1066_09_15, note the player's gold, run `effect add_gold = 100`, save, and check that the gold went up by 100. Then close the game."*

## Options

| Option | Default | Effect |
|---|---|---|
| `--save NAME` | *(required)* | Starting save the agent may launch and read. Repeatable, patterns accepted. |
| `--output FOLDER` | *(required)* | Folder for the sessions. Cannot be inside `save games`. |
| `--mod mod/NAME.mod` | none | Mod the agent may enable. Repeatable. All of them are enabled unless the agent asks for fewer. |
| `--allow-command WORD` | none | Console command to allow besides the default ones. Repeatable. |
| `--mouse POLICY` | `keyboard_only` | `shared` or `autonomous` lends the mouse, which adds the `reload_save` tool. |
| `--max-days N` | `365` | In-game days for one call. |
| `--max-saves N` | `20` | Saves written per session (a save can weigh more than 300 MB). |
| `--max-minutes N` | `120` | The game is closed after this time. |
| `--idle-minutes N` | `15` | The game is closed when the agent has been silent for this time. |
| `--call-seconds N` | `40` | Longest wait of one tool call. Keep it below your client's own limit. |
| `--wait MINUTES` | `60` | How long `launch_game` waits while another program or you use the game; `0` refuses at once. |
| `--option OPTION` | none | Extra game option, written with `=`. Repeatable. |
| `--user-dir FOLDER` | the one in Documents | Existing CK3 user folder for the game and for Puppet King. |
| `--console-scancode CODE` | `0x29` | Console key, see [Keyboard Handling](keyboard.md). |

## Tools

| Tool | What it does |
|---|---|
| `get_status` | Session, operation in progress, last session, limits. |
| `list_saves` | Allowed starting saves (`start/<name>`) and saves collected by sessions (`<session>/<name>`). |
| `launch_game` | Back up the player files, start the game on an allowed save, wait for the map. |
| `run_command` | Send one allowed console command and return the console's reply. |
| `advance_days`, `advance_to_date` | Let time pass, then pause. |
| `wait_for_text` | Advance day by day until a text is on screen (`screen` extra). |
| `save_game` | Save into the session's folder. |
| `reload_save` | Go back to the starting save. Only with `--mouse shared` or `autonomous`. |
| `read_screen`, `take_screenshot` | Text or picture of the game window only (`screen` extra). |
| `read_game_errors` | Lines written to `error.log` since the launch, filtered and by page. |
| `read_save_summary`, `read_character`, `read_save`, `compare_saves` | Read the header, a character, any part of a save, or what changed between two saves. |
| `check_operation`, `cancel_operation` | Wait for a long operation, or stop it. |
| `close_game` | Close the game and restore the player files. |

### Long Operations

Loading the game or advancing a year takes minutes, while many clients give up on a call after about one minute. A tool therefore answers after `--call-seconds` at most. If the work is not finished, the answer says `"state": "running"` and the agent calls `check_operation` until it is. Clients that support it also receive progress messages.

Only one operation runs at a time. `cancel_operation`, or stopping the call in your client, ends the wait and leaves the game open; days already ordered may still pass. Stopping a launch closes the game and restores your files. `close_game` always works, even during an operation.

### When the Game Is in Use

The game is [shared between the programs of the computer](queue.md), and several agents can each have their own server. `launch_game` then waits for its turn, and its answer says why:

```json
{
  "state": "running",
  "operation": "op-1",
  "what": "launch PK_Test_1066_09_15",
  "seconds": 41,
  "next": "nothing is launched yet: call check_operation to keep waiting, or cancel_operation to give up",
  "waiting_for_the_game": {
    "reason": "Crusader Kings III is in use by another program for 12 min, about 8 min left.",
    "free": false,
    "opened_by_the_player": false,
    "playing": {"id": 1, "seconds": 720, "seconds_left": 480, "left_by_a_stopped_program": false},
    "reserved_by_the_player": null,
    "waiting": [{"id": 2, "seconds": 41, "seconds_left": null}],
    "ahead_of_you": 1,
    "seconds_to_wait": 480
  }
}
```

The agent does not see the names of the other scripts and saves. It keeps its place as long as it calls `check_operation`; after `--idle-minutes` without a call, it leaves the queue. After `--wait` minutes, the launch fails and nothing was changed. During the two minutes after your own game, `free` stays `false`, and `seconds_to_wait` is what is left of them. While an agent plays, `programs_waiting` in `get_status` tells it that others are waiting.

Tried once in the real game, on one laptop, with a client written for the test and a player imitated by a script (24 December 2026, CK3 1.21.2) `[T]`: the client was told why it waited, first for a script and then for the player's game, without the names of the scripts. It then launched, closed, and got the player files restored. An AI model did not take part `[?]`.

### Large Saves

A save holds hundreds of megabytes of text and is never sent whole. An answer holds about 8,000 characters at most: deep parts are summarized (`{12 entries}`), long lists are read by page, and a block over 2 MB is described by its keys only. The first read of a save can take ten seconds or more, the next ones are faster.

## What the Agent Cannot Do

An agent can make mistakes. It can also be misled by a text it reads: a mod, an event, or a save can contain sentences written to look like instructions. Puppet King cannot recognize such a text, so the protection does not depend on the agent behaving well:

- **No code, no system command, no file path.** No tool takes one. Saves are designated by a name from `list_saves`, and only those you allowed are visible.
- **Console commands come from a short list**: `AI.Enabled`, `effect`, `event`, `observe`, `play`, `run`, and `trigger`. `run` only accepts a file name directly inside the `run` folder of your CK3 user directory; no tool lets the agent write there.
- **Commands that save, load, or quit stay refused**, even with `--allow-command`: typed by hand, `save <name>` could overwrite one of your saves. Dedicated tools do the same work safely.
- **Files are written only in the output folder**, apart from what the game itself writes and the guardian restores, and the `dlc_load.json` used to enable mods, restored too, a temporary `run/puppetking_date_<token>.txt`, deleted once answered, and a small record of the session in `%LOCALAPPDATA%\puppetking\sessions` (see [Files Left by an Earlier Run](safety.md#files-left-by-an-earlier-run)).
- **A game you are playing is never touched.** If CK3 is already running, the launch waits until two minutes after you quit it, or is refused after `--wait`.
- **Limits on days, saves, and time** are checked by the server, not left to the agent.
- **No network port.** The server only talks to the client that started it, through standard input and output.

Text from the game is returned under `game_text`, without invisible characters and with your personal folders hidden, and the client is told to treat it as data.

What remains up to you:

- What the agent reads (saves, screen text, screenshots) is sent to your AI provider by your client. Do not allow a save you would not share.
- An `effect` can change anything in the loaded test game. This stays in the test session, but choose a throwaway save.
- Most clients can ask you before each tool call. Keep this on for `run_command` and `launch_game` if you want to follow what happens.

`agent_log.jsonl` in the output folder lists every call with its arguments and outcome, and each session folder holds the usual `pilot_log.txt`.

## If Something Stops Suddenly

This is how your files are restored in each case:

| What happens | What restores your files |
|---|---|
| The agent calls `close_game`, stays silent, or reaches the time limit | The server closes the game. |
| The game crashes | The server notices within seconds and restores. |
| The client disconnects | The server closes the game, then exits. If the client does not give it enough time, the keeper goes on. |
| The client or the server is killed | The keeper closes the game and restores. |
| You are playing your own game when the session ends, or a save or settings file was changed more than 2 minutes after the game of the session ended | Nobody, on purpose: see below. |
| Everything is killed at once, the keeper too, or the computer stops | The next start of the server restores, **if** no save or settings file has changed since, and no save was added, renamed, or deleted. |

The *keeper* is a small invisible process, started with each session. It closes only the game of its own session, restores nothing while another CK3 is running (or when Windows does not say whether one is), and ends with the session. Windows can still list the game for a while after its end: the keeper waits up to 30 seconds for it. It writes in the `pilot_log.txt` of the session folder when it starts to watch and when it ends. While it is restoring, a new launch is refused with "try again in a moment".

In the last two cases of the table, if you have played in the meantime, nothing is touched, because restoring would undo your game. The server does not try again when you quit: your new saves stay where they are. If the server or the keeper found this out, `pilot_log.txt` in the session folder gives the command to run: close CK3, stop the program that uses the server, then run it. It first only shows what it would do. New launches are refused until you follow [Recovery After a Crash](safety.md#recovery-after-a-crash-or-interrupted-script); the backup is in `<output>/<session>/_guardian_backup`.

A backup can also be kept although all your files were put back, because something else had changed, such as a save deleted during the session. It prevents no launch, and you can delete it. A launch is refused too when another run on the same CK3 user folder, with another output folder, still has files to put back: see [Files Left by an Earlier Run](safety.md#files-left-by-an-earlier-run).

### How the Keeper Outlives the Client

On Windows, some clients put the server in a *job*: a group of processes that Windows stops together when the client ends, or about 2 seconds after it disconnects. The client of the official Python SDK does this (see [Measured Game Facts](measured-facts.md)). A keeper inside that group would stop before it could restore anything. So:

1. The keeper first asks Windows to leave the group.
2. If that is not allowed, Puppet King asks Windows itself to start the keeper, through Windows Management Instrumentation (WMI), with a short PowerShell command. The keeper then belongs to none of the groups of the client. This needs no administrator rights and installs nothing.
3. If this is not possible either, the keeper stays in the group. The answer to `launch_game` then has a `warning`, and `pilot_log.txt` says it too: after a sudden stop, your files come back only at the next start of the server. Start it again before you play.

On some computers, every process is in a group made by Windows itself, which is harmless. Windows does not tell which group is which, so Puppet King looks for a proof instead: a process started through WMI has a parent in another Windows session than the server, and a group never spans two sessions. Without that proof, for example when the client itself runs as a Windows service, you get the `warning` although your files may well come back at once.

Some security programs watch or block processes started through WMI. If yours does, you get the third case: nothing else changes.

What was measured `[T]`: the ways out of the group, without the game; then, in the real game, the client closed, the client killed, and the server killed, once each (see [Measured Game Facts](measured-facts.md)). Not measured `[?]`: other clients, and everything killed at once since the keeper was changed. A crash of the game was only tried with a simulated game, and a computer that stops was not tried.

## Protocol Versions

The server uses version 2 of the official SDK, which supports the `2026-07-28` revision of the protocol as well as the earlier ones, so older clients work too.

## See Also

- [Documentation Index](README.md)
- [Save Safety and Crash Recovery](safety.md)
- [Reading and Checking Saves](saves.md)
- [Measured Game Facts](measured-facts.md)
