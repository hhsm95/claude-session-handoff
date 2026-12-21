# Instructions for Codex

This repository maintains a session handoff plugin for Claude Code and Codex CLI.
See [CONTRIBUTING.md](CONTRIBUTING.md) for the development workflow and
[README.md](README.md) for installation and command usage.

## Repository layout

- Plugin manifests live in `.claude-plugin/` and `.codex-plugin/`. Each client
  has its own hook configuration and entry point in `hooks/`.
- `src/session_handoff/` contains transcript adapters, digest generation, and
  shared storage.
- `tests/` uses synthetic transcripts. Keep real session content out of the
  repository.
- `openspec/` documents behavioral contracts and changes.

## Behavioral contracts

- The prompt hook blocks cold handoff and listing commands even when they fail.
  Ordinary prompts pass through unchanged.
- In Codex, a warm handoff uses the current session. The `Stop` hook saves the
  summary from the turn that requested it. Cold mode runs GPT-6 Luna in an
  ephemeral session. Collect metrics only from the requesting turn.
- Support Python 3.11 and later and use only the standard library at runtime.
  Keep mypy in strict mode, use explicit imports, and centralize messages in
  `constants.py`. Use logging for diagnostics and reserve stdout for the hook
  protocol.

## Verification

Run `task check` or the equivalent commands `uv run ruff check .`,
`uv run ruff format --check .`, `uv run mypy`, and `uv run pytest -q`.
For OpenSpec changes, run `openspec validate <id> --strict`.
