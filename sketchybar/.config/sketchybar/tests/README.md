# SketchyBar tests

Run commands from the `sketchybar` dotfiles directory. Both suites use Python's
standard `unittest` runner and `test_*.py` filenames.

## Unit tests

`unit/` tests plugin logic with fixtures and mocks. These are the fast default:

```sh
python3 -B -m unittest discover -s .config/sketchybar/tests/unit -v
```

## Integration tests

`integration/` tests real processes, local sockets/HTTP, signals, reloads, and
shutdown against isolated fixtures and fake bars. They use no real API credentials
and do not modify the running bar. Local socket access is required. These tests
take longer than the unit suite.

```sh
python3 -B -m unittest discover -s .config/sketchybar/tests/integration -v
```

Run just the Open Sunsama integration test:

```sh
python3 -B -m unittest discover -s .config/sketchybar/tests/integration -p test_sunsama_timer.py -v
```

To run both suites, discover from their shared parent:

```sh
python3 -B -m unittest discover -s .config/sketchybar/tests -v
```
