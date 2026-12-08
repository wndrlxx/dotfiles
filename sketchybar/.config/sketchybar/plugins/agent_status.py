#!/usr/bin/env python3
"""Show Codex, Pi, and Antigravity agents using local Rex status events."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import select
import shlex
import shutil
import signal
import socket
import stat
import subprocess
import sys
import time
import unicodedata

SUPPORTED_AGENTS = {"codex", "pi", "antigravity"}
AGENT_SHORT_NAMES = {"codex": "codex", "pi": "pi", "antigravity": "agy"}
GENERIC_LABELS = {"shell", "zsh", "bash", "fish", "sh"}
STATES = {"working": ("Working", "◌", "0xffe0af68"),
          "waiting": ("Input", "?", "0xfff7768e"),
          "done": ("Done", "✓", "0xff7dcfff"),
          "error": ("Error", "!", "0xfff7768e")}
RENDER_STATES = {"working": "working", "blocked": "waiting", "done": "done", "error": "error"}
ITEM_NAMES = {
    name
    for state in STATES
    for name in (f"agent_state.{state}", f"agent_state.{state}.notch")
}


def rex_binary(executable):
    if executable is None:
        executable = shutil.which("rex")
        if not executable:
            candidates = [
                str(Path.home() / "Library/Application Support/com.superlogical.rex/RexServer/Versions/Current/Rex Server.app/Contents/MacOS/rex"),
                *(f"/Applications/{app}/Contents/Helpers/Rex Server.rex/Contents/MacOS/rex"
                  for app in ("Rex.app", "Rex Beta.app")),
            ]
            for bundled in candidates:
                if os.access(bundled, os.X_OK):
                    executable = bundled
                    break
    return executable or None


def rex_command(executable):
    binary = rex_binary(executable)
    if not binary:
        return None
    script = Path(__file__).resolve().with_name("rex_agent_status.lua")
    return [binary, "--autostart=false", "--timeout", "3s", "do", str(script),
            "--all", "--fail-fast"]


def stop_rex(process):
    process.stdout.close()
    process.terminate()
    try:
        process.wait(timeout=1)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def parse_rex_snapshot(data):
    snapshot = json.loads(data)
    if not isinstance(snapshot, dict) or any(
        not isinstance(agent, dict) or agent.get("pane_id") != pane
        for pane, agent in snapshot.items()
    ):
        raise ValueError("Invalid Rex snapshot")
    return list(snapshot.values())


def receive_rex(fd, buffer, agents):
    chunk = os.read(fd, 65536)
    if not chunk:
        raise ConnectionError("Rex disconnected")
    buffer += chunk
    if len(buffer) > 2 * 1024 * 1024:
        raise ValueError("Oversized Rex snapshot")
    while b"\n" in buffer:
        line, buffer = buffer.split(b"\n", 1)
        agents = parse_rex_snapshot(line)
    return buffer, agents


def sanitize_text(value):
    if not value:
        return ""
    text = " ".join(str(value).split())
    return "".join(char for char in text if unicodedata.category(char) not in {"Cc", "Cf"})


def cwd_label(cwd):
    text = sanitize_text(cwd)
    if not text:
        return ""
    path = Path(text)
    if path == Path.home():
        return "~"
    return path.name or text


def format_agent_label(agent):
    session_label = sanitize_text(agent.get("session_label"))
    repo = cwd_label(agent.get("cwd"))
    short_agent = AGENT_SHORT_NAMES.get(agent.get("agent"), sanitize_text(agent.get("agent")))
    raw_title = sanitize_text(
        agent.get("title") or agent.get("name") or agent.get("terminal_title_stripped")
        or agent.get("terminal_title")
    )
    block_label = sanitize_text(agent.get("block_label"))
    custom_title = "" if raw_title.lower() in GENERIC_LABELS else raw_title
    custom_block = "" if block_label.lower() in GENERIC_LABELS else block_label

    if session_label or repo:
        location_parts = []
        if session_label:
            location_parts.append(session_label)
        if repo and repo.lower() != session_label.lower():
            location_parts.append(repo)
        location = " · ".join(location_parts)
        known = {part.lower() for part in location_parts}
        detail = next((text for text in (custom_title, custom_block) if text and text.lower() not in known), "")
        body = f"{location} — {detail}" if detail else location
        suffix = f" ({short_agent})" if short_agent else ""
        if suffix and len(body) + len(suffix) > 80:
            body = body[:max(0, 80 - len(suffix))].rstrip(" —·")
        label = f"{body}{suffix}" if body else suffix.lstrip()
    else:
        label = raw_title or custom_block or short_agent or sanitize_text(agent.get("pane_id"))
    return label[:80]


def focus_target(agent):
    session_id = sanitize_text(agent.get("session_id"))
    block_id = sanitize_text(agent.get("block_id"))
    if not session_id or not block_id or session_id.startswith("-") or block_id.startswith("-"):
        return None
    target = {"session_id": session_id, "block_id": block_id}
    for key in ("window_id", "client_id"):
        value = sanitize_text(agent.get(key))
        if value and not value.startswith("-"):
            target[key] = value
    return target


def group_rows(agents):
    result = {state: [] for state in STATES}
    for agent in agents:
        if agent.get("agent") not in SUPPORTED_AGENTS:
            continue
        state = RENDER_STATES.get(agent.get("agent_status"))
        if state:
            result[state].append((agent["pane_id"], format_agent_label(agent), focus_target(agent)))
    for rows in result.values():
        rows.sort(key=lambda row: (row[0], row[1]))
    return result


def groups(agents):
    return {
        state: [(pane_id, title) for pane_id, title, _ in rows]
        for state, rows in group_rows(agents).items()
    }


def resolve_rex_app_client(binary, session_id=None, preferred_client_id=None):
    fallback = preferred_client_id if preferred_client_id and not preferred_client_id.startswith("-") else None
    result = subprocess.run([binary, "--autostart=false", "--timeout", "3s", "client", "ls", "--json"],
                            check=False, capture_output=True, text=True)
    if result.returncode != 0 or not isinstance(result.stdout, str) or not result.stdout.strip():
        return fallback
    try:
        clients = json.loads(result.stdout).get("clients")
    except (ValueError, AttributeError):
        return fallback
    if not isinstance(clients, list):
        return fallback
    app_clients = [
        client for client in clients
        if isinstance(client, dict)
        and client.get("connection_state") == "connected"
        and (client.get("info") or {}).get("kind") == "app"
        and isinstance(client.get("client_id"), str)
        and client["client_id"]
        and not client["client_id"].startswith("-")
    ]
    if not app_clients:
        return fallback
    if fallback:
        for client in app_clients:
            if client["client_id"] == fallback:
                return fallback
    if session_id:
        for client in app_clients:
            if session_id in (client.get("session_ids") or []):
                return client["client_id"]
    return app_clients[0]["client_id"]


def focus_agent(rex_executable, session_id, block_id, window_id=None, client_id=None,
                popup_item=None, sketchybar="sketchybar"):
    if popup_item in ITEM_NAMES:
        subprocess.run([sketchybar, "--set", popup_item, "popup.drawing=off"],
                       check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if not session_id or not block_id or session_id.startswith("-") or block_id.startswith("-"):
        return
    binary = rex_binary(rex_executable)
    if not binary:
        return
    if window_id and not window_id.startswith("-"):
        subprocess.run([binary, "--autostart=false", "--timeout", "3s",
                        "window", "focus", window_id, "-s", session_id],
                       check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    block_cmd = [binary, "--autostart=false", "--timeout", "3s",
                 "block", "focus", block_id, "-s", session_id]
    if window_id and not window_id.startswith("-"):
        block_cmd += ["-w", window_id]
    subprocess.run(block_cmd, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    target_client = resolve_rex_app_client(binary, session_id=session_id, preferred_client_id=client_id)
    if target_client:
        select_cmd = [binary, "--autostart=false", "--timeout", "3s", "do", "-C", target_client,
                      "session.select", f"session_id={session_id}"]
        if window_id and not window_id.startswith("-"):
            select_cmd.append(f"window_id={window_id}")
        subprocess.run(select_cmd, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    app_name = "Rex Beta" if "Rex Beta.app" in str(binary) else "Rex"
    if not Path(f"/Applications/{app_name}.app").exists() and Path("/Applications/Rex Beta.app").exists():
        app_name = "Rex Beta"
    subprocess.run(["open", "-a", app_name], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class Renderer:
    def __init__(self, executable="sketchybar", rex_executable=None):
        self.executable = executable
        self.rex_executable = rex_executable
        self.previous = None

    def _click_script(self, popup_item, target):
        if not target:
            return None
        bar_bin = shutil.which(self.executable) or self.executable
        cmd = [
            sys.executable, "-B", str(Path(__file__).resolve()),
            "--focus",
            "--session-id", target["session_id"],
            "--block-id", target["block_id"],
            "--popup-item", popup_item,
            "--sketchybar", bar_bin,
        ]
        if target.get("window_id"):
            cmd += ["--window-id", target["window_id"]]
        if target.get("client_id"):
            cmd += ["--client-id", target["client_id"]]
        resolved_rex = rex_binary(self.rex_executable)
        if resolved_rex:
            cmd += ["--rex", resolved_rex]
        return shlex.join(cmd)

    def render(self, agents, force=False):
        grouped = group_rows(agents)
        if grouped == self.previous and not force:
            return
        command = [self.executable]
        # clock_layout.sh owns drawing and display associations for both slots.
        nearest_usage = next((state for state, rows in grouped.items() if rows), None)
        last_notch = next((state for state in reversed(STATES) if grouped[state]), None)
        for state, (label, icon, color) in STATES.items():
            rows = grouped[state]
            visible = "on" if rows else "off"
            for name, gap_state in ((f"agent_state.{state}", nearest_usage),
                                    (f"agent_state.{state}.notch", last_notch)):
                padding_right = (10 if state == gap_state else 6) if rows else 0
                command += ["--set", name, f"icon.drawing={visible}", f"label.drawing={visible}",
                            f"padding_right={padding_right}",
                            f"icon={icon}", f"icon.color={color}", f"label={label}: {len(rows)}",
                            f"label.color={color}"]
                if not rows:
                    command += ["popup.drawing=off"]
                command += ["--remove", f"/^{re.escape(name)}\\.row\\./"]
                for index, (_, title, target) in enumerate(rows):
                    child = f"{name}.row.{index}"
                    command += ["--add", "item", child, f"popup.{name}", "--set", child,
                                "icon.drawing=off", f"label={title}", "label.color=0xffffffff",
                                "label.padding_left=10", "label.padding_right=10"]
                    click_script = self._click_script(name, target)
                    if click_script:
                        command += [f"click_script={click_script}"]
        subprocess.run(command, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.previous = grouped


def private_directory(path):
    path = Path(path)
    path.mkdir(mode=0o700, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("Unsafe agent status directory")
    return path


def watcher(bar_pid, directory, executable, rex_executable):
    directory = private_directory(directory)
    lock = os.open(directory / "watcher.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    control_path = str(directory / "refresh.sock")
    version = [Path(__file__).stat().st_mtime_ns,
               Path(__file__).with_name("rex_agent_status.lua").stat().st_mtime_ns]
    deadline = time.monotonic() + 3
    while True:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            try:
                owner = json.loads((directory / "watcher.json").read_text())
                if owner.get("bar_pid") == bar_pid and owner.get("version") == version:
                    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as wake:
                        wake.sendto(b"refresh", control_path)
                    os.close(lock)
                    return
                pid = owner.get("pid")
                if isinstance(pid, int) and pid > 1 and pid != os.getpid():
                    os.kill(pid, signal.SIGTERM)
            except (OSError, ValueError):
                pass
            if time.monotonic() > deadline:
                os.close(lock)
                raise RuntimeError("Previous agent status watcher has not exited")
            time.sleep(0.05)  # Startup handoff only.
    control = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    queue = select.kqueue()
    rex = None
    renderer = Renderer(executable, rex_executable=rex_executable)
    previous_sigterm = signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        Path(control_path).unlink(missing_ok=True)
        control.bind(control_path)
        (directory / "watcher.json").write_text(
            json.dumps({"bar_pid": bar_pid, "pid": os.getpid(), "version": version})
        )
        queue.control([
            select.kevent(control.fileno(), filter=select.KQ_FILTER_READ, flags=select.KQ_EV_ADD),
            select.kevent(bar_pid, filter=select.KQ_FILTER_PROC, flags=select.KQ_EV_ADD,
                          fflags=select.KQ_NOTE_EXIT)], 0, 0)
        os.kill(bar_pid, 0)
        rex_agents, rex_buffer = [], b""
        rex_retry_at = float("inf") if rex_executable == "" else 0
        force = True
        while True:
            if rex is None and time.monotonic() >= rex_retry_at:
                rex_retry_at = time.monotonic() + 5
                command = rex_command(rex_executable)
                if command:
                    try:
                        rex = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
                        queue.control([select.kevent(rex.stdout.fileno(), filter=select.KQ_FILTER_READ,
                                                      flags=select.KQ_EV_ADD)], 0, 0)
                    except OSError:
                        if rex:
                            stop_rex(rex)
                        rex = None
            renderer.render(rex_agents, force=force)
            force = False
            deadline = float("inf") if rex else rex_retry_at
            timeout = None if deadline == float("inf") else max(0, deadline - time.monotonic())
            events = queue.control(None, 32, timeout)
            for event in events:
                if event.filter == select.KQ_FILTER_PROC:
                    return
                if event.ident == control.fileno():
                    control.recv(1024)
                    force = True
                elif rex and event.ident == rex.stdout.fileno():
                    try:
                        rex_buffer, rex_agents = receive_rex(event.ident, rex_buffer, rex_agents)
                    except (OSError, ValueError):
                        stop_rex(rex)
                        rex, rex_buffer, rex_agents = None, b"", []
                        rex_retry_at = time.monotonic() + 5
    finally:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        if rex:
            stop_rex(rex)
        queue.close()
        control.close()
        Path(control_path).unlink(missing_ok=True)
        (directory / "watcher.json").unlink(missing_ok=True)
        os.close(lock)
        signal.signal(signal.SIGTERM, previous_sigterm)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--watch", action="store_true")
    parser.add_argument("--popup", action="store_true")
    parser.add_argument("--focus", action="store_true")
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--bar-pid", type=int)
    parser.add_argument("--session-id")
    parser.add_argument("--block-id")
    parser.add_argument("--window-id")
    parser.add_argument("--client-id")
    parser.add_argument("--popup-item")
    parser.add_argument("--cache-dir", default=f"/tmp/sketchybar-agent-status-{os.getuid()}")
    parser.add_argument("--sketchybar", default="sketchybar")
    parser.add_argument("--rex", default=os.environ.get("SKETCHYBAR_REX_BIN"),
                        help="Rex CLI path (empty to disable Rex)")
    args = parser.parse_args()
    if args.popup:
        name = os.environ.get("NAME", "")
        if name not in ITEM_NAMES:
            return
        sender = os.environ.get("SENDER", "")
        if sender == "mouse.entered":
            mode = "on"
        elif sender == "mouse.exited.global":
            mode = "off"
        elif sender == "mouse.clicked":
            mode = "toggle"
        else:
            return
        subprocess.run([args.sketchybar, "--set", name, f"popup.drawing={mode}"], check=True)
    elif args.focus:
        focus_agent(args.rex, args.session_id, args.block_id, args.window_id, args.client_id,
                    popup_item=args.popup_item, sketchybar=args.sketchybar)
    elif args.status:
        agents = []
        command = rex_command(args.rex)
        if command:
            try:
                snapshot = subprocess.check_output(command + ["snapshot=true"], timeout=5,
                                                   stderr=subprocess.DEVNULL)
                agents = parse_rex_snapshot(snapshot)
            except (OSError, ValueError, subprocess.SubprocessError):
                pass
        print(json.dumps({state: len(rows) for state, rows in groups(agents).items()}))
    elif args.watch and args.bar_pid and args.bar_pid > 0:
        watcher(args.bar_pid, args.cache_dir, args.sketchybar, args.rex)
    else:
        parser.error("Use --watch --bar-pid PID, --popup, or --status")


if __name__ == "__main__":
    main()
