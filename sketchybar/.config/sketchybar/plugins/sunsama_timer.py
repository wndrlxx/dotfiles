#!/usr/bin/env python3
"""Read Open Sunsama's active task timer and render it in SketchyBar."""

import argparse
import fcntl
import html
import json
import math
import os
import re
import queue
import shlex
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path
from urllib.request import HTTPRedirectHandler, Request, build_opener

sys.dont_write_bytecode = True

ENDPOINT = "https://sunsama-api.andlee.dev/tasks/timer/active"
KEYCHAIN_SERVICE = "sketchybar-open-sunsama"
APP_URL = "https://sunsama.andlee.dev"
POLL_INTERVAL = 5
STALE_AFTER = 15
CONTROLLER_RECHECK_DELAY = 0.5
READ_ERRORS = (OSError, ValueError, TypeError, OverflowError, subprocess.SubprocessError)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Never forward the API key to another origin via an HTTP redirect.
        return None


def api_key(timeout=5):
    key = os.environ.get("OPEN_SUNSAMA_API_KEY", "").strip()
    if key:
        return key
    result = subprocess.run(
        ["/usr/bin/security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-w"],
        capture_output=True, text=True, timeout=timeout,
    )
    if result.returncode or not result.stdout.strip():
        raise ValueError("Missing API key")
    return result.stdout.strip()


def snapshot(payload):
    if not isinstance(payload, dict) or payload.get("success") is not True or "data" not in payload:
        raise ValueError("Invalid API response")
    task = payload["data"]
    if task is None:
        return {}
    if not isinstance(task, dict):
        raise ValueError("Invalid task")
    started = task.get("timerStartedAt")
    if started is None or task.get("completedAt"):
        return {}
    if not isinstance(started, str):
        raise ValueError("Invalid timer timestamp")
    parsed = datetime.fromisoformat(started.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("Timer timestamp requires a timezone")
    seconds = task.get("timerAccumulatedSeconds")
    if type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds < 0:
        raise ValueError("Invalid accumulated seconds")
    title = task.get("title") or "Open Sunsama"
    if not isinstance(title, str):
        raise ValueError("Invalid title")
    title = " ".join(html.unescape(re.sub(r"<[^>]*>", "", title)).split()) or "Open Sunsama"
    return {"title": title[:37] + "…" if len(title) > 38 else title,
            "timer": {"active": True, "type": "stopwatch", "last_start_time": started,
                      "time_accumulated": int(seconds)}}


def current_snapshot(keychain_timeout=5):
    request = Request(ENDPOINT, headers={"X-API-Key": api_key(timeout=keychain_timeout), "Accept": "application/json"})
    with build_opener(NoRedirect()).open(request, timeout=3) as response:
        payload = json.load(response)
    return snapshot(payload)


_read_failed = False


def read_snapshot(keychain_timeout=5):
    global _read_failed
    try:
        state = current_snapshot(keychain_timeout)
        _read_failed = False
        return state
    except READ_ERRORS:
        if not _read_failed:
            print("Open Sunsama timer: unable to read active timer", file=sys.stderr)
            _read_failed = True
        return {}


def cache_directory(provider="sunsama"):
    cache_dir = Path(tempfile.gettempdir()) / f"sketchybar-{provider}-{os.getuid()}"
    cache_dir.mkdir(mode=0o700, exist_ok=True)
    info = cache_dir.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("Unsafe cache directory")
    return cache_dir


def display(state, now=None):
    timer = state.get("timer")
    if not timer or timer.get("active") is not True:
        return {"running": False}
    now = time.time() if now is None else now
    started = timer.get("last_start_time")
    if not isinstance(started, str):
        raise ValueError("Missing timer start time")
    started_at = datetime.fromisoformat(started.replace("Z", "+00:00")).timestamp()
    elapsed = max(0, math.floor(now - started_at))
    seconds = max(0, int(timer.get("time_accumulated", 0)) + elapsed)
    icon = "⏱"
    tick = {"running": True, "seconds": seconds, "direction": 1, "symbol": icon,
            "reference_time": started_at + elapsed, "sampled_at": now}
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    clock = f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes:02d}:{seconds:02d}"
    return {"running": True, "icon": icon, "label": f"{clock} {state['title']}", "tick": tick}


def update_bar(result, click_script=""):
    if result["running"]:
        clock, label = result["label"].split(" ", 1)
        icon, click = f"{result['icon']} {clock}", click_script
        style = ["icon.color=0xfffbbf24", "icon.font=Hack Nerd Font:Bold:12.0",
                 "icon.background.drawing=on", "icon.background.color=0x2efbbf24",
                 "icon.background.height=20", "icon.background.corner_radius=6",
                 "icon.padding_left=7", "icon.padding_right=7"]
    else:
        icon, label, click = "", "", ""
        style = ["icon.color=0xffffffff", "icon.font=Hack Nerd Font:12.0",
                 "icon.background.drawing=off", "icon.padding_left=0", "icon.padding_right=0"]
    # clock_layout.sh owns drawing and display associations for both timer slots.
    # Non-notched displays move the clock/date right only while a timer runs.
    command = ["sketchybar"]
    for name in ("timer", "timer.notch"):
        gap = 7 if result["running"] else 0
        label_color = "0xfff5deb3" if result["running"] else "0xffffffff"
        command += ["--set", name, f"icon={icon}", f"label={label}", f"click_script={click}",
                    f"label.color={label_color}", f"label.padding_left={gap}",
                    f"icon.drawing={'on' if result['running'] else 'off'}",
                    f"label.drawing={'on' if result['running'] else 'off'}",
                    "padding_left=0", *style]
    for name in ("clock", "date", "clock.notch", "date.notch"):
        position = "q" if name.endswith(".notch") else ("right" if result["running"] else "center")
        padding = 0
        label_left = 7 if name.endswith(".notch") else 0
        label_right = 0 if name.endswith(".notch") or (name == "date" and not result["running"]) else 4
        command += ["--set", name, f"position={position}", f"padding_left={padding}",
                    f"label.padding_left={label_left}", f"label.padding_right={label_right}"]
    subprocess.run(command, check=True)


def render(result):
    url = os.environ.get("OPEN_SUNSAMA_APP_URL", APP_URL)
    update_bar(result, click_script="open " + shlex.quote(url))


def alive(pid):
    if type(pid) is not int or pid <= 1:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def read_owner(directory):
    try:
        owner = json.loads((directory / "watcher.json").read_text())
        return owner if isinstance(owner, dict) else {}
    except (OSError, ValueError):
        return {}


def notify(directory, signum):
    """Only signal an owner while its lifetime lock is still held."""
    fd = os.open(directory / "watcher.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return False
        except BlockingIOError:
            pid = read_owner(directory).get("pid")
            if alive(pid):
                try:
                    os.kill(pid, signum)
                    return True
                except ProcessLookupError:
                    return False
            return False


class TimerWatcher:
    def __init__(self, bar_pid):
        self.bar_pid = bar_pid
        self.stopped = threading.Event()
        self.refresh = threading.Event()
        self.wake = threading.Event()
        self.redraw = threading.Event()
        self.results = queue.Queue()

    def request_refresh(self, *_):
        self.redraw.set()
        self.refresh.set()
        self.wake.set()

    def stop(self, *_):
        self.stopped.set()
        self.refresh.set()
        self.wake.set()

    def controller_active(self):
        try:
            result = subprocess.run(["sketchybar", "--query", "sunsama_timer"],
                                    check=True, capture_output=True, text=True, timeout=5)
            if not result.stdout.strip():
                # Empty IPC output indicates a transient stall rather than item removal.
                return True
            script = json.loads(result.stdout)["scripting"]["script"]
            if not isinstance(script, str):
                return False
            controller = Path(__file__).resolve()
            return any(Path(argument).resolve() == controller for argument in shlex.split(script)[1:])
        except (OSError, subprocess.TimeoutExpired):
            # Transient IPC/process stalls (e.g. wake from sleep) should not stop the watcher.
            return True
        except (ValueError, KeyError, TypeError, subprocess.CalledProcessError):
            return False

    def poll(self):
        while not self.stopped.is_set():
            self.refresh.clear()
            # Older configs have no --stop hook. Stop when they replace this item,
            # but recheck once so a concurrent reload doesn't look like removal.
            if not self.controller_active():
                self.stopped.wait(CONTROLLER_RECHECK_DELAY)
                if self.stopped.is_set() or not self.controller_active():
                    self.stop()
                    return
            started = time.monotonic()
            state = read_snapshot()
            self.results.put((state, time.monotonic()))
            self.wake.set()
            # Keep the normal request cadence independent of API latency.
            self.refresh.wait(max(0, POLL_INTERVAL - (time.monotonic() - started)))

    def run(self):
        worker = threading.Thread(target=self.poll, name="sunsama-api", daemon=True)
        worker.start()
        state, sampled_at, last_visible = {}, 0, None
        try:
            while not self.stopped.is_set() and alive(self.bar_pid):
                self.wake.clear()
                while True:
                    try:
                        state, sampled_at = self.results.get_nowait()
                    except queue.Empty:
                        break
                result = display(state) if time.monotonic() - sampled_at < STALE_AFTER else {"running": False}
                visible = (result["running"], result.get("icon"), result.get("label"))
                redraw = self.redraw.is_set()
                self.redraw.clear()
                if visible != last_visible or redraw:
                    try:
                        render(result)
                        last_visible = visible
                    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
                        # A reload may temporarily remove the display items.
                        last_visible = None
                delay = 1
                if result["running"]:
                    # Align ticks to the original start time, including fractions.
                    age = max(0, time.time() - result["tick"]["reference_time"])
                    delay = max(0.01, 1 - age % 1)
                self.wake.wait(delay)
        finally:
            self.stop()
            if last_visible and last_visible[0] and alive(self.bar_pid):
                try:
                    render({"running": False})
                except (OSError, ValueError, KeyError, subprocess.SubprocessError):
                    pass


def watch(directory, bar_pid):
    if not alive(bar_pid):
        return
    fd = os.open(directory / "watcher.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as lock:
        # Reuse an unchanged watcher, or replace one after a source/service change.
        version = [Path(__file__).stat().st_mtime_ns]
        deadline = time.monotonic() + 3
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                owner = read_owner(directory)
                if owner.get("bar_pid") == bar_pid and owner.get("version") == version:
                    notify(directory, signal.SIGUSR1)
                    return
                notify(directory, signal.SIGTERM)
                if time.monotonic() >= deadline:
                    raise RuntimeError("Open Sunsama timer: previous watcher did not exit")
                time.sleep(0.05)
        watcher = TimerWatcher(bar_pid)
        previous = {sig: signal.signal(sig, handler) for sig, handler in (
            (signal.SIGUSR1, watcher.request_refresh),
            (signal.SIGTERM, watcher.stop), (signal.SIGINT, watcher.stop))}
        fd, pending = tempfile.mkstemp(dir=directory)
        try:
            with os.fdopen(fd, "w") as handle:
                json.dump({"pid": os.getpid(), "bar_pid": bar_pid, "version": version}, handle)
            os.replace(pending, directory / "watcher.json")
            watcher.run()
        finally:
            if os.path.exists(pending):
                os.unlink(pending)
            (directory / "watcher.json").unlink(missing_ok=True)
            for sig, handler in previous.items():
                signal.signal(sig, handler)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--status", action="store_true", help="Print display data without changing the bar")
    modes.add_argument("--watch", action="store_true", help="Run the persistent Python timer")
    modes.add_argument("--stop", action="store_true", help="Stop the persistent timer")
    parser.add_argument("--bar-pid", type=int)
    args = parser.parse_args()
    if args.status:
        print(json.dumps(display(read_snapshot(keychain_timeout=30)), ensure_ascii=False))
        return
    directory = cache_directory("sunsama")
    if args.watch:
        if args.bar_pid is None:
            parser.error("--watch requires --bar-pid")
        watch(directory, args.bar_pid)
    else:
        notified = notify(directory, signal.SIGTERM if args.stop else signal.SIGUSR1)
        if not args.stop and not notified and args.bar_pid is not None and alive(args.bar_pid):
            subprocess.Popen(
                [sys.executable, "-B", str(Path(__file__).resolve()), "--watch", "--bar-pid", str(args.bar_pid)],
                stdout=subprocess.DEVNULL,
                start_new_session=True,
            )


if __name__ == "__main__":
    main()
