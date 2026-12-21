## Context

Codex CLI supplies the session ID, working directory and rollout path to its prompt hook.

## Goals / Non-Goals

- Produce a short Markdown document for a fresh session.
- List and select saved handoffs by project.
- Leave Codex compaction and cache metrics outside this change.

## Decisions

- Handle colon-prefixed prompts through `UserPromptSubmit` and block list and cold handoff commands.
- Parse rollout messages and tool calls into the shared digest representation.
- Prefer the current session for ChatGPT authentication with the OpenAI provider and save its final Markdown from the matching `Stop` hook. Use a conservative activity window for other providers and auth modes. Log measured cache usage when per-request records are available.
- Run the cold summarizer with Luna in an ephemeral `codex exec` invocation in a temporary directory, with hooks and plugins disabled.
- Store documents below the Codex home directory using the existing retention policy.

## Risks / Trade-offs

- Unknown rollout records are skipped. A synthetic fixture covers supported records and the prompt response.
- Users review the hook in Codex before first use.
