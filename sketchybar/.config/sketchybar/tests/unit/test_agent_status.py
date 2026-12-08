import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "plugins"))
from agent_status import Renderer, focus_agent, format_agent_label, groups, main, receive_rex


def agent(pane, state, kind="codex", title="Task"):
    return {"pane_id": pane, "agent_status": state, "agent": kind, "terminal_title_stripped": title}


class AgentStatusTests(unittest.TestCase):
    def test_extra_gap_follows_outer_visible_status_for_both_slots(self):
        with patch("agent_status.subprocess.run") as run:
            renderer = Renderer()
            for working, nearest in ((True, "working"), (False, "waiting")):
                data = [agent("p1", "working" if working else "idle"),
                        agent("p2", "blocked"), agent("p3", "done")]
                renderer.render(data)
                command = run.call_args.args[0]
                for state in ("working", "waiting", "done"):
                    index = command.index(f"agent_state.{state}")
                    expected_right = 0 if (state == "working" and not working) else (10 if state == nearest else 6)
                    self.assertEqual(command[index + 3], f"padding_right={expected_right}")
                    notch_index = command.index(f"agent_state.{state}.notch")
                    expected_notch = 0 if (state == "working" and not working) else (10 if state == "done" else 6)
                    self.assertEqual(command[notch_index + 3], f"padding_right={expected_notch}")

    def test_only_supported_agents_and_active_states_are_visible(self):
        data = [agent("p1", "working"), agent("p2", "blocked"), agent("p3", "done"),
                agent("p4", "idle"), agent("p5", "unknown"), agent("p6", "working", "claude"),
                agent("p7", "working", "pi"), agent("p8", "blocked", "pi"),
                agent("p9", "done", "pi"), agent("p10", "idle", "pi"), agent("p11", "unknown", "pi"),
                agent("p12", "working", "antigravity"), agent("p13", "blocked", "antigravity"),
                agent("p14", "done", "antigravity"), agent("p15", "error", "antigravity"),
                agent("p16", "idle", "antigravity")]
        self.assertEqual(groups(data), {"working": [("p1", "Task"), ("p12", "Task"), ("p7", "Task")],
                                       "waiting": [("p13", "Task"), ("p2", "Task"), ("p8", "Task")],
                                       "done": [("p14", "Task"), ("p3", "Task"), ("p9", "Task")],
                                       "error": [("p15", "Task")]})

    def test_rex_snapshots_replace_rows_after_complete_frames(self):
        row = dict(agent("rex:p1", "error", "pi"), source="Rex")
        agy_row = dict(agent("rex:p2", "working", "antigravity", title="sketchybar · \u200bExtend\x07"), source="Rex")
        frame = json.dumps({"rex:p1": row, "rex:p2": agy_row}).encode()
        with patch("agent_status.os.read", side_effect=[frame[:10], frame[10:] + b"\n", b"{}\n", b""]):
            buffer, rows = receive_rex(3, b"", [])
            self.assertEqual(rows, [])
            buffer, rows = receive_rex(3, buffer, rows)
            grouped = groups(rows)
            self.assertEqual(grouped["error"], [("rex:p1", "Task")])
            self.assertEqual(grouped["working"], [("rex:p2", "sketchybar · Extend")])
            buffer, rows = receive_rex(3, buffer, rows)
            self.assertEqual((buffer, rows), (b"", []))
            with self.assertRaises(ConnectionError):
                receive_rex(3, buffer, rows)

    def test_counts_and_popup_titles_follow_agent_state(self):
        with patch("agent_status.subprocess.run") as run:
            renderer = Renderer()
            renderer.render([agent("p1", "working", title='Study "$HOME"'),
                             agent("p2", "working", "pi", title="Pi task")])
            command = run.call_args.args[0]
            self.assertIn("label=Working: 2", command)
            self.assertIn('label=Study "$HOME"', command)
            self.assertIn("label=Pi task", command)
            self.assertIn("popup.agent_state.working", command)
            self.assertIn("popup.agent_state.working.notch", command)
            renderer.render([agent("p1", "idle"), agent("p2", "idle")])
            command = run.call_args.args[0]
            self.assertEqual(command.count("icon.drawing=off"), 8)
            self.assertEqual(command.count("label.drawing=off"), 8)
            self.assertEqual(command.count("popup.drawing=off"), 8)
            self.assertNotIn("drawing=on", command)
            self.assertNotIn("drawing=off", command)

    def test_unchanged_status_does_not_update_bar_but_reload_does(self):
        with patch("agent_status.subprocess.run") as run:
            renderer = Renderer()
            renderer.render([agent("p1", "working")])
            renderer.render([agent("p1", "working")])
            self.assertEqual(run.call_count, 1)
            renderer.render([agent("p1", "working")], force=True)
            self.assertEqual(run.call_count, 2)

    def test_done_becomes_hidden_when_marked_idle(self):
        with patch("agent_status.subprocess.run") as run:
            renderer = Renderer()
            renderer.render([agent("p1", "done")])
            self.assertIn("label=Done: 1", run.call_args.args[0])
            renderer.render([agent("p1", "idle")])
            command = run.call_args.args[0]
            for name in ("agent_state.done", "agent_state.done.notch"):
                offset = command.index(name)
                self.assertEqual(command[offset + 1], "icon.drawing=off")
                self.assertEqual(command[offset + 2], "label.drawing=off")
                self.assertEqual(command[offset + 3], "padding_right=0")

    def test_popup_accepts_notch_and_right_items(self):
        import agent_status
        for name in ("agent_state.working", "agent_state.working.notch"):
            with patch("agent_status.subprocess.run") as run, \
                 patch.dict("os.environ", {"NAME": name, "SENDER": "mouse.entered"}, clear=False), \
                 patch.object(sys, "argv", ["agent_status.py", "--popup"]):
                agent_status.main()
                self.assertEqual(run.call_args.args[0],
                                 ["sketchybar", "--set", name, "popup.drawing=on"])
        with patch("agent_status.subprocess.run") as run, \
             patch.dict("os.environ", {"NAME": "other_item", "SENDER": "mouse.entered"}, clear=False), \
             patch.object(sys, "argv", ["agent_status.py", "--popup"]):
            agent_status.main()
            run.assert_not_called()

    def test_format_agent_label_prefers_session_repo_and_agent_over_generic_shell(self):
        self.assertEqual(
            format_agent_label({
                "pane_id": "rex:b1/",
                "agent": "antigravity",
                "session_label": "build",
                "cwd": "/workspace/repo/sketchybar",
                "block_label": "shell",
                "title": "",
            }),
            "build · sketchybar (agy)",
        )
        self.assertEqual(
            format_agent_label({
                "pane_id": "rex:b2/",
                "agent": "codex",
                "session_label": "build",
                "cwd": "/workspace/repo",
                "block_label": "shell",
                "title": "Fix popup",
            }),
            "build · repo — Fix popup (codex)",
        )
        self.assertEqual(
            format_agent_label({
                "pane_id": "rex:b3/",
                "agent": "pi",
                "session_label": "repo",
                "cwd": "/workspace/repo",
                "block_label": "shell",
            }),
            "repo (pi)",
        )
        self.assertEqual(
            format_agent_label({
                "pane_id": "rex:b4/",
                "agent": "antigravity",
                "session_label": "practice",
                "cwd": str(Path.home()),
                "block_label": "shell",
            }),
            "practice · ~ (agy)",
        )
        long_label = format_agent_label({
            "pane_id": "rex:b5/",
            "agent": "codex",
            "session_label": "build",
            "cwd": "/workspace/repo/sketchybar",
            "title": "Investigate why Open Sunsama timer disappears after waking from macOS sleep",
        })
        self.assertLessEqual(len(long_label), 80)
        self.assertTrue(long_label.endswith(" (codex)"), long_label)

    def test_popup_rows_include_click_script_when_rex_target_present(self):
        with patch("agent_status.subprocess.run") as run:
            renderer = Renderer(rex_executable="/usr/local/bin/rex")
            renderer.render([{
                "pane_id": "rex:b1/",
                "agent": "antigravity",
                "agent_status": "working",
                "session_id": "session:1",
                "session_label": "build",
                "block_id": "block:1",
                "window_id": "window:1",
                "client_id": "client:1",
                "cwd": "/tmp/sketchybar",
                "block_label": "shell",
            }])
            command = run.call_args.args[0]
            self.assertIn("label=build · sketchybar (agy)", command)
            click_args = [arg for arg in command if arg.startswith("click_script=")]
            self.assertEqual(len(click_args), 2)
            for click_arg, popup_item in zip(click_args, ("agent_state.working", "agent_state.working.notch")):
                self.assertIn("--focus", click_arg)
                self.assertIn("--session-id session:1", click_arg)
                self.assertIn("--block-id block:1", click_arg)
                self.assertIn("--window-id window:1", click_arg)
                self.assertIn("--client-id client:1", click_arg)
                self.assertIn(f"--popup-item {popup_item}", click_arg)

    def test_focus_agent_closes_popup_focuses_block_and_activates_rex(self):
        client_ls = json.dumps({
            "clients": [
                {"client_id": "client:cli", "connection_state": "connected", "info": {"kind": "cli"}},
                {"client_id": "client:app", "connection_state": "connected", "info": {"kind": "app"},
                 "session_ids": ["session:1"]},
            ]
        })
        def fake_run(cmd, **kwargs):
            result = unittest.mock.Mock(returncode=0, stdout=client_ls if cmd[4:6] == ["client", "ls"] else "")
            return result
        with patch("agent_status.subprocess.run", side_effect=fake_run) as run:
            focus_agent("/usr/local/bin/rex", "session:1", "block:1",
                        window_id="window:1", client_id="client:stale",
                        popup_item="agent_state.working", sketchybar="/opt/homebrew/bin/sketchybar")
            calls = [call.args[0] for call in run.call_args_list]
            self.assertEqual(calls[0], ["/opt/homebrew/bin/sketchybar", "--set", "agent_state.working", "popup.drawing=off"])
            self.assertEqual(calls[1], ["/usr/local/bin/rex", "--autostart=false", "--timeout", "3s",
                                        "window", "focus", "window:1", "-s", "session:1"])
            self.assertEqual(calls[2], ["/usr/local/bin/rex", "--autostart=false", "--timeout", "3s",
                                        "block", "focus", "block:1", "-s", "session:1", "-w", "window:1"])
            self.assertEqual(calls[3], ["/usr/local/bin/rex", "--autostart=false", "--timeout", "3s",
                                        "client", "ls", "--json"])
            self.assertEqual(calls[4], ["/usr/local/bin/rex", "--autostart=false", "--timeout", "3s",
                                        "do", "-C", "client:app", "session.select",
                                        "session_id=session:1", "window_id=window:1"])
            self.assertEqual(calls[5][:2], ["open", "-a"])

    def test_popup_stays_open_on_mouse_exited_and_closes_on_global_exit(self):
        for sender, expected in (("mouse.entered", "on"), ("mouse.exited.global", "off"), ("mouse.clicked", "toggle")):
            with patch("agent_status.subprocess.run") as run, \
                 patch.dict("os.environ", {"NAME": "agent_state.working", "SENDER": sender}, clear=False), \
                 patch.object(sys, "argv", ["agent_status.py", "--popup"]):
                main()
                self.assertEqual(run.call_args.args[0],
                                 ["sketchybar", "--set", "agent_state.working", f"popup.drawing={expected}"])
        with patch("agent_status.subprocess.run") as run, \
             patch.dict("os.environ", {"NAME": "agent_state.working", "SENDER": "mouse.exited"}, clear=False), \
             patch.object(sys, "argv", ["agent_status.py", "--popup"]):
            main()
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
