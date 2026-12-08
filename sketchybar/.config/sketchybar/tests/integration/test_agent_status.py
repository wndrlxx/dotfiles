"""Exercise the status observer with isolated Rex and SketchyBar fixtures."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest


def wait_for(predicate, message):
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        try:
            if predicate():
                return
        except (OSError, ValueError, KeyError, IndexError):
            pass
        time.sleep(.05)
    raise AssertionError(message)


def check():
    with tempfile.TemporaryDirectory(prefix="agent-status-check-", dir="/tmp") as directory:
        root = Path(directory)
        fakebar = root / "bar"
        fakebar.write_text(f"#!{sys.executable}\n" + '''import json,sys
from pathlib import Path
with Path(__file__).with_name("calls.jsonl").open("a") as f:
    f.write(json.dumps(sys.argv[1:])+"\\n")
''')
        fakebar.chmod(0o700)
        rex_snapshot = root / "rex-snapshot.json"
        fakerex = root / "rex"
        fakerex.write_text(f"#!{sys.executable}\n" + '''import sys,time
from pathlib import Path
assert sys.argv[1:5] == ["--autostart=false", "--timeout", "3s", "do"]
assert sys.argv[6:8] == ["--all", "--fail-fast"]
path = Path(__file__).with_name("rex-snapshot.json")
previous = None
while path.exists():
    try:
        snapshot = path.read_text()
    except FileNotFoundError:
        break
    if snapshot != previous:
        print(snapshot, flush=True)
        previous = snapshot
    if "snapshot=true" in sys.argv:
        break
    time.sleep(.025)
''')
        fakerex.chmod(0o700)

        def update_rex(state=None, kind="codex"):
            temporary = rex_snapshot.with_suffix(".tmp")
            agents = {"rex:1": {"pane_id": "rex:1", "agent_status": state, "agent": kind,
                                "name": "Isolated Rex agent", "source": "Rex"}} if state else {}
            temporary.write_text(json.dumps(agents))
            temporary.replace(rex_snapshot)

        update_rex()
        bar = subprocess.Popen(["/bin/sleep", "120"])
        script = Path(__file__).resolve().parents[2] / "plugins/agent_status.py"
        command = [sys.executable, "-B", str(script), "--watch", "--bar-pid", str(bar.pid),
                   "--cache-dir", str(root / "cache"), "--sketchybar", str(fakebar),
                   "--rex", str(fakerex)]
        observer = subprocess.Popen(command)

        def calls():
            return [json.loads(line) for line in (root / "calls.jsonl").read_text().splitlines()]

        def visible(state):
            last = calls()[-1]
            return all(
                last[last.index(name) + 1:last.index(name) + 3] == ["icon.drawing=on", "label.drawing=on"]
                for name in (f"agent_state.{state}", f"agent_state.{state}.notch")
            )

        try:
            wait_for(lambda: len(calls()) > 0, "Initial idle render missing")
            assert not any(visible(state) for state in ("working", "waiting", "done", "error"))
            update_rex("working", "codex")
            wait_for(lambda: "label=Working: 1" in calls()[-1], "Rex Working count missing")
            assert "label=Isolated Rex agent" in calls()[-1]
            for state, kind, label in (("blocked", "pi", "Input"), ("done", "antigravity", "Done"), ("error", "pi", "Error")):
                update_rex(state, kind)
                wait_for(lambda: f"label={label}: 1" in calls()[-1], f"Rex {label} missing")
            update_rex("idle")
            wait_for(lambda: not visible("error"), "Idle Rex agent still visible")
            update_rex("blocked")
            wait_for(lambda: visible("waiting"), "Rex Input missing before clear")
            update_rex()
            wait_for(lambda: not visible("waiting"), "Removed Rex status still visible")
            update_rex("blocked")
            wait_for(lambda: visible("waiting"), "Updated Rex Input missing")
            rex_snapshot.unlink()
            wait_for(lambda: not visible("waiting"), "Rex Input survived disconnect")
            update_rex("done")
            wait_for(lambda: visible("done"), "Rex did not repopulate after reconnect")
            status = subprocess.check_output([sys.executable, "-B", str(script), "--status",
                                              "--rex", str(fakerex)], timeout=8)
            assert json.loads(status) == {"working": 0, "waiting": 0, "done": 1, "error": 0}
            before = len(calls())
            subprocess.run(command, check=True, timeout=5)
            wait_for(lambda: len(calls()) > before, "Reload not rendered")
            owner = json.loads((root / "cache/watcher.json").read_text())
            assert owner["pid"] == observer.pid, "Duplicate observer on reload"
            owner["version"] = [0, 0]
            (root / "cache/watcher.json").write_text(json.dumps(owner))
            replacement = subprocess.Popen(command)
            try:
                wait_for(lambda: json.loads((root / "cache/watcher.json").read_text())["pid"] == replacement.pid,
                         "Source change did not replace the observer")
                observer.wait(timeout=5)
                assert observer.returncode == 0
                observer = replacement
            except BaseException:
                if replacement.poll() is None:
                    replacement.terminate()
                    replacement.wait(timeout=5)
                raise
            bar.terminate()
            bar.wait(timeout=5)
            observer.wait(timeout=5)
            assert observer.returncode == 0
            print("PASS: Rex working, waiting, done, error, idle, disconnect/reconnect, reload singleton, bar exit")
        finally:
            for process in (bar, observer):
                if process.poll() is None:
                    process.terminate()
                    process.wait(timeout=5)


class AgentStatusIntegrationTests(unittest.TestCase):
    def test_rex_status_observer_lifecycle(self):
        check()


if __name__ == "__main__":
    unittest.main()
