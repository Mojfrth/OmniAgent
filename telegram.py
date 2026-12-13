"""Telegram channel: messages and attachments in, agent replies out.

    In:  long-poll getUpdates -> files in agent/uploads/ and rows in `events`
    Out: pending 'telegram' rows in `outbox` -> sendMessage

    uv run telegram.py
"""
import json
import os
import re
import sys
import threading
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from agent import WORKSPACE, read_env_file
from db import DB_PATH, connect

config = {**read_env_file(".env", ".envrc"), **os.environ}
if not config.get("TELEGRAM_BOT_TOKEN"):
    sys.exit("telegram: no TELEGRAM_BOT_TOKEN. Get one from @BotFather and set it in .env")
API = f"https://api.telegram.org/bot{config['TELEGRAM_BOT_TOKEN']}"
# Only this chat may talk to the agent. Anyone can find a bot, so this matters.
CHAT_ID = int(config["TELEGRAM_CHAT_ID"]) if config.get("TELEGRAM_CHAT_ID") else None
# Which updates we've already handled. Kept on disk: Telegram only forgets an
# update once a later getUpdates call completes, so a restart would replay it.
OFFSET_FILE = DB_PATH.parent / "telegram-offset"
UPLOADS = WORKSPACE / "uploads" / "telegram"
MAX_DOWNLOAD_BYTES = 20 * 1024 * 1024


def call(method, http_timeout=10, **params):
    """Call a Bot API method with JSON params and return its result.
    A short timeout: if a connection hangs, we fail fast and retry."""
    request = urllib.request.Request(f"{API}/{method}", data=json.dumps(params).encode(),
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=http_timeout) as response:
        return json.load(response)["result"]


def attachment_info(message):
    """Return (file_id, filename) for the first supported attachment, if any."""
    if message.get("photo"):
        # Telegram lists photo sizes from smaller to larger.
        item = message["photo"][-1]
        return item["file_id"], f"photo-{item.get('file_unique_id', item['file_id'])}.jpg"

    for kind in ("document", "video", "animation", "audio", "voice", "video_note"):
        item = message.get(kind)
        if item:
            name = item.get("file_name") or f"{kind}-{item.get('file_unique_id', item['file_id'])}"
            return item["file_id"], name
    return None


def save_attachment(message):
    """Download a supported Telegram attachment into the shared agent workspace.

    Returns a relative path, None, or a short user-facing error string. Download
    size is capped, and Telegram-provided filenames are reduced to safe basenames.
    """
    attachment = attachment_info(message)
    if not attachment:
        return None
    file_id, filename = attachment

    try:
        metadata = call("getFile", file_id=file_id)
        file_path = metadata["file_path"]
        if metadata.get("file_size", 0) > MAX_DOWNLOAD_BYTES:
            return "Attachment is too large to download (limit: 20 MB)."

        safe_name = Path(filename).name
        safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", safe_name).strip("._") or "attachment"
        day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        destination_dir = UPLOADS / day
        destination_dir.mkdir(parents=True, exist_ok=True)
        destination = destination_dir / f"{message.get('message_id', 'file')}-{safe_name}"
        relative = destination.relative_to(WORKSPACE)

        request = urllib.request.Request(f"https://api.telegram.org/file/bot{config['TELEGRAM_BOT_TOKEN']}/{file_path}")
        total = 0
        with urllib.request.urlopen(request, timeout=40) as response, destination.open("wb") as output:
            while chunk := response.read(64 * 1024):
                total += len(chunk)
                if total > MAX_DOWNLOAD_BYTES:
                    output.close()
                    destination.unlink(missing_ok=True)
                    return "Attachment is too large to download (limit: 20 MB)."
                output.write(chunk)
        return relative.as_posix()
    except Exception as error:
        print(f"telegram: attachment download failed ({error})")
        return "Attachment could not be downloaded."


def receive():
    """In: wait for new messages (long polling) and put them in the inbox."""
    db = connect()  # each thread gets its own SQLite connection
    offset = int(OFFSET_FILE.read_text()) if OFFSET_FILE.exists() else 0
    while True:
        try:
            # Long poll: Telegram holds the request up to 30s until a message arrives.
            updates = call(
                "getUpdates", http_timeout=40, offset=offset, timeout=30,
                allowed_updates=["message", "callback_query"],
            )
        except Exception as error:
            print(f"telegram: receive failed ({error}), retrying")
            time.sleep(5)
            continue
        for update in updates:
            offset = update["update_id"] + 1
            OFFSET_FILE.write_text(str(offset))  # "seen", even if we crash below
            callback = update.get("callback_query")
            if callback:
                answer_approval(db, callback)
                continue
            message = update.get("message")
            if not message:
                continue
            chat_id = message["chat"]["id"]
            if chat_id != CHAT_ID:
                print(f"telegram: ignored a message from chat {chat_id}. "
                      f"If that's you, add `export TELEGRAM_CHAT_ID={chat_id}` to .envrc")
                continue
            text = message.get("text") or message.get("caption") or ""
            saved = save_attachment(message)
            if saved:
                text = f"{text}\n\nTelegram attachment saved at: {saved}".strip()
            elif saved is not None:
                text = f"{text}\n\n{saved}".strip()
            if not text:
                continue
            db.execute("INSERT INTO events (source, text) VALUES ('telegram', ?)", (text,))
            print(f"telegram: in  {text!r}")
            # 👀 = "got it". The reply comes later, through the outbox.
            call("setMessageReaction", chat_id=chat_id, message_id=message["message_id"],
                 reaction=[{"type": "emoji", "emoji": "👀"}])


def answer_approval(db, callback):
    """Record an Approve/Deny button press from the allowlisted Telegram chat."""
    callback_chat = callback.get("message", {}).get("chat", {}).get("id")
    data = callback.get("data", "")
    try:
        decision, approval_id = data.split(":", 1)
        approval_id = int(approval_id)
    except (ValueError, TypeError):
        call("answerCallbackQuery", callback_query_id=callback["id"], text="Invalid approval request")
        return
    if callback_chat != CHAT_ID or decision not in ("approved", "denied"):
        call("answerCallbackQuery", callback_query_id=callback["id"], text="Not authorized")
        return

    changed = db.execute(
        "UPDATE approvals SET status = ? WHERE id = ? AND channel = 'telegram' AND status = 'pending'",
        (decision, approval_id),
    ).rowcount
    label = "✅ Approved" if decision == "approved" else "❌ Denied"
    call("answerCallbackQuery", callback_query_id=callback["id"], text=label)
    try:
        call(
            "editMessageText",
            chat_id=CHAT_ID,
            message_id=callback["message"]["message_id"],
            text=f"{label}" if changed else "This approval request is no longer pending.",
        )
    except Exception as error:
        print(f"telegram: couldn't update approval message ({error})")
    print(f"telegram: approval #{approval_id} {decision if changed else 'already resolved'}")


def ask_approvals(db):
    """Present pending approval requests to Telegram with inline buttons."""
    if CHAT_ID is None:
        return
    for approval in db.execute("""
        SELECT * FROM approvals
        WHERE channel = 'telegram' AND status = 'pending' AND shown = 0 ORDER BY id
    """).fetchall():
        try:
            call(
                "sendMessage",
                chat_id=CHAT_ID,
                text=f"Approval request #{approval['id']}:\n{approval['request']}",
                reply_markup={"inline_keyboard": [[
                    {"text": "✅ Approve", "callback_data": f"approved:{approval['id']}"},
                    {"text": "❌ Deny", "callback_data": f"denied:{approval['id']}"},
                ]]},
            )
        except Exception as error:
            print(f"telegram: approval send failed ({error}), will retry")
            continue
        db.execute("UPDATE approvals SET shown = 1 WHERE id = ?", (approval["id"],))
        print(f"telegram: asked approval #{approval['id']}")


def deliver():
    """Out: send pending outbox rows, and show 'typing…' while the agent works."""
    db = connect()
    last_typing = 0
    while True:
        for message in db.execute("""
            SELECT * FROM outbox WHERE channel = 'telegram' AND status = 'pending' ORDER BY id
        """).fetchall():
            try:
                text = message["text"]
                for start in range(0, len(text), 4000):  # Telegram's limit is 4096 chars
                    call("sendMessage", chat_id=CHAT_ID, text=text[start:start + 4000])
            except Exception as error:
                print(f"telegram: send failed ({error}), will retry")
                break  # it stays 'pending', so the next loop tries again
            db.execute("UPDATE outbox SET status = 'sent' WHERE id = ?", (message["id"],))
            print(f"telegram: out {message['text'][:60]!r}")

        ask_approvals(db)

        busy = db.execute("""
            SELECT 1 FROM events WHERE source = 'telegram' AND status = 'processing'
        """).fetchone()
        if busy and time.time() - last_typing > 4:  # the indicator lasts ~5s
            try:
                call("sendChatAction", chat_id=CHAT_ID, action="typing")
            except Exception:
                pass
            last_typing = time.time()
        time.sleep(1)


if CHAT_ID is None:
    print("telegram: TELEGRAM_CHAT_ID not set. Message the bot and I'll print your chat id.")
threading.Thread(target=receive, daemon=True).start()
print("telegram: running")
deliver()