# Keyboard Handling

Puppet King sends input to CK3 using Windows messages posted directly to the game window (`WindowMessages`), so the game can stay in the background while you continue working.

Because CK3 treats console text, shortcuts, and the console toggle key differently, three rules apply:

## 1. Console Command Text (Layout-Independent) `[T]`

Commands passed to `game.run(...)` are sent character by character with `WM_CHAR` (Unicode code points). This does not depend on your keyboard layout (AZERTY, QWERTY, QWERTZ, etc.).

## 2. Named Shortcuts (Virtual Key Codes) `[T]`

`game.shortcut(name)` reads `game/gui/shortcuts.shortcuts` and posts the key combination to the game window:

- **Letter and digit keys** use their Win32 virtual key code (`ord('A')`..`ord('Z')`, `ord('0')`..`ord('9')`), which addresses the letter rather than the physical key position. Measured in-game on AZERTY (`X`, `Z`, `q`) and on US QWERTY (`C`, `V`) `[T]`; letters that change place between layouts (`A`/`Q`, `Z`/`W`, `M`) were not measured on QWERTY `[?]`.
- **Alt combinations** use `WM_SYSKEYDOWN` / `WM_SYSKEYUP` with bit 29 set `[T]`.
- **Ctrl combinations** use `WM_KEYDOWN` / `WM_KEYUP` `[T]`.
- **Extended keys** (`PAGE_UP`, `PAGE_DOWN`, arrow keys) set bit 24 in `lParam` `[T]`.
- **Shift combinations are rejected**: CK3 ignores `Shift` when sent through posted window messages `[T]`. Calling `game.shortcut(...)` on a `shift+...` binding raises `PilotError` without sending any keystrokes.
- **Event windows**: in `game/gui/shortcuts.shortcuts` (CK3 1.21.1.1) `[V]`, dialog confirmation is bound to `confirm = "RETURN"` and `confirm_2 = "alt+c"`, event options to `event_option_1 = "shift+1"` … `event_option_13 = "shift+BACKSPACE"`, and `toggle_event_shortcuts = "alt+t"`. Because `Shift` is ignored in posted messages, `event_option_*` bindings cannot be sent in the background. On a two-option "Echoes of History" event window (`-debug_mode`, CK3 1.21.1.1) `[T]`, none of the posted keys (`alt+c`, `RETURN`, `1`, `SPACE`, `alt+t` then `1`) nor foreground `SendInput` (`1`, `Shift+1`) closed the window; foreground `Shift+1` did close a single-button letter without `-debug_mode` `[T]`. No key posted in the background is known to close an event window `[?]`.
- **Pause-menu Save Game dialog**: posting `RETURN` (`Enter`) in the background confirms the **Save Game** dialog and writes the save `[T]` (CK3 1.21.1.1).

Because letter shortcuts resolve by virtual key code and console text uses Unicode, Puppet King does **not** need a global keyboard-layout setting.

## 3. Console Toggle Key (`console_scancode`) `[T]`

Unlike command text and letter shortcuts, CK3 opens the debug console using a **physical scancode** (key position). By default Puppet King uses `console_scancode=0x29`, the key to the left of `1` (`~`/`` ` `` on US QWERTY, `²` on French AZERTY); it opened the console on both layouts `[T]`.

If your keyboard layout binds the CK3 console to a different physical key, pass its hardware scancode (in the range `0x01`..`0x7F`) to `Game.launch()`:

```python
with Game.launch("MySave_1066_09_15", output="results", console_scancode=0x2B) as game:
    game.run("observe")
```

Run `python -m puppetking doctor` to inspect your active Windows keyboard layout KLID when reporting layout issues.

## See Also

- [Documentation Index](README.md)
- [Getting Started](getting-started.md)
- [API Reference (`Game.launch`, `Game.shortcut`)](api.md#game)
- [Measured Game Facts](measured-facts.md)
