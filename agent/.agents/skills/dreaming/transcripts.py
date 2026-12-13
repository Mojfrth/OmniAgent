"""Read past Codex conversations without tool calls or tool results.

    python3 .agents/skills/dreaming/transcripts.py messages SINCE
    python3 .agents/skills/dreaming/transcripts.py context REF [N]

SINCE is a UTC timestamp such as 2026-11-26T08:00:00Z. REF is the
session:line reference printed by messages. Only conversation text is shown.
"""
import json
import os
import sys
from datetime import datetime
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[4]
CODEX_HOME = Path(
    os.environ.get("CODEX_HOME", PROJECT / "data" / "agent-home" / ".codex")
)
SESSIONS = CODEX_HOME / "sessions"
NOT_THE_PERSON = (
    "A follow-up you scheduled",
    "A schedule you set",
    "Time to dream",
)


def parse_time(value):
    """Parse Codex's ISO timestamps, including UTC Z suffixes."""
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def text_content(content):
    """Extract text segments from a Codex response_item message."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    return "".join(
        segment.get("text", "")
        for segment in content
        if isinstance(segment, dict) and isinstance(segment.get("text"), str)
    )


def person_text(text):
    """Remove harness framing and return the actual user prompt when present."""
    marker = "User message:\n"
    if marker in text:
        text = text.rsplit(marker, 1)[1]
    followup_marker = "Additional messages from the person (address these together with your response):\n"
    if followup_marker in text:
        text = text.rsplit(followup_marker, 1)[1]
    return text.strip()


def conversation(path):
    """Return (session id, [(line, who, timestamp, text)]) for a rollout."""
    session_id = path.stem
    turns = []
    with path.open(encoding="utf-8", errors="replace") as stream:
        for line_number, raw in enumerate(stream):
            try:
                entry = json.loads(raw)
            except json.JSONDecodeError:
                continue

            payload = entry.get("payload", {})
            if entry.get("type") == "session_meta":
                session_id = payload.get("session_id", session_id)
                continue
            if entry.get("type") != "response_item" or payload.get("type") != "message":
                continue

            role = payload.get("role")
            if role not in ("user", "assistant"):
                continue
            text = text_content(payload.get("content"))
            if role == "user":
                text = person_text(text)
            if not text:
                continue
            timestamp = entry.get("timestamp", payload.get("timestamp", ""))
            turns.append((line_number, "person" if role == "user" else "agent", timestamp, text))
    return session_id, turns


def is_harness_session(turns):
    first_person = next((text for _, who, _, text in turns if who == "person"), "")
    return first_person.startswith(NOT_THE_PERSON)


def show(ref, who, timestamp, text, limit=None):
    if limit is not None and len(text) > limit:
        text = text[:limit] + " …"
    time_text = timestamp[:16].replace("T", " ") if timestamp else "unknown time"
    print(f"[{ref}] {time_text} {who}: " + text.replace("\n", "\n    "))


def all_rollouts():
    return sorted(SESSIONS.rglob("rollout-*.jsonl"), key=lambda path: path.stat().st_mtime)


def messages(since):
    since_time = parse_time(since)
    for path in all_rollouts():
        session_id, turns = conversation(path)
        if not turns or is_harness_session(turns):
            continue
        for line, who, timestamp, text in turns:
            if who == "person" and timestamp and parse_time(timestamp) > since_time:
                show(f"{session_id[:8]}:{line}", who, timestamp, text)


def context(ref, around=3):
    session_prefix, line_text = ref.split(":", 1)
    line_number = int(line_text)
    for path in all_rollouts():
        session_id, turns = conversation(path)
        if not session_id.startswith(session_prefix):
            continue
        if is_harness_session(turns):
            raise ValueError("that reference belongs to a harness-generated session")
        position = next(i for i, turn in enumerate(turns) if turn[0] == line_number)
        for turn in turns[max(0, position - around):position + around + 1]:
            show(f"{session_id[:8]}:{turn[0]}", *turn[1:], limit=600)
        return
    raise FileNotFoundError(f"no Codex session matches {session_prefix!r}")


def main(args):
    if len(args) >= 2 and args[0] == "messages":
        messages(args[1])
    elif len(args) >= 2 and args[0] == "context":
        context(args[1], int(args[2]) if len(args) > 2 else 3)
    else:
        print(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
