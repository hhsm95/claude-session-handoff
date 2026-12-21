## Why

Codex CLI sessions need the same portable continuity document available for Claude Code sessions.

## What Changes

- Package a Codex-specific prompt hook in the existing local marketplace.
- Generate and retrieve warm and cold handoffs from Codex rollout files.
- Reuse the existing handoff format, digest limits, redaction and retention.

## Capabilities

### New Capabilities

- `codex-handoff` provides session handoffs and project-local retrieval.

### Modified Capabilities

None.

## Impact

Adds a Codex manifest, hook and rollout adapter. Requires a Codex CLI installation with plugin and hook support.
