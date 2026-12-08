# Codex, Pi, and Antigravity agent indicators

`agent_status.py` displays Codex, Pi, and Antigravity (`agy`) status from all
sessions on the local Rex server. On non-notched displays the counts appear
alongside the AI usage bars; on notched displays they appear just right of the
notch before the task timer.

| Indicator | Rex state |
| --- | --- |
| Amber `◌ Working: N` (`#E0AF68`) | `working` |
| Pink/red `? Input: N` (`#F7768E`) | `blocked` |
| Cyan `✓ Done: N` (`#7DCFFF`) | `done` |
| Pink/red `! Error: N` (`#F7768E`) | `error` |
| Hidden | `idle` or no matching records |

Hover an indicator (or click it to toggle) to see each agent's Rex session,
working directory, optional task title, and tool (e.g. `build · sketchybar (agy)`
or `build · dotfiles — Fix popup (codex)`). Generic pane labels like `shell` are
ignored. Hovering reads the current status without changing focus or completion
state; clicking a row in the popup focuses that Rex session, window, and pane
and brings Rex to the front. Enable **Rex → Settings → General → Remote Control**
so clicking a row can switch sessions and windows in Rex.app.

A Rex CLI subprocess reads program status records and follows status and
topology events. Rex counts records reported as `codex`, `pi`, or `antigravity`
via OSC 7501. A disconnect clears all rows and retries the connection after five
seconds.

The watcher looks for `rex` on its PATH, then in the Rex and Rex Beta bundles
under `/Applications`. Set `SKETCHYBAR_REX_BIN` to override the executable or
set it to an empty string to disable Rex. The CLI connects with server autostart
disabled.

Config reloads reuse the running watcher, and it exits with SketchyBar.

Inspect the current counts without changing the bar.

```sh
python3 -B ~/.config/sketchybar/plugins/agent_status.py --status
```

Run the tests from the sketchybar dotfiles directory.

```sh
python3 -B -m unittest discover -s .config/sketchybar/tests/unit
python3 -B .config/sketchybar/tests/integration/test_agent_status.py
```

The integration tests use a fake Rex executable and bar. They cover status
transitions, disconnects and reconnects, reload deduplication, and bar exit.
