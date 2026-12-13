"""Isolated Codex runner. The harness sends Codex arguments over a private socket.

The runner owns Codex credentials, its home/session store, and the mounted agent
workspace. It intentionally has no database or Telegram credentials.

    uv run runner.py
"""
import json
import os
import select
import socket
import socketserver
import subprocess
import threading
from pathlib import Path

from agent import AGENT_HOME, CODEX_HOME, WORKSPACE, WORKSPACE_GIT, prepare_home

HOST = os.environ.get("RUNNER_HOST", "127.0.0.1")  # Docker: 0.0.0.0, private network only
PORT = int(os.environ.get("RUNNER_PORT", "9000"))


def codex_env():
    """Pass Codex only its own credentials and isolated runtime settings."""
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(AGENT_HOME),
        "CODEX_HOME": str(CODEX_HOME),
        "GIT_DIR": str(WORKSPACE_GIT),
        "GIT_WORK_TREE": str(WORKSPACE),
        # A workspace-controlled Git config must not execute hooks in the
        # credential-bearing runner; the harness handles the separate push.
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "core.hooksPath",
        "GIT_CONFIG_VALUE_0": "/dev/null",
        "LANG": os.environ.get("LANG", "en_US.UTF-8"),
        "TERM": os.environ.get("TERM", "xterm-256color"),
        "TMPDIR": os.environ.get("TMPDIR", "/tmp"),
        "TZ": os.environ.get("TZ", "UTC"),
        "SITES_URL": os.environ.get("SITES_URL", "http://127.0.0.1:8080"),
    }
    if os.environ.get("OPENAI_API_KEY"):
        env["OPENAI_API_KEY"] = os.environ["OPENAI_API_KEY"]
    return env


class Run(socketserver.StreamRequestHandler):
    def handle(self):
        try:
            args = json.loads(self.rfile.readline())
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            self.wfile.write((json.dumps({"type": "runner.error", "message": str(error)}) + "\n").encode())
            return
        if not isinstance(args, list) or not all(isinstance(arg, str) for arg in args):
            self.wfile.write(b'{"type":"runner.error","message":"expected a JSON array of Codex arguments"}\n')
            return

        try:
            prepare_home()
            codex = subprocess.Popen(
                ["codex", *args],
                cwd=WORKSPACE,
                env=codex_env(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
            )
        except (OSError, RuntimeError) as error:
            self.wfile.write((json.dumps({"type": "runner.error", "message": str(error)}) + "\n").encode())
            return

        print(f"runner: codex started (pid {codex.pid})", flush=True)

        def stop_if_client_disconnects():
            while codex.poll() is None:
                readable, _, _ = select.select([self.connection], [], [], 0.5)
                if readable:
                    try:
                        if self.connection.recv(1, socket.MSG_PEEK) == b"":
                            codex.kill()
                            return
                    except OSError:
                        codex.kill()
                        return

        monitor = threading.Thread(target=stop_if_client_disconnects, daemon=True)
        monitor.start()
        try:
            for line in codex.stdout:
                self.wfile.write(line.encode("utf-8", errors="replace"))
                self.wfile.flush()
        except OSError:
            if codex.poll() is None:
                codex.kill()
        finally:
            return_code = codex.wait()
            try:
                self.wfile.write((json.dumps({"type": "runner.exit", "code": return_code}) + "\n").encode())
                self.wfile.flush()
            except OSError:
                pass
            print(f"runner: codex finished (exit {return_code})", flush=True)


class RunnerServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


if __name__ == "__main__":
    prepare_home()
    print(f"runner: waiting for the worker on {HOST}:{PORT}", flush=True)
    with RunnerServer((HOST, PORT), Run) as server:
        server.serve_forever()
