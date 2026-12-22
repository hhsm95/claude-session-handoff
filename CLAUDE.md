# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

Plugin for Claude Code and Codex CLI that turns a long session into a short Markdown handoff for a
fresh session. See `README.md` for user-facing behavior, `CONTRIBUTING.md` for rules, and
`AGENTS.md` for the Codex-side contracts.

## Commands

```bash
uv sync                                   # dev tools from uv.lock
task check                                # ruff check + ruff format --check + mypy + pytest (what CI runs)
task lint:fix                             # ruff --fix + ruff format
uv run pytest -q tests/test_mode.py       # one file
uv run pytest -q tests/test_mode.py -k warm   # one test by name
task dev                                  # claude --plugin-dir . (TARGET=/abs/path to start elsewhere)
openspec validate <change-id> --strict    # after editing an OpenSpec change
```

CI runs `task check` on Linux, macOS and Windows.

## Architecture

**Entry points.** `hooks/hooks.json` (Claude Code) wires `UserPromptSubmit`, `PostToolUse`
(matcher `Skill`), `PreCompact`, `PostCompact` and `Stop` to `hooks/run.py`. `hooks/codex.json`
wires Codex's hooks to `hooks/run_codex.py` → `session_handoff.codex_hook`. The `commands/*.md` files only exist so the
slash commands autocomplete; the hook intercepts them before the model sees them. The exception is
`commands/handoff.md`: the model may load it when the user asks for a handoff in their own words.

**`hooks/run.py` must stay import-free and old-grammar (3.6+).** It puts `src/` on `sys.path` and
imports the package lazily, so that if Python is too old or the package fails to load it can still
block `/handoff`, `/savings` and `/list` with exit 2. Its `COMMAND_PATTERN` duplicates
`constants.COMMAND_PATTERN`; a test keeps them equal, so change both together. Only
`UserPromptSubmit` may block; every other event must exit 0 whatever fails.

**Dispatch.** `entry.dispatch_hook` routes by `hook_event_name`. `run_hook` handles the three
commands through `_run_reporting_failures`: any exception after a command is recognized becomes a block
message (a failed command must never reach the model, since that costs a full uncached re-read).
Ordinary prompts produce no output. `run_post_tool_use` answers a `Skill` call to
`session-handoff:handoff` made by the main thread: always warm, and a failure is reported through
the context because there is no prompt left to block. `compaction_hooks.py` handles
PreCompact/PostCompact/Stop and must never fail visibly.

**Handoff pipeline** (`entry._deliver`):
1. `transcript.read_transcript` parses the JSONL defensively (bad lines/fields are skipped, never
   raise). `codex_transcript.py` adapts Codex rollouts into the same representation.
2. `mode.decide_mode_safely` picks warm or cold from the cache TTL (`cache_ttl.py`) and idle
   time. Any doubt means cold; a typed command intentionally has no way to force warm.
3. `digest.build_digest` renders a redacted (`redact.py`) digest; `bash_refs.py` counts files named
   in shell commands; `git_info.py` adds branch/commits/status.
4. Cold: `haiku.run_haiku` runs `claude -p --model haiku` with provider env vars stripped, the
   answer is validated and assembled by `handoff_doc.py`, written by `storage.py`, and the prompt
   is blocked with the resume line. Warm: the prompt passes through with instructions
   (`emit_context`) and the session's own model writes the file, capped to a context budget.

**Savings.** `compaction.py` shapes compaction summaries into the handoff format; `pending.py`
markers flag compacted sessions; `Stop` measures them via `savings.py` (pure) into the
append-only `ledger.py` (later lines for the same key win on read). `/savings` back-fills from all
transcripts (`backfill.py`) and renders `savings_report.py`.

**Testability.** Side effects (clock, base dir, Haiku call, clipboard, timeline reader) are
injected through `hook_runtime.HookDependencies`; tests pass fakes instead of patching. Tests use
synthetic transcripts (`tests/fixtures/`, `tests/conftest.py`); never commit real session content.

## Rules that are easy to break

- Runtime is standard library only, Python ≥ 3.11. mypy strict over `src`, `hooks` and `tests`;
  no `Any`.
- `__init__.py` stays empty; explicit imports only.
- User-facing strings, thresholds, paths and patterns live in `constants.py` (English).
- No `print`. `hook_output.py` is the only module that writes stdout (the hook protocol);
  diagnostics go through `logging` to `~/.claude/handoffs/handoff.log`.
- `tools/` holds throwaway measurement scripts excluded from ruff; not shipped.
- The Claude Code plugin version lives in both `pyproject.toml` and `.claude-plugin/plugin.json`;
  `.codex-plugin/plugin.json` is versioned separately.
- Behavioral contracts live in `openspec/specs/`; non-trivial behavior changes go through an
  OpenSpec change in `openspec/changes/`.
- One commit per pull request, Conventional Commits (`type(scope): description`).
