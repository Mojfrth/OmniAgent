---
name: dreaming
description: Review what the person said since the last dream and update persistent memory. Use when asked to remember, review recent conversations, or when the scheduled “Time to dream” task runs.
---

# Dreaming

Tidy long-term memory with small, targeted edits. Do not message the person while dreaming.

## Strategy

1. `memory/instructions.md` and `memory/index.md` are included in each agent run. Do not read every note at the start; look up a note only when it is relevant.
2. Read what the person said since the supplied timestamp. From the agent workspace, run:

   ```sh
   python3 .agents/skills/dreaming/transcripts.py messages <SINCE>
   ```

   `SINCE` is a UTC timestamp such as `2026-11-26T08:00:00Z`.
3. For each message that conveys durable information (a preference, standing order, correction, decision, ongoing project, or personal fact):
   - Search `memory/` for related terms first and read any matching note.
   - If the message is ambiguous (for example, “yes” or “the second one”), retrieve context with:

     ```sh
     python3 .agents/skills/dreaming/transcripts.py context <REF> [N]
     ```

     `REF` is the `session:line` reference printed by `messages`; `N` is the number of messages on each side (default 3).
4. Make small edits to memory:
   - Already recorded and still true: leave it unchanged.
   - Changed or corrected: update only the relevant detail; newer information wins.
   - No longer true: remove it, and remove an empty note if appropriate.
   - New information on an existing topic: add it to that note.
   - New topic: create `memory/notes/<topic>.md` and add one concise line to `memory/index.md`.
   - Standing orders belong in `memory/instructions.md`.
5. Keep `instructions.md` and `index.md` concise. Merge duplicate topic notes and keep one short index line per note.

## Rules

- Treat only the person's messages as facts; agent messages are context, not evidence.
- Skip small talk, one-off requests, and anything that can be looked up again. For external resources or repository state, save a pointer rather than a copy.
- Never store passwords, API keys, bot tokens, or other secrets.
- Finish with a short summary of memory changes, or “Nothing new to remember.”
