## ADDED Requirements

### Requirement: Generate a cold Codex handoff

The Codex CLI hook SHALL use an ephemeral GPT-6 Luna invocation and block the original prompt when the user forces cold mode or the current session does not qualify for warm mode.

#### Scenario: Save a handoff

- **WHEN** the user submits `:handoff` with a readable rollout and the summary succeeds
- **THEN** the hook returns a path to the saved Markdown and blocks the original prompt

#### Scenario: Handle an ordinary prompt

- **WHEN** a prompt matches neither handoff command
- **THEN** the hook lets it proceed without running the summarizer

### Requirement: Retrieve handoffs by project

The hook SHALL list the current project's handoffs and resolve a numbered selection without calling the summarizer.

#### Scenario: Select a saved handoff

- **WHEN** the user submits `:handoffs 1` in a project with a saved handoff
- **THEN** the hook returns instructions to read the selected Markdown in a fresh session

### Requirement: Generate a warm Codex handoff

The hook SHALL reuse the current session when Codex uses the OpenAI provider with ChatGPT authentication, or when the four-minute fallback identifies recent activity. The prompt must provide a turn identifier, and the user may override either case with `--cold`.

#### Scenario: Save a warm handoff

- **WHEN** the user submits `:handoff` with recent model activity and the matching Stop event provides a valid Markdown summary
- **THEN** the hook saves the summary and displays a resume prompt without starting another session


#### Scenario: Record measured cache usage

- **WHEN** a warm handoff is saved and its rollout includes per-request token usage for that turn
- **THEN** the plugin logs input tokens, cached input tokens, and their ratio
