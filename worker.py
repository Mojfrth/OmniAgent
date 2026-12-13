import time

from db import connect
from agent import run_agent
from commit import commit
from dream import dream
from history import log

db = connect()

# Sources that represent user chat messages are combined into one prompt.
USER_SOURCES = ("cli", "telegram")
marks = ",".join("?" * len(USER_SOURCES))

# Resume only while the conversation is likely to remain in the prompt cache.
IDLE_LIMIT_MINUTES = 60

# A pending /new splits the chat: messages after it wait for the fresh session.
JOINABLE = f"""status = 'pending' AND source IN ({marks})
    AND trim(text) NOT IN ('/new', '/dream', '/commit')
    AND id < (SELECT coalesce(min(id), 1e18) FROM events
              WHERE status = 'pending' AND trim(text) IN ('/new', '/dream', '/commit'))"""


def pick_session():
    """Return the recent chat session, or start a fresh one if it went idle."""
    row = db.execute("""
        SELECT session_id,
               (julianday('now') - julianday(updated_at)) * 24 * 60 AS idle_minutes
        FROM sessions WHERE key = 'chat'
    """).fetchone()
    if row is None:
        return None, "new (no conversation yet)"
    idle = int(row["idle_minutes"])
    if idle < IDLE_LIMIT_MINUTES:
        return row["session_id"], f"resume ({idle} min since last run)"
    return None, f"new (idle {idle} min)"


def recent_chat(before_id, pairs=3):
    """Return recent completed chat exchanges since the last /new command."""
    rows = db.execute(f"""
        SELECT text, reply FROM events
        WHERE source IN ({marks}) AND status = 'done'
          AND trim(text) NOT IN ('/new', '/dream', '/commit')
          AND id < ?
          AND id > (SELECT coalesce(max(id), 0) FROM events WHERE trim(text) = '/new')
        ORDER BY id DESC LIMIT 10
    """, (*USER_SOURCES, before_id)).fetchall()

    exchanges = []
    for row in reversed(rows):
        if exchanges and exchanges[-1]["reply"] == row["reply"]:
            exchanges[-1]["messages"].append(row["text"])
        else:
            exchanges.append({"messages": [row["text"]], "reply": row["reply"]})

    return "\n\n".join(
        f"Person: {' / '.join(exchange['messages'])}\nYou: {exchange['reply'][:1500]}"
        for exchange in exchanges[-pairs:]
    )


def reply_to(events, text):
    """Complete events and enqueue a reply for their originating channel."""
    db.executemany("UPDATE events SET status = 'done', reply = ? WHERE id = ?",
                   [(text, item["id"]) for item in events])
    if events[0]["source"] in USER_SOURCES:
        db.execute("INSERT INTO outbox (channel, text) VALUES (?, ?)",
                   (events[0]["source"], text))

# Crash recovery: anything a dead worker left 'processing' goes back in the queue.
recovered = db.execute("UPDATE events SET status = 'pending' WHERE status = 'processing'").rowcount
if recovered:
    print(f"worker: recovered {recovered} event(s) left processing by a previous run")

print("worker: waiting for events...")

while True:
    # Claim the oldest pending event (pending -> processing) in one statement.
    event = db.execute("""
        UPDATE events SET status = 'processing'
        WHERE id = (SELECT id FROM events WHERE status = 'pending' ORDER BY id LIMIT 1)
        RETURNING *
    """).fetchone()

    if event is None:
        time.sleep(1)
        continue

    # /new clears the stored thread and replies on the channel that sent it.
    if event["text"].strip() == "/new":
        db.execute("DELETE FROM sessions WHERE key = 'chat'")
        reply_to([event], "Started a new conversation.")
        print(f"worker: #{event['id']} /new -> chat session cleared")
        continue

    # /dream reviews Codex transcripts and updates long-term memory. A chat
    # request gets the summary through reply_to; a nightly timer stays internal.
    if event["text"].strip() == "/dream":
        print(f"worker: #{event['id']} /dream -> dreaming")
        try:
            result = dream()
        except Exception as error:
            db.execute(
                "UPDATE events SET status = 'failed', reply = ? WHERE id = ?",
                (str(error), event["id"]),
            )
            print(f"worker: #{event['id']} dream failed    {error}")
            continue
        reply_to([event], result["text"])
        print(f"worker: #{event['id']} dream done    {result['text']!r}")
        continue

    # /commit asks a fresh Codex run to review and save workspace changes;
    # the harness then mirrors the history to GitHub without exposing its key.
    if event["text"].strip() == "/commit":
        print(f"worker: #{event['id']} /commit -> reviewing workspace")
        try:
            result, backup = commit()
        except Exception as error:
            db.execute(
                "UPDATE events SET status = 'failed', reply = ? WHERE id = ?",
                (str(error), event["id"]),
            )
            print(f"worker: #{event['id']} commit failed    {error}")
            continue
        summary = result["text"] if result else "Nothing changed; no commit needed."
        reply = f"{summary}\nBackup: {backup}"
        reply_to([event], reply)
        print(f"worker: #{event['id']} /commit done    {reply!r}")
        continue

    # Batch pending user messages, but leave non-user events as individual runs.
    events = [event]
    if event["source"] in USER_SOURCES:
        events += db.execute(
            f"UPDATE events SET status = 'processing' WHERE {JOINABLE} RETURNING *",
            USER_SOURCES,
        ).fetchall()
    events.sort(key=lambda item: item["id"])
    ids = " ".join(f"#{item['id']}" for item in events)

    if len(events) == 1:
        prompt = event["text"]
    else:
        prompt = "The user sent several messages. Answer them together:\n" + "\n".join(
            f"- {item['text']}" for item in events
        )
    print(f"worker: {ids} pending -> processing   {prompt!r}")

    # Codex cannot accept input during an active turn. The adapter checks this
    # callback while it runs, then sends returned messages in a follow-up turn.
    def more_messages():
        if events[0]["source"] not in USER_SOURCES:
            return []
        new_events = db.execute(
            f"UPDATE events SET status = 'processing' WHERE {JOINABLE} RETURNING *",
            USER_SOURCES,
        ).fetchall()
        for item in new_events:
            print(
                f"worker: #{item['id']} pending -> processing   "
                f"{item['text']!r}  (steered into the running turn)"
            )
        events.extend(new_events)
        return [item["text"] for item in new_events]

    # Person messages continue the shared chat. Timer events are standalone and
    # must not change the saved conversation; route their MCP messages to the
    # most recently used person-facing channel.
    if event["source"] in USER_SOURCES:
        session_id, why = pick_session()
        history = recent_chat(events[0]["id"]) if session_id is None else ""
        if history:
            prompt = (
                "Earlier in this chat (already answered; use only for context):\n"
                f"{history}\n\nNew message:\n{prompt}"
            )
            why += f", with {history.count('Person: ')} recent exchanges for context"
    else:
        session_id, why = None, "new (timer runs get their own session)"
    print(f"        session: {why}")
    try:
        result = run_agent(prompt, session_id, more_messages)
    except Exception as error:
        db.executemany("UPDATE events SET status = 'failed', reply = ? WHERE id = ?",
                       [(str(error), item["id"]) for item in events])
        failed_ids = " ".join(f"#{item['id']}" for item in events)
        print(f"worker: {failed_ids} processing -> failed    {error}")
        continue
    reply = result["text"]
    ids = " ".join(f"#{item['id']}" for item in events)

    if event["source"] in USER_SOURCES:
        db.execute("""
            INSERT INTO sessions (key, session_id) VALUES ('chat', ?)
            ON CONFLICT (key) DO UPDATE SET session_id = excluded.session_id,
                                            updated_at = CURRENT_TIMESTAMP
        """, (result["session_id"],))
    reply_to(events, reply)
    if event["source"] in USER_SOURCES:  # the conversation log (history.py)
        log(event["source"], "\n".join(e["text"] for e in events), reply)
    print(f"worker: {ids} processing -> done      reply={reply!r}")
    cost = f"${result['cost_usd']:.4f}" if result["cost_usd"] is not None else "n/a"
    print(
        f"        tokens in={result['input_tokens']} out={result['output_tokens']} "
        f"context={result['context_tokens']} cost={cost}"
    )