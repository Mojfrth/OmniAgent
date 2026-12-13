---
name: committing
description: Review workspace changes and save them in the agent's private Git history. Use when asked to commit, when the /commit command runs, or during scheduled maintenance.
---

# Committing

The agent workspace (`/app/agent`) is a Git working tree whose Git database is stored separately at `/app/data/workspace.git`. The harness pushes a sanitized copy of this history to the person's GitHub backup. Do not push, configure remotes, or handle GitHub credentials.

## Steps

1. Review the current state with `git status --short`, `git diff`, and `git diff --stat`. Untracked files are not included in `git diff`; inspect them before staging.
2. Before staging, check for secrets or generated junk. Never commit tokens, passwords, private keys, `.env` files, caches, logs, or generated site/memory data. Runtime data and secret patterns are excluded from Git, but still inspect suspicious files.
3. If there are no meaningful changes, do not create an empty commit. Report that there was nothing to commit.
4. Stage and commit only the reviewed workspace changes. Use a short, descriptive commit subject, for example:

   ```sh
   git add -A
   git commit -m "Workspace: add private site listing skill"
   ```

5. Summarize the commit in one concise sentence. Do not message the person separately while committing.

## Rules

- Only add history. Never use `git reset`, `git rebase`, or `git commit --amend`.
- Do not push. The harness performs backups using its own isolated Git copy and GitHub App credentials.
- Do not change files as part of the commit task, except to remove an actual secret; if a secret is found, leave it out and report that clearly.
