"""Codex engine adapter and harness-side workspace helpers."""
import json
import os
import queue
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
AGENT_HOME = ROOT / "data" / "agent-home"
CODEX_HOME = AGENT_HOME / ".codex"
WORKSPACE = ROOT / "agent"
MEMORY = WORKSPACE / "memory"
WORKSPACE_GIT = ROOT / "data" / "workspace.git"
RUNNER = os.environ.get("RUNNER", "127.0.0.1:9000")
MCP_URL = os.environ.get("MCP_URL", "http://127.0.0.1:8001/mcp")

APPEND_SYSTEM_PROMPT = """\
You are a personal assistant. A harness wakes you for each message or event;
handle it and stop. The person sees only your final response, so make it
complete and conversational. Incorporate additional messages collected while
you work.

Use send_message sparingly for a brief heads-up before long work. Do not use it
for quick answers, narration, or repeating your final response. Use set_followup
for one-time reminders and create_schedule for recurring work; each scheduled
run starts fresh. A timer run has no waiting user: send a message only if there
is something important to report.

Approval policy: Codex runs unattended, so native approval prompts cannot wait
for the person. The harness MCP `approve` tool creates an approval request on
their active channel and waits for Approve or Deny. Call it before high-impact
native shell actions (publishing, deploying, contacting an external service,
or modifying data outside the workspace). MCP actions that send messages or
change timers enforce approval themselves. If denied or expired, do not retry
another way; explain what could not be done. Normal file edits stay within
Codex's workspace-write sandbox. Never use full access to bypass approval.

When asked to update persistent memory or given the scheduled `/dream` task,
follow the dreaming skill and do not send messages while dreaming. Codex has no
Claude Grep/Glob tool allowlist: use rg, grep -R, find, shell globs, or Python
Path.rglob(). When asked to save workspace changes or given `/commit`, follow
the committing skill. Do not push; the harness handles GitHub backups.
"""


def read_env_file(*names):
    """Read KEY=value (or export KEY=value) entries from .env/.envrc."""
    values = {}
    for name in names:
        path = ROOT / name
        if not path.exists():
            continue
        for line in path.read_text().splitlines():
            line = line.strip().removeprefix("export ").strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip().strip("'\"")
    return values


def git(*args):
    """Run Git against the agent workspace with its external Git directory."""
    env = {
        **os.environ,
        "GIT_DIR": str(WORKSPACE_GIT),
        "GIT_WORK_TREE": str(WORKSPACE),
    }
    return subprocess.run(
        ["git", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", *args],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )


def prepare_repo():
    """Initialize the private external Git database and exclude private runtime data."""
    if (WORKSPACE_GIT / "HEAD").exists():
        return
    WORKSPACE_GIT.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["git", "init", "--bare", "-q", "-b", "main", str(WORKSPACE_GIT)],
        check=True,
    )
    for key, value in (("user.name", "agent"), ("user.email", "agent@localhost"),
                       ("core.hooksPath", "/dev/null")):
        subprocess.run(["git", "--git-dir", str(WORKSPACE_GIT), "config", key, value], check=True)
    excludes = WORKSPACE_GIT / "info" / "exclude"
    excludes.parent.mkdir(parents=True, exist_ok=True)
    excludes.write_text(
        "# Private runtime state and secrets; never include in workspace history.\n"
        "memory/\nsites/\n.env\n.envrc\n.env.*\n*.key\n*.pem\nsecrets/\n"
        ".DS_Store\n.venv/\n__pycache__/\n*.pyc\n"
    )


def load_memory_context():
    """Initialize private memory files and return always-loaded notes."""
    MEMORY.mkdir(parents=True, exist_ok=True)
    (MEMORY / "notes").mkdir(exist_ok=True)
    for name, heading in (("instructions.md", "# Standing orders"), ("index.md", "# Memory index")):
        path = MEMORY / name
        if not path.exists():
            path.write_text(heading + "\n")
    instructions = (MEMORY / "instructions.md").read_text().strip()
    index = (MEMORY / "index.md").read_text().strip()
    return (
        "Persistent memory (memory/instructions.md and memory/index.md):\n\n"
        f"{instructions}\n\n{index}"
    )


def prepare_home():
    """Initialize the private Codex home, workspace and Git database."""
    AGENT_HOME.mkdir(parents=True, exist_ok=True)
    CODEX_HOME.mkdir(parents=True, exist_ok=True)
    WORKSPACE.mkdir(parents=True, exist_ok=True)
    prepare_repo()
    load_memory_context()


def is_missing_session_error(message):
    message = message.lower()
    missing = any(text in message for text in ("not found", "could not find", "does not exist"))
    return missing and any(text in message for text in ("thread", "session", "conversation"))


def run_agent(
    prompt,
    session_id=None,
    more_messages=lambda: [],
    *,
    model=None,
    working_directory=None,
    system_prompt=None,
    include_memory=True,
    use_harness=True,
):
    """Run a Codex turn; optional scope supports isolated site conversations."""
    context = system_prompt or APPEND_SYSTEM_PROMPT
    if include_memory:
        context += "\n\n" + load_memory_context()
    cwd = Path(working_directory or WORKSPACE).resolve()
    if cwd != WORKSPACE.resolve() and WORKSPACE.resolve() not in cwd.parents:
        raise ValueError("Codex working directory must be inside the agent workspace")
    file_env = read_env_file(".env", ".envrc")
    model = model or os.environ.get("CODEX_MODEL") or file_env.get("CODEX_MODEL")
    thread_id = session_id
    final_response = ""
    input_tokens = cached_input_tokens = output_tokens = context_tokens = 0
    next_prompt = f"{context}\n\nUser message:\n{prompt}"
    deadline = time.monotonic() + 600
    last_message_check = 0.0

    while True:
        if thread_id:
            command = [
                "exec",
                "--json",
                "--sandbox", "workspace-write",
                "--cd", str(cwd),
                "--skip-git-repo-check",
                "resume",
                thread_id,
            ]
        else:
            command = [
                "exec",
                "--json",
                "--cd", str(cwd),
                "--sandbox", "workspace-write",
                "--skip-git-repo-check",
            ]

        if model:
            command.extend(["--model", model])
        if use_harness:
            if not thread_id:
                command.extend(["--add-dir", str(WORKSPACE_GIT)])
            command.extend(["--config", f"mcp_servers.harness.url={json.dumps(MCP_URL)}"])
            command.extend([
                "--config", 'mcp_servers.harness.default_tools_approval_mode="approve"',
                "--config", "mcp_servers.harness.tool_timeout_sec=360",
                "--config", 'approval_policy="never"',
            ])
        else:
            # Site chat cannot send messages, schedule timers, or access the
            # workspace Git volume; its writable root is the selected site only.
            command.extend([
                "--config", "mcp_servers.harness.enabled=false",
                "--config", "features.shell_tool=false",
            ])
        command.append(next_prompt)

        host, port = RUNNER.rsplit(":", 1)
        try:
            connection = socket.create_connection((host, int(port)), timeout=15)
        except OSError as error:
            raise RuntimeError(f"Could not connect to Codex runner at {RUNNER}: {error}") from error
        connection.settimeout(None)
        connection.sendall((json.dumps(command) + "\n").encode("utf-8"))
        stdout = connection.makefile("r", encoding="utf-8")
        lines = queue.Queue()

        def read_stdout():
            try:
                for output_line in stdout:
                    lines.put(output_line)
            finally:
                lines.put(None)
                stdout.close()

        threading.Thread(target=read_stdout, daemon=True).start()
        steered_messages = []
        output_lines = []
        turn_error = None
        runner_exit_code = None

        while True:
            if time.monotonic() >= deadline:
                try:
                    connection.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                connection.close()
                raise RuntimeError("Codex execution timed out.")
            if runner_exit_code is None and time.monotonic() - last_message_check >= 1:
                try:
                    steered_messages.extend(more_messages())
                except Exception:
                    connection.close()
                    raise
                last_message_check = time.monotonic()
            try:
                line = lines.get(timeout=0.2)
            except queue.Empty:
                continue
            if line is None:
                break
            output_lines.append(line)
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            kind = event.get("type")
            if kind == "runner.exit":
                runner_exit_code = event.get("code")
            elif kind == "thread.started":
                thread_id = event.get("thread_id", thread_id)
            elif kind == "item.completed":
                item = event.get("item", {})
                if item.get("type") == "agent_message":
                    final_response = item.get("text", final_response)
            elif kind == "turn.completed":
                usage = event.get("usage", {})
                turn_input = usage.get("input_tokens", 0) or 0
                turn_cached = usage.get("cached_input_tokens", 0) or 0
                turn_output = usage.get("output_tokens", 0) or 0
                input_tokens += turn_input
                cached_input_tokens += turn_cached
                output_tokens += turn_output
                context_tokens = turn_input + turn_cached + turn_output
            elif kind in ("turn.failed", "error"):
                turn_error = f"Codex error: {event}"

        connection.close()
        if turn_error or runner_exit_code is None or runner_exit_code != 0:
            error_text = turn_error or "".join(output_lines).strip() or "Codex failed."
            if session_id and is_missing_session_error(error_text):
                print("agent: Codex thread not found, starting a fresh session")
                if steered_messages:
                    prompt += "\n\nAdditional user messages:\n" + "\n".join(
                        f"- {message}" for message in steered_messages
                    )
                return run_agent(
                    prompt, None, more_messages, model=model, working_directory=cwd,
                    system_prompt=system_prompt, include_memory=include_memory,
                    use_harness=use_harness,
                )
            raise RuntimeError(error_text)
        if not steered_messages:
            break
        next_prompt = "Additional messages from the person:\n" + "\n".join(
            f"- {message}" for message in steered_messages
        )

    if not thread_id:
        raise RuntimeError("Codex completed without returning a session id.")
    return {
        "text": final_response,
        "session_id": thread_id,
        "cost_usd": None,
        "input_tokens": input_tokens + cached_input_tokens,
        "output_tokens": output_tokens,
        "context_tokens": context_tokens,
    }


if __name__ == "__main__":
    prompt = " ".join(sys.argv[1:]) or input("Enter your prompt> ")
    print(run_agent(prompt))
