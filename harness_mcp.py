"""Harness MCP tools for messaging the person and scheduling follow-ups.
This separate service owns database access; the isolated Codex runner connects
to it over Streamable HTTP.
"""
import os
import asyncio
import json
from datetime import datetime, timedelta, timezone

from croniter import croniter
from mcp.server.mcpserver import MCPServer

from db import DB_TIME, connect, last_channel, next_run

server = MCPServer("harness")
MAX_SCHEDULES = 10
APPROVAL_TIMEOUT = 300


def local(utc_text):
    """Format a SQLite UTC timestamp in the machine's local timezone."""
    utc = datetime.strptime(utc_text, DB_TIME).replace(tzinfo=timezone.utc)
    return utc.astimezone().strftime("%a %d %b %H:%M")


def approval_request_text(tool_name, tool_input):
    """Return a short, readable summary for the person to approve or deny."""
    if tool_name == "Bash":
        summary = str(tool_input.get("description") or tool_input.get("command") or "Run a command")
    else:
        summary = json.dumps(tool_input, ensure_ascii=False, sort_keys=True)
    return f"Allow {tool_name}? {summary}"[:1500]


async def request_approval(tool_name, tool_input):
    """Ask on the last-used channel and wait for an explicit decision."""
    db = connect()
    try:
        request = approval_request_text(tool_name, tool_input)
        approval_id = db.execute(
            "INSERT INTO approvals (channel, request) VALUES (?, ?) RETURNING id",
            (last_channel(db), request),
        ).fetchone()["id"]
    finally:
        db.close()

    deadline = asyncio.get_running_loop().time() + APPROVAL_TIMEOUT
    while asyncio.get_running_loop().time() < deadline:
        await asyncio.sleep(1)
        db = connect()
        try:
            row = db.execute("SELECT status FROM approvals WHERE id = ?", (approval_id,)).fetchone()
            status = row["status"] if row else "expired"
            if status != "pending":
                break
        finally:
            db.close()
    else:
        status = "expired"
        db = connect()
        try:
            db.execute(
                "UPDATE approvals SET status = 'expired' WHERE id = ? AND status = 'pending'",
                (approval_id,),
            )
        finally:
            db.close()

    return status == "approved", approval_id, status


def expire_abandoned_approvals():
    """Fail closed for requests whose waiting MCP process died on restart."""
    db = connect()
    try:
        db.execute("UPDATE approvals SET status = 'expired' WHERE status = 'pending'")
    finally:
        db.close()


@server.tool()
async def approve(tool_name: str, input: dict, tool_use_id: str | None = None) -> dict:
    """Ask the person to approve an action, then return allow/deny to the agent.

    Use before high-impact shell actions such as publishing, deployment,
    contacting an external service, or changing files outside the workspace.
    """
    allowed, approval_id, status = await request_approval(tool_name, input)
    if allowed:
        return {"behavior": "allow", "updatedInput": input}
    reason = "The person denied this action." if status == "denied" else "The approval request expired."
    return {"behavior": "deny", "message": f"{reason} Do not retry another way. (approval #{approval_id})"}


@server.tool()
async def send_message(text: str) -> str:
    """Send the person a chat message right now, in the middle of your turn.
    Your final message is delivered anyway, so don't use this to repeat it.
    Use it sparingly: e.g. a short heads-up before a task that will take a while."""
    allowed, approval_id, status = await request_approval("send_message", {"text": text})
    if not allowed:
        return f"not sent: approval {status} (request #{approval_id})"
    db = connect()
    try:
        db.execute(
            "INSERT INTO outbox (channel, text) VALUES (?, ?)",
            (last_channel(db), text),
        )
    finally:
        db.close()
    return "sent"


@server.tool()
async def set_followup(
    prompt: str,
    in_minutes: float | None = None,
    at: str | None = None,
) -> str:
    """Schedule a future follow-up as a fresh agent run.

    Give either in_minutes, or at as a local datetime like '2026-12-13 18:00'.
    Make prompt self-contained because the future run starts a new conversation.
    """
    if at:
        try:
            due = datetime.fromisoformat(at)
        except ValueError:
            return "error: at must be a datetime like YYYY-MM-DD HH:MM"
        if due.tzinfo is None:
            due = due.astimezone()  # interpret naive values in local time
        due = due.astimezone(timezone.utc)
    elif in_minutes is not None:
        if in_minutes <= 0:
            return "error: in_minutes must be greater than zero"
        due = datetime.now(timezone.utc) + timedelta(minutes=in_minutes)
    else:
        return "error: provide in_minutes or at"

    if due <= datetime.now(timezone.utc):
        return "error: that time has already passed"
    if due.microsecond:
        due = (due + timedelta(seconds=1)).replace(microsecond=0)

    allowed, approval_id, status = await request_approval(
        "set_followup", {"prompt": prompt, "due_at": local(due.strftime(DB_TIME))}
    )
    if not allowed:
        return f"not scheduled: approval {status} (request #{approval_id})"

    db = connect()
    try:
        timer = db.execute(
            "INSERT INTO timers (prompt, due_at) VALUES (?, ?) RETURNING *",
            (prompt, due.strftime(DB_TIME)),
        ).fetchone()
    finally:
        db.close()
    return f"timer #{timer['id']} set for {local(timer['due_at'])}"


@server.tool()
def list_timers() -> str:
    """List pending one-time follow-ups and recurring schedules."""
    db = connect()
    try:
        timers = db.execute(
            "SELECT * FROM timers WHERE status = 'pending' ORDER BY due_at"
        ).fetchall()
    finally:
        db.close()
    return "\n".join(
        f"#{timer['id']} next {local(timer['due_at'])}"
        + (f" (repeats: {timer['cron']})" if timer["cron"] else "")
        + f": {timer['prompt']}"
        for timer in timers
    ) or "no timers"


@server.tool()
async def cancel_timer(timer_id: int) -> str:
    """Cancel a pending follow-up or stop a recurring schedule."""
    db = connect()
    try:
        timer = db.execute(
            "SELECT id, prompt, due_at, cron FROM timers WHERE id = ? AND status = 'pending'",
            (timer_id,),
        ).fetchone()
    finally:
        db.close()
    if not timer:
        return f"no pending timer #{timer_id}"
    allowed, approval_id, status = await request_approval(
        "cancel_timer", {"timer_id": timer_id, "prompt": timer["prompt"]}
    )
    if not allowed:
        return f"not cancelled: approval {status} (request #{approval_id})"
    db = connect()
    try:
        cancelled = db.execute(
            "UPDATE timers SET status = 'cancelled' WHERE id = ? AND status = 'pending'",
            (timer_id,),
        ).rowcount
    finally:
        db.close()
    return f"timer #{timer_id} cancelled" if cancelled else f"no pending timer #{timer_id}"


@server.tool()
async def create_schedule(cron: str, prompt: str) -> str:
    """Run prompt repeatedly on a five-field cron schedule in local time.

    Examples: '0 8 * * *' for every day at 08:00, or '0 9 * * 1' for Mondays
    at 09:00. Each run starts a fresh session; make the prompt self-contained.
    """
    if not croniter.is_valid(cron):
        return f"error: {cron!r} is not a valid cron expression"

    allowed, approval_id, status = await request_approval(
        "create_schedule", {"cron": cron, "prompt": prompt}
    )
    if not allowed:
        return f"not scheduled: approval {status} (request #{approval_id})"

    db = connect()
    try:
        count = db.execute(
            "SELECT count(*) FROM timers WHERE cron IS NOT NULL AND status = 'pending'"
        ).fetchone()[0]
        if count >= MAX_SCHEDULES:
            return f"error: already {count} schedules. Cancel one first (list_timers)."
        timer = db.execute(
            "INSERT INTO timers (prompt, due_at, cron) VALUES (?, ?, ?) RETURNING *",
            (prompt, next_run(cron), cron),
        ).fetchone()
    finally:
        db.close()
    return f"schedule #{timer['id']} set ({cron}), first run {local(timer['due_at'])}"


if __name__ == "__main__":
    expire_abandoned_approvals()
    server.run(
        transport="streamable-http",
        host=os.environ.get("MCP_HOST", "127.0.0.1"),
        port=int(os.environ.get("MCP_PORT", "8001")),
    )