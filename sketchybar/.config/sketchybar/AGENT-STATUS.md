# Codex, Pi, and Antigravity agent indicators

`agent_status.py` displays Codex, Pi, and Antigravity (`agy`) status from all
sessions on the local Rex server. The counts appear alongside the AI usage bars.

| Indicator | Rex state |
| --- | --- |
| Amber `◌ Working: N` (`#E0AF68`) | `working` |
| Pink/red `? Input: N` (`#F7768E`) | `blocked` |
| Cyan `✓ Done: N` (`#7DCFFF`) | `done` |
| Pink/red `! Error: N` (`#F7768E`) | `error` |
| Hidden | `idle` or no matching records |

Hover an indicator to see the agents' titles.
Rex determines when a completion is considered seen. The popup reads the current
status without changing focus or completion state.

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
