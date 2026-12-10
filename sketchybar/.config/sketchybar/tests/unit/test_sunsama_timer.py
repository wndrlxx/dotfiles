import io
import json
import os
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "plugins"))
import sunsama_timer
from sunsama_timer import display, update_bar


def response(**changes):
    task = {"title": "Write tests", "timerStartedAt": "2026-01-01T00:00:00Z",
            "timerAccumulatedSeconds": 70, "completedAt": None}
    task.update(changes)
    return {"success": True, "data": task}


class SunsamaTimerTests(unittest.TestCase):
    def test_elapsed_time_includes_previous_sessions_and_hours(self):
        state = sunsama_timer.snapshot(response())
        self.assertEqual(display(state, 1767225665)["label"], "02:15 Write tests")
        self.assertEqual(display(state, 1767229265)["label"], "1:02:15 Write tests")

    def test_no_active_task_or_completed_task_hides_timer(self):
        for payload in ({"success": True, "data": None}, response(timerStartedAt=None),
                        response(completedAt="2026-01-01T00:00:00Z")):
            with self.subTest(payload=payload):
                self.assertEqual(display(sunsama_timer.snapshot(payload)), {"running": False})

    def test_invalid_responses_are_rejected(self):
        for payload in ({"success": False}, {}, [], response(timerStartedAt="bad"),
                        response(timerStartedAt="2026-01-01T00:00:00"),
                        response(timerAccumulatedSeconds=-1), response(timerAccumulatedSeconds=True),
                        response(timerAccumulatedSeconds=float("nan")), response(title=123)):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                sunsama_timer.snapshot(payload)

    def test_title_is_cleaned_shortened_and_no_other_task_fields_survive(self):
        payload = response(title="<b>Task</b> &amp;\n work", notes="private", userId="private")
        state = sunsama_timer.snapshot(payload)
        self.assertEqual(state["title"], "Task & work")
        self.assertNotIn("private", json.dumps(state))
        self.assertEqual(len(sunsama_timer.snapshot(response(title="x" * 100))["title"]), 38)

    def test_keychain_key_and_environment_override(self):
        with patch.dict(os.environ, {"OPEN_SUNSAMA_API_KEY": "test-key"}), \
                patch("sunsama_timer.subprocess.run") as run:
            self.assertEqual(sunsama_timer.api_key(), "test-key")
            run.assert_not_called()
        with patch.dict(os.environ, {"OPEN_SUNSAMA_API_KEY": ""}), \
                patch("sunsama_timer.subprocess.run", return_value=Mock(returncode=0, stdout="key\n")) as run:
            self.assertEqual(sunsama_timer.api_key(), "key")
            self.assertIn("sketchybar-open-sunsama", run.call_args.args[0])

    def test_authenticated_get_and_redirects_are_disabled(self):
        opener = Mock()
        opener.open.return_value.__enter__ = Mock(return_value=io.StringIO(json.dumps(response())))
        opener.open.return_value.__exit__ = Mock(return_value=False)
        with patch("sunsama_timer.api_key", return_value="test-key"), \
                patch("sunsama_timer.build_opener", return_value=opener) as build:
            self.assertTrue(display(sunsama_timer.current_snapshot())["running"])
        request = opener.open.call_args.args[0]
        self.assertEqual(request.full_url, sunsama_timer.ENDPOINT)
        self.assertEqual(request.get_method(), "GET")
        self.assertEqual(request.get_header("X-api-key"), "test-key")
        self.assertIsInstance(build.call_args.args[0], sunsama_timer.NoRedirect)
        self.assertIsNone(sunsama_timer.NoRedirect().redirect_request(None, None, 302, "", {}, "https://elsewhere"))

    def test_fetch_or_keychain_failure_hides_timer_without_exposing_secrets(self):
        for error in (OSError("secret"), ValueError("secret"), subprocess.TimeoutExpired("security", 5)):
            sunsama_timer._read_failed = False
            with self.subTest(error=error), \
                    patch("sunsama_timer.current_snapshot", side_effect=error), \
                    patch("sunsama_timer.update_bar") as update, \
                    patch("sys.stderr", new_callable=io.StringIO) as stderr:
                sunsama_timer.render(display(sunsama_timer.read_snapshot()))
                self.assertEqual(update.call_args.args[0], {"running": False})
                self.assertIn("unable to read active timer", stderr.getvalue())
                self.assertNotIn("secret", stderr.getvalue())

    def test_repeated_read_failures_log_once_per_outage(self):
        sunsama_timer._read_failed = False
        with patch("sunsama_timer.current_snapshot", side_effect=[OSError("down"), OSError("still down"),
                                                                  {}, OSError("down again")]), \
                patch("sys.stderr", new_callable=io.StringIO) as stderr:
            for _ in range(4):
                sunsama_timer.read_snapshot()
        self.assertEqual(stderr.getvalue().splitlines(), [
            "Open Sunsama timer: unable to read active timer",
            "Open Sunsama timer: unable to read active timer",
        ])

    def test_success_uses_shared_style_with_sunsama_click_target(self):
        with patch("sunsama_timer.subprocess.run") as run, \
                patch.dict(os.environ, {"OPEN_SUNSAMA_APP_URL": "https://sunsama.andlee.dev"}):
            sunsama_timer.render(display(sunsama_timer.snapshot(response())))
            command = run.call_args.args[0]
            self.assertEqual(command.count("icon.color=0xfffbbf24"), 2)
            self.assertEqual(command.count("label.color=0xfff5deb3"), 2)
            self.assertEqual(command.count("click_script=open https://sunsama.andlee.dev"), 2)
            self.assertIn("timer", command)
            self.assertIn("timer.notch", command)
            self.assertNotIn("weather", command)
            self.assertFalse(any(arg.startswith(("drawing=", "display=")) for arg in command))
            for name in ("timer", "timer.notch"):
                offset = command.index(name)
                end = command.index("--set", offset)
                self.assertIn("padding_left=0", command[offset:end])

    def test_only_non_notched_clock_and_date_move_right_while_timer_runs(self):
        for running in (True, False):
            with self.subTest(running=running), patch("sunsama_timer.subprocess.run") as run:
                update_bar({"running": running, "icon": "⏱", "label": "01:23 Study"})
                command = run.call_args.args[0]
                for name in ("clock", "date", "clock.notch", "date.notch"):
                    offset = command.index(name)
                    expected = "q" if name.endswith(".notch") else ("right" if running else "center")
                    self.assertEqual(command[offset + 1], f"position={expected}")
                    self.assertEqual(command[offset + 2], "padding_left=0")
                    left = 7 if name.endswith(".notch") else 0
                    right = 0 if name.endswith(".notch") or (name == "date" and not running) else 4
                    self.assertEqual(command[offset + 3], f"label.padding_left={left}")
                    self.assertEqual(command[offset + 4], f"label.padding_right={right}")

    def test_stop_hides_timer_and_clears_content(self):
        with patch("sunsama_timer.subprocess.run") as run:
            update_bar({"running": False})
        run.assert_called_once()
        command = run.call_args.args[0]
        self.assertEqual(command.count("icon="), 2)
        self.assertEqual(command.count("label="), 2)
        self.assertEqual(command.count("click_script="), 2)
        self.assertEqual(command.count("icon.drawing=off"), 2)
        self.assertEqual(command.count("label.drawing=off"), 2)
        self.assertEqual(command.count("icon.background.drawing=off"), 2)
        for name in ("timer", "timer.notch"):
            offset = command.index(name)
            end = command.index("--set", offset)
            self.assertIn("padding_left=0", command[offset:end])
            self.assertIn("label.padding_left=0", command[offset:end])

    def test_seconds_tick_immediately_and_continue_during_slow_api_request(self):
        watcher = sunsama_timer.TimerWatcher(123)
        slow_request = threading.Event()
        release = threading.Event()
        rendered = []
        started_at = time.time() - 10
        payload = response(timerStartedAt=sunsama_timer.datetime.fromtimestamp(
            started_at, sunsama_timer.datetime.now().astimezone().tzinfo).isoformat())
        state = sunsama_timer.snapshot(payload)
        requests = []

        def fetch():
            requests.append(time.monotonic())
            if len(requests) > 1:
                slow_request.set()
                release.wait(5)
            return state

        def render(result):
            if result["running"]:
                rendered.append((time.monotonic(), result["label"].split(" ", 1)[0]))

        with patch("sunsama_timer.alive", return_value=True), \
                patch.object(watcher, "controller_active", return_value=True), \
                patch("sunsama_timer.read_snapshot", side_effect=fetch), \
                patch("sunsama_timer.render", side_effect=render), \
                patch("sunsama_timer.POLL_INTERVAL", 0.1):
            thread = threading.Thread(target=watcher.run)
            before = time.monotonic()
            thread.start()
            try:
                self.assertTrue(slow_request.wait(1))
                deadline = time.monotonic() + 3
                while len(rendered) < 3 and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertGreaterEqual(len(rendered), 3, rendered)
                self.assertLess(rendered[0][0] - before, 1)
                self.assertEqual(len({clock for _, clock in rendered[:3]}), 3)
                self.assertTrue(0.7 < rendered[2][0] - rendered[1][0] < 1.3)
            finally:
                watcher.stop()
                release.set()
                thread.join(2)
            self.assertFalse(thread.is_alive())

    def test_poll_schedule_and_stop(self):
        watcher = sunsama_timer.TimerWatcher(123)
        clock = Mock(side_effect=[10, 12, 12])
        with patch("sunsama_timer.time.monotonic", clock), \
                patch.object(watcher, "controller_active", return_value=True), \
                patch("sunsama_timer.read_snapshot", return_value={}), \
                patch.object(watcher.refresh, "wait", side_effect=lambda delay: watcher.stop()) as wait:
            watcher.poll()
        wait.assert_called_once_with(3)

    def test_removing_controller_stops_api_polling(self):
        watcher = sunsama_timer.TimerWatcher(123)
        with patch.object(watcher, "controller_active", return_value=False), \
                patch("sunsama_timer.CONTROLLER_RECHECK_DELAY", 0), \
                patch("sunsama_timer.read_snapshot") as fetch:
            watcher.poll()
        fetch.assert_not_called()
        self.assertTrue(watcher.stopped.is_set())

    def test_transient_controller_query_failure_does_not_stop_watcher(self):
        watcher = sunsama_timer.TimerWatcher(123)
        for error in (subprocess.TimeoutExpired("sketchybar", 5), OSError("temporary")):
            with self.subTest(error=error), \
                    patch("sunsama_timer.subprocess.run", side_effect=error):
                self.assertTrue(watcher.controller_active())
        with patch("sunsama_timer.subprocess.run", return_value=Mock(stdout="")):
            self.assertTrue(watcher.controller_active())

    def test_brief_controller_absence_during_reload_does_not_stop_watcher(self):
        watcher = sunsama_timer.TimerWatcher(123)
        with patch.object(watcher, "controller_active", side_effect=[False, True]), \
                patch("sunsama_timer.CONTROLLER_RECHECK_DELAY", 0), \
                patch("sunsama_timer.read_snapshot", return_value={}) as fetch, \
                patch.object(watcher.refresh, "wait", side_effect=lambda _: watcher.stop()):
            watcher.poll()
        fetch.assert_called_once()

    def test_stale_sample_and_stopped_task_hide_timer(self):
        for state, age in ((sunsama_timer.snapshot(response()), 16), ({}, 0)):
            with self.subTest(state=state, age=age):
                watcher = sunsama_timer.TimerWatcher(123)
                watcher.results.put((state, time.monotonic() - age))
                with patch("sunsama_timer.alive", return_value=True), \
                        patch.object(watcher, "poll"), \
                        patch("sunsama_timer.render", side_effect=lambda result: watcher.stop()) as render:
                    watcher.run()
                render.assert_called_once_with({"running": False})

    def test_parent_exit_stops_watcher(self):
        watcher = sunsama_timer.TimerWatcher(123)
        with patch("sunsama_timer.alive", return_value=False), patch.object(watcher, "poll"):
            watcher.run()
        self.assertTrue(watcher.stopped.is_set())

    def test_watcher_clears_visible_timer_on_exit(self):
        watcher = sunsama_timer.TimerWatcher(123)
        state = sunsama_timer.snapshot(response())
        watcher.results.put((state, time.monotonic()))
        rendered = []

        def fake_render(result):
            rendered.append(result["running"])
            if result["running"]:
                watcher.stop()

        with patch("sunsama_timer.alive", return_value=True), \
                patch.object(watcher, "poll"), \
                patch("sunsama_timer.render", side_effect=fake_render):
            watcher.run()
        self.assertEqual(rendered, [True, False])

    def test_controller_trigger_restarts_missing_watcher(self):
        with patch("sys.argv", ["sunsama_timer.py", "--bar-pid", "123"]), \
                patch("sunsama_timer.cache_directory", return_value=Path("/tmp")), \
                patch("sunsama_timer.notify", return_value=False), \
                patch("sunsama_timer.alive", return_value=True), \
                patch("sunsama_timer.subprocess.Popen") as popen:
            sunsama_timer.main()
        popen.assert_called_once()
        self.assertEqual(popen.call_args.args[0][-3:], ["--watch", "--bar-pid", "123"])

        with patch("sys.argv", ["sunsama_timer.py", "--bar-pid", "123"]), \
                patch("sunsama_timer.cache_directory", return_value=Path("/tmp")), \
                patch("sunsama_timer.notify", return_value=True), \
                patch("sunsama_timer.subprocess.Popen") as popen:
            sunsama_timer.main()
        popen.assert_not_called()


if __name__ == "__main__":
    unittest.main()
