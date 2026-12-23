# Driving the Game from an AI Agent (MCP Server)

Puppet King can serve its features to an AI agent through the [Model Context Protocol](https://modelcontextprotocol.io) (MCP): launch a test session, send console commands, let time pass, read the screen and the saves. It works with any MCP client that can start a local server.

The server follows the same safety rules as a script, plus limits that **you** set when you configure it. The agent can see these limits but has no tool to change them.

> Experimental. One full session was made in the real game `[T]` (22 December 2026, CK3 1.21.1.1): launch, commands, saves, comparison, closing, player files restored. Three sudden stops were also tried once each (client disconnected, server killed, everything killed at once): the player files were restored each time, but only at the next start of the server `[T]` (23 December 2026, CK3 1.21.2). After a sudden stop, start the server again before you play. Keep a copy of the saves you care about.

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

`CK3_EXE` and `CK3_USER_DIR` work as usual; set them in the client's `env` field. For the strongest separation, use [a separate copy of the game](safety.md#running-tests-on-a-separate-copy-of-the-game): set `CK3_USER_DIR` to its user directory and add `--option=-userdir=` with the **same** folder, such as `--option=-userdir=C:/ck3-test/user/`. The server refuses to start when `-userdir=` names another folder than the one it protects.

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
| `--option OPTION` | none | Extra game option, written with `=`. Repeatable. |
| `--console-scancode N` | `0x29` | Console key, see [Keyboard Handling](keyboard.md). |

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

### Large Saves

A save holds hundreds of megabytes of text and is never sent whole. An answer holds about 8,000 characters at most: deep parts are summarized (`{12 entries}`), long lists are read by page, and a block over 2 MB is described by its keys only. The first read of a save can take ten seconds or more, the next ones are faster.

## What the Agent Cannot Do

An agent can make mistakes. It can also be misled by a text it reads: a mod, an event, or a save can contain sentences written to look like instructions. Puppet King cannot recognize such a text, so the protection does not depend on the agent behaving well:

- **No code, no system command, no file path.** No tool takes one. Saves are designated by a name from `list_saves`, and only those you allowed are visible.
- **Console commands come from a short list**: `AI.Enabled`, `effect`, `event`, `observe`, `play`, `run`, and `trigger`. `run` only accepts a file name directly inside the `run` folder of your CK3 user directory; no tool lets the agent write there.
- **Commands that save, load, or quit stay refused**, even with `--allow-command`: typed by hand, `save <name>` could overwrite one of your saves. Dedicated tools do the same work safely.
- **Files are written only in the output folder**, apart from what the game itself writes and the guardian restores, and the `dlc_load.json` used to enable mods, restored too, and a temporary `run/puppetking_date_<token>.txt`, deleted once answered.
- **A game you are playing is never touched.** If CK3 is already running, the launch is refused.
- **Limits on days, saves, and time** are checked by the server, not left to the agent.
- **No network port.** The server only talks to the client that started it, through standard input and output.

Text from the game is returned under `game_text`, without invisible characters and with your personal folders hidden, and the client is told to treat it as data.

What remains up to you:

- What the agent reads (saves, screen text, screenshots) is sent to your AI provider by your client. Do not allow a save you would not share.
- An `effect` can change anything in the loaded test game. This stays in the test session, but choose a throwaway save.
- Most clients can ask you before each tool call. Keep this on for `run_command` and `launch_game` if you want to follow what happens.

`agent_log.jsonl` in the output folder lists every call with its arguments and outcome, and each session folder holds the usual `pilot_log.txt`.

## If Something Stops Suddenly

This is how your files are restored in each case. The third, fourth and fifth cases were tried once each in the real game, during an advance `[T]` (23 December 2026, CK3 1.21.2): each time, the files were restored by the next start of the server, as in the last row. A restore without a new start was only seen with a simulated game. A crash of the game was only tried with a simulated game, and a computer that stops was not tried `[?]`:

| What happens | What restores your files |
|---|---|
| The agent calls `close_game`, stays silent, or reaches the time limit | The server closes the game. |
| The game crashes | The server notices within seconds and restores. |
| The client disconnects | The server closes the game, then exits. |
| The client kills the server | A small separate process, started with each session, closes the game and restores. |
| Everything is killed at once, or the computer stops | The next start of the server restores, **if** no save or settings file has changed since. |

In the last case, if you have played in the meantime, nothing is touched, because restoring would undo your game. New launches are refused until you follow [Recovery After a Crash](safety.md#recovery-after-a-crash-or-interrupted-script); the backup is in `<output>/<session>/_guardian_backup`.

Some clients on Windows stop a server together with every process it started, a few seconds after disconnecting. This is the last case of the table, so ask the agent to call `close_game` when it is done.

## Protocol Versions

The server uses version 2 of the official SDK, which supports the `2026-07-28` revision of the protocol as well as the earlier ones, so older clients work too.

## See Also

- [Documentation Index](README.md)
- [Save Safety and Crash Recovery](safety.md)
- [Reading and Checking Saves](saves.md)
- [Measured Game Facts](measured-facts.md)
