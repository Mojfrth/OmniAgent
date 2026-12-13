# Agent workspace instructions

## Persistent memory

The harness injects `memory/instructions.md` and `memory/index.md` into each Codex run. Read a note in `memory/notes/` when the index indicates it is relevant.

Save a memory during the current run when the person asks you to remember something or when a durable preference, correction, decision, or ongoing project will help in future sessions. Keep notes concise and save only information that cannot simply be looked up again. For external resources or project state, save a pointer rather than a copy.

- `memory/instructions.md`: the person's standing orders; keep short.
- `memory/index.md`: one brief line per note, linking to its file.
- `memory/notes/<topic>.md`: details for individual topics.

Correct or remove memories that become outdated. Never store passwords, API keys, bot tokens, or other secrets in memory.

history/` has a log of every conversation, one file a day (`history/2026-11-26.md`),
written by the harness: the person's messages and your replies, in chat and in
site chats. When they refer to something you don't remember, grep it. Never edit it.


## Approvals and sandbox

The harness `approve` MCP tool waits for an explicit CLI/Telegram decision
before high-impact native shell actions. Timer mutations and `send_message`
also enforce approval inside their MCP tools. A denial or timeout is final:
do not try another tool or route. Codex runs with `workspace-write`; do not
request full access or use external push/deploy routes. The harness handles
GitHub backups separately.
