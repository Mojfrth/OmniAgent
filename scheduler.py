"""Turns due timers into inbox events. The agent is never called from here:
a timer is just one more thing that writes a row into `events`.

    uv run scheduler.py
"""
import time

from db import connect, next_run

db = connect()

# Harness maintenance jobs use the same timer machinery as user schedules.
for command, cron in (("/dream", "0 3 * * *"), ("/commit", "0 * * * *")):
    if not db.execute(
        "SELECT 1 FROM timers WHERE prompt = ? AND status = 'pending'", (command,)
    ).fetchone():
        db.execute(
            "INSERT INTO timers (prompt, due_at, cron) VALUES (?, ?, ?)",
            (command, next_run(cron), cron),
        )

print("scheduler: running")

while True:
    db.execute("BEGIN")  # fire + enqueue together: a crash can't lose or double a timer
    due = db.execute("""
        SELECT * FROM timers
        WHERE status = 'pending' AND due_at <= datetime('now')
        ORDER BY due_at
    """).fetchall()
    for timer in due:
        if timer["cron"]:
            # Recurring schedules stay pending and advance from the current
            # time, so a long sleep produces one catch-up run, not a flood.
            db.execute("UPDATE timers SET due_at = ? WHERE id = ?",
                       (next_run(timer["cron"]), timer["id"]))
            text = (
                f"A schedule you set has fired (timer #{timer['id']}, "
                f"{timer['cron']}): {timer['prompt']}"
            )
        else:
            db.execute("UPDATE timers SET status = 'fired' WHERE id = ?", (timer["id"],))
            text = f"A follow-up you scheduled has fired (timer #{timer['id']}): {timer['prompt']}"
        # Harness commands (for example /dream) are consumed directly by worker.py.
        if timer["prompt"].startswith("/"):
            text = timer["prompt"]
        db.execute("INSERT INTO events (source, text) VALUES ('timer', ?)",
                   (text,))
        print(f"scheduler: timer #{timer['id']} fired -> inbox   {timer['prompt']!r}")
    db.execute("COMMIT")
    time.sleep(1)