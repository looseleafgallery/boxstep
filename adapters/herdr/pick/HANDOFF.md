# herdr agent picker handoff

Updated 2026-12-01T20:15Z.

## State

- Merged and in use. alt+f opens the `signal426.pick` popup: every agent pane by its Claude session
  name (`--name` or `/rename`), else its terminal title, with status, workspace, tab and folder.
  fzf filters, the preview shows the agent's recent screen, enter focuses it, esc closes.
- Names resolve because herdr's Claude hook records each pane's session id; without it the picker
  falls back to titles. `check.sh` checks the plugin link.

## Installed

- Not installed from this repo yet: the live plugin still points at the copy this was moved from.
  `install.sh` links it from `adapters/herdr/pick`.

## Tested

- Rows built from live `agent list`: one per agent, names resolve.
- `fzf --filter` picks the right row and the id comes back from column 1.
- 2026-11-04 on herdr 0.9.5: rows lead with pane ids, which `agent focus` and `agent read`
  need; terminal ids are rejected. The operator confirmed enter jumps to the chosen agent.
- Preview command returns screen text.
- herdr lists no popup panes in `pane list` or `api snapshot`, and keeps no log for them, so the
  popup can't be read from outside. To debug it, have the script write to a file under
  `~/.cache` and ask the operator to press the key.

## Waiting on the operator

- Nothing.
