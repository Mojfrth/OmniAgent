<h1 align="center">Aevora — Your Always-On Personal Agent</h1>

<p align="center"><strong>Your AI. Your server. Your rules.</strong><br>
A self-hosted, Telegram-first personal agent powered by Codex CLI.</p>

<p align="center">
  <img alt="Self-hosted" src="https://img.shields.io/badge/Self--hosted-Yes-22c55e?style=for-the-badge">
  <img alt="Interface" src="https://img.shields.io/badge/Interface-Telegram-229ED9?style=for-the-badge&logo=telegram&logoColor=white">
  <img alt="AI runtime" src="https://img.shields.io/badge/AI-Codex_CLI-7c3aed?style=for-the-badge">
  <img alt="Runtime" src="https://img.shields.io/badge/Runtime-Docker-2496ED?style=for-the-badge&logo=docker&logoColor=white">
</p>

<p align="center"><em>A personal assistant that can answer questions, work with files, schedule tasks, and create useful pages from a Telegram chat.</em></p>

## What is Aevora?

Aevora is an always-on personal AI agent harness that runs on your own machine or server, in the same family of self-hosted assistants as OpenClaw, Hermes, Muse, and Grokbot. The harness coordinates agent sessions, tools, approvals, memory, and scheduled work; Codex CLI is the current agent runtime. Telegram is its main interface. A message enters a small event queue, a worker starts an agent turn, and the result is sent back to you.

The goal is to make your own server feel like a useful personal AI workspace: available when you need it, able to work with files, and extensible with tools that you choose to add.

## Why build it?

Most chat assistants stop at the reply. Aevora connects chat to a persistent workspace and a few services that can act on your behalf:

- **Available from your phone:** talk to it through Telegram.
- **Runs in your environment:** keep the workspace and runtime state on your machine or server.
- **Works with files:** ask Codex to inspect or update files in its agent workspace.
- **Supports persistent workflows:** schedule one-time reminders and recurring tasks.
- **Produces useful artifacts:** create private web pages, reports, and code files.
- **Extensible:** add tools and integrations as you need them.

## How it works

The services have separate jobs. The worker coordinates events, the runner launches Codex, and the harness MCP service owns shared state and approval decisions.

| Service or component | Responsibility |
| --- | --- |
| `telegram` | Receives authorized Telegram messages and attachments; sends replies and approval buttons. |
| `worker` | Claims queued events, calls the runner, records replies, and updates the chat session. |
| `runner` | Runs Codex CLI in the agent workspace. It is the only service given the model API key. |
| `mcp` | Provides agent tools for messages, follow-ups, schedules, timer management, and approvals. |
| `scheduler` | Turns due timers into inbox events for the worker. |
| `console` | Displays replies and approval requests for the terminal channel. |
| `sites` | Serves pages from `agent/sites/` on localhost. |
| `secrets` | Provides a localhost page for storing and managing external service keys. |
| SQLite | Persists inbox, outbox, timers, approvals, and conversation session state. |

```mermaid
flowchart TD
    U[You in Telegram] --> TG[Telegram service]
    TG --> DB[(SQLite event queue)]
    DB --> W[Worker]
    W --> R[Codex runner]
    R <--> M[Harness MCP tools]
    M <--> DB
    R --> A[Agent workspace]
    A --> P[Private sites service]
    P --> B[Your browser]
    W --> DB
    DB --> TG
    S[Scheduler] --> DB
```

1. Telegram records an incoming message as an event.
2. The worker claims the event and asks the runner to start a Codex turn.
3. Codex works in the agent workspace and can call the configured MCP tools.
4. The worker saves the reply and the Telegram service delivers it.
5. For a reminder, the scheduler adds a timer event to the same queue.

## Features

### Telegram chat

Send the bot a message to ask a question, delegate a task, or request a file or page. The configured chat ID is allowlisted; messages from other chats are ignored.

### Codex workspace

Codex runs with `workspace-write` sandboxing and the working directory `agent/`. Its private Git database and Codex home are stored in separate Docker volumes. The runner is not published as a host port.

### Reminders and schedules

Ask for a one-time follow-up or recurring schedule in natural language. The agent asks for approval before it creates, cancels, or changes a schedule. Timezone-aware scheduling uses the `TZ` setting.

The scheduler also seeds the built-in `/dream` daily and `/commit` hourly maintenance jobs when they are not already pending.

### Persistent memory and dreaming

An early challenge was that a fresh agent session does not automatically remember earlier conversations. Aevora addresses this with a small persistent memory system inspired by Anthropic's [article on agent memory and “dreaming”](https://www.anthropic.com/research/components-of-agent-memory): an offline pass reviews recent conversations and reorganizes useful information into concise notes.

- `agent/history/` keeps dated conversation transcripts for later review.
- `agent/memory/instructions.md` and `agent/memory/index.md` are short files loaded into each run.
- Topic notes under `agent/memory/notes/` are looked up only when relevant.
- `/dream` starts a fresh run that reviews the person's messages since the last dream, updates durable preferences or project facts, and corrects outdated notes. It skips small talk and secrets.
- A daily scheduled `/dream` keeps the memory current. The always-loaded files have size limits so they do not crowd every conversation's context.

This is a lightweight implementation of the dreaming idea using local transcripts and Markdown files; it does not copy Anthropic's internal systems.

### Private pages

Ask the agent to create a page in `agent/sites/<name>/index.html`. While the services are running, it is available at:

```text
http://127.0.0.1:8080/<name>/
```

The sites service binds to localhost and mounts generated pages read-only. These pages are instance data and are excluded from Git and the Docker build context by default.

### Telegram attachments

Image upload is implemented: the Telegram service accepts photos and common document, video, and audio attachments, saves them under `agent/uploads/`, and includes the saved path with the message. Downloads are limited to 20 MB. Whether Codex can interpret a particular file depends on the file type and the selected model's tools.

### Secrets

Open `http://127.0.0.1:8081/` to add or remove external API keys. Secret values live in a dedicated Docker volume and are not passed to Codex as general environment variables. Use `with-secrets` to expose a key only to a specific command.

### Approvals

High-impact tools can request a decision through the active channel. Telegram users receive approve/deny buttons; the console channel prints commands for approving or denying a request. A denied or expired action must not be retried through another route.

### Workspace backup to GitHub

An optional private GitHub App can back up the **agent workspace** to one private repository. The agent commits workspace changes; the harness makes a separate safe copy and pushes it with a short-lived installation token. The app's private key is stored outside the agent workspace.

This backup does not publish Aevora's application source code or conversation history. Push the application repository separately if you want it on GitHub.

## Configuration

`.env.example` lists the supported Compose settings. Put real credentials in `.env`; do not commit them.

| Setting | Purpose |
| --- | --- |
| `OPENAI_API_KEY` | Authenticates Codex in the runner. |
| `TELEGRAM_BOT_TOKEN` | Authenticates the Telegram bot. |
| `TELEGRAM_CHAT_ID` | Restricts which Telegram chat can use the bot. |
| `AGENT_HOST_GID` | Gives the runner and worker group write access to host-mounted workspace data. |
| `TZ` | Sets the container timezone; Compose defaults to UTC. |
| `CODEX_MODEL` | Optional model override for Codex runs. |
| `SITES_URL`, `SECRETS_URL` | Optional URLs the agent uses to refer to the local services. |

## GitHub setup

Create an empty private repository for the agent workspace backup, then run:

```sh
docker compose --profile setup run --rm --service-ports github-setup
```

Open `http://localhost:8090/` and follow the setup page. Install the generated private GitHub App only on the backup repository.

The Aevora source folder is separate. To publish it, create a GitHub repository for the application source and configure that repository's Git remote independently. Review the staged files before committing. `.gitignore` controls Git; `.dockerignore` separately controls what enters Docker builds.

## Data and operations

Compose stores runtime state in named volumes: the shared SQLite database, Codex home, workspace Git history, and secrets. The live agent workspace is bind-mounted from `agent/` in this project folder.

```sh
docker compose down       # stop services; retain volumes
docker compose up -d      # start them again
```

`docker compose down -v` also deletes the named volumes and the data stored in them.

## Security

- Keep `.env`, API keys, bot tokens, private keys, and runtime data out of Git.
- The runner receives the model key; the Telegram service receives the bot token.
- The runner has extra Linux capabilities and relaxed outer Docker seccomp/AppArmor settings so Codex can create its own Bubblewrap sandbox. These settings are limited to the runner service; keep it isolated and do not publish its port.
- Ports `8080`, `8081`, and `8090` bind to localhost. Do not expose these pages publicly without adding suitable authentication and access controls.
- Telegram authorization is based on the configured chat ID. Use a private bot and keep the allowlist set.
- Treat uploaded files as untrusted input; the handler caps downloads at 20 MB and stores them as files rather than executing them.

### Human approval for risky actions

The harness is designed to stop sensitive actions for a human decision:

- Sending a message, creating or cancelling a timer, and creating a recurring schedule call the approval check in the MCP server. The tool waits for an explicit approve or deny; a timeout expires the request.
- Telegram presents approval buttons. The terminal channel prints `agentcli.py approve ID` and `agentcli.py deny ID` commands.
- When an action is denied or the request expires, the tool returns a denial and instructs the agent not to try another route.
- Normal file work stays inside Codex's `workspace-write` sandbox. The agent instructions require it to request approval through the harness before high-impact shell actions such as publishing, deployment, contacting external services, or changing data outside the workspace.

**Approval boundary:** the timer and messaging MCP tools enforce approval in code. High-impact native shell actions depend on the agent calling the approval tool as instructed; Codex's own interactive approval prompt is disabled because runs are unattended. This is not a universal command-level block. Keep the runner isolated, do not enable unrestricted access, and review any approval request before accepting it.

## Future scope

These are possible next steps; they are not implemented in the current version.

- **Connect more MCP servers:** configure additional MCP tools for services such as calendars, project trackers, or other APIs. Give each integration only the credentials and permissions it needs, and require approval for writes.
- **Delegate work to specialist agents:** add an orchestrator that can assign independent research, planning, or coding tasks to focused agents, then collect and review their results.
- **Add webhooks:** create an authenticated webhook receiver that verifies each provider's signature, rejects unknown senders, deduplicates events, and queues accepted events for the existing worker and agent flow.

The current design already has the main pieces these extensions can build on: an event queue, a worker, an MCP harness, a Codex runner, and a persistent memory workspace.

## Quick start

### Requirements

- Docker Desktop or Docker Engine with Docker Compose v2.
- An OpenAI API key for Codex.
- A Telegram bot token and your Telegram chat ID.

### Configure and start

1. Copy the example settings and edit the new `.env` file:

   ```sh
   cp .env.example .env
   ```

   Set `OPENAI_API_KEY` and `TELEGRAM_BOT_TOKEN`. If you do not know your Telegram chat ID yet, leave `TELEGRAM_CHAT_ID` blank for now.

2. Set `AGENT_HOST_GID` in `.env` to the host's primary group ID. macOS commonly uses `20`; on Linux, get the value with `id -g`.

3. Build and start the services:

   ```sh
   docker compose up -d --build
   ```

4. Send a message to the Telegram bot. If the chat ID is blank or incorrect, find the ID reported in the Telegram logs, put it in `.env`, and recreate the service:

   ```sh
   docker compose logs telegram
   docker compose up -d --force-recreate telegram
   ```

5. Check service health and logs:

   ```sh
   docker compose ps
   docker compose logs -f worker runner telegram
   ```

To send a message from a terminal, queue one with:

```sh
docker compose exec worker uv run python agentcli.py say "Hello"
```

Then view the console reply with `docker compose logs -f console`.
