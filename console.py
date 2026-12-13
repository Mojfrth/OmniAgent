"""The console channel: delivers the agent's replies to this terminal.

    uv run console.py
"""
import time

from db import connect

db = connect()
print("console: waiting for replies...")

while True:
    # Deliver every pending message for this channel, oldest first.
    for message in db.execute("""
        SELECT * FROM outbox WHERE channel = 'cli' AND status = 'pending' ORDER BY id
    """).fetchall():
        print(f"\nagent> {message['text']}")
        db.execute("UPDATE outbox SET status = 'sent' WHERE id = ?", (message["id"],))

    # Approval is a separate, explicit decision; the MCP call waits until the
    # person answers from another terminal with agentcli.py approve/deny.
    for approval in db.execute("""
        SELECT * FROM approvals
        WHERE channel = 'cli' AND status = 'pending' AND shown = 0 ORDER BY id
    """).fetchall():
        print(
            f"\napproval #{approval['id']}: {approval['request']}\n"
            f"  approve: uv run python agentcli.py approve {approval['id']}\n"
            f"  deny:    uv run python agentcli.py deny {approval['id']}"
        )
        db.execute("UPDATE approvals SET shown = 1 WHERE id = ?", (approval["id"],))
    time.sleep(0.5)