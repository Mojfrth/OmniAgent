"""Poke the agent from the terminal.

    uv run python agentcli.py say "hello"  # put an event in the inbox
    uv run python agentcli.py inbox        # show recent events
    uv run python agentcli.py timers       # show recent timers
    uv run python agentcli.py approve ID   # approve a pending action
    uv run python agentcli.py deny ID      # deny a pending action
    uv run python agentcli.py watch        # live view of timers -> events -> outbox
"""
import sys
import time

from db import connect

db = connect()
command, args = (sys.argv[1], sys.argv[2:]) if len(sys.argv) > 1 else ("help", [])

if command == "say":
    db.execute("INSERT INTO events (source, text) VALUES ('cli', ?)", (" ".join(args),))
    print("queued")
elif command == "inbox":
    for e in db.execute("SELECT * FROM events ORDER BY id DESC LIMIT 10"):
        reply = (e["reply"] or "").replace("\n", " ")[:60]
        print(f"#{e['id']:<3} {e['status']:<10} {e['text'][:40]!r:<44} {reply}")
elif command == "timers":
    for timer in db.execute("SELECT * FROM timers ORDER BY id DESC LIMIT 10"):
        print(
            f"#{timer['id']:<3} {timer['status']:<10} "
            f"due {timer['due_at']} UTC  {timer['cron'] or '':<12} "
            f"{timer['prompt'][:50]!r}"
        )
elif command in ("approve", "deny") and args:
    status = "approved" if command == "approve" else "denied"
    changed = db.execute(
        "UPDATE approvals SET status = ? WHERE id = ? AND channel = 'cli' AND status = 'pending'",
        (status, int(args[0])),
    ).rowcount
    print(status if changed else f"no pending approval #{args[0]}")
elif command == "watch":
    # Show each stage of the timer/message pipeline in a compact live view.
    views = {
        "timers": ("SELECT id, status, time(due_at, 'localtime'), cron, prompt FROM timers", (4, 10, 9, 14, 50)),
        "events": ("SELECT id, source, status, text, reply FROM events", (4, 9, 11, 40, 40)),
        "outbox": ("SELECT id, channel, status, text FROM outbox", (4, 9, 8, 50)),
        "approvals": ("SELECT id, channel, status, request FROM approvals", (4, 9, 9, 60)),
    }
    while True:
        screen = []
        for name, (query, widths) in views.items():
            screen.append(f"── {name}")
            for row in db.execute(f"{query} ORDER BY id DESC LIMIT 4"):
                cells = [
                    str(value or "").replace("\n", " ")[:width - 1].ljust(width)
                    for value, width in zip(row, widths)
                ]
                screen.append("  " + "".join(cells))
            screen.append("")
        print("\033[H\033[2J" + "\n".join(screen), flush=True)
        time.sleep(0.5)
else:
    print(__doc__)