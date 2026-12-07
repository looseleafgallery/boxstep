# herdr agent picker handoff

Updated 2026-12-05T07:44Z.

## State

- `boxstep ui` (`core/ui.py`, plugin `boxstep.ui` in `adapters/herdr/ui/`) shows the same rows
  and goes to a pane. It is meant to take this picker's place once the operator has used it; the
  picker is unchanged until then. In the view `l` opens the selected agent's own view, where `l` again shows its recent screen.

- alt+f opens the `boxstep.pick` popup: every agent pane by its instance handle (`dev`,
  `dev.2`) when boxstep has indexed its session, else its terminal title, with its waiting count,
  status, workspace, tab and folder.
  fzf filters, the preview shows the agent's recent screen, enter focuses it, esc closes.
- 2026-12-05: rows come from `boxstep agents --json`, run from this checkout by path. The picker
  no longer reads `cards.json` or transcripts. Handles appear once the index hook is registered;
  until then every row is a title.
- Time to build the rows, picker run with a stand-in `fzf`, two agents in one workspace, five runs
  each: 0.06 to 0.07 s before the change (first run 0.21 s), 0.06 s after.
- `check.sh` checks the plugin link.

## Installed

- `install.sh` links it from `adapters/herdr/pick`.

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
