## 1. Focus section

- [x] 1.1 `format_instructions` asks for `## Focus` before `## Goal` only when there is a focus

## 2. Handoff on request

- [x] 2.1 `command.py` recognises a `Skill` call to `session-handoff:handoff` and its focus
- [x] 2.2 `emit_context` can answer events other than `UserPromptSubmit`
- [x] 2.3 `entry.py` answers `PostToolUse` with the warm block, always warm, main thread only
- [x] 2.4 Failures are logged and reported through the block
- [x] 2.5 `hooks.json` registers `PostToolUse` with matcher `Skill` and a sufficient timeout
- [x] 2.6 `commands/handoff.md`: description for requests, new fallback sentence

## 3. Close

- [x] 3.1 README, CLAUDE.md and CHANGELOG
- [x] 3.2 `task check` passes
- [x] 3.3 A real `claude -p --plugin-dir .` request in plain words writes the handoff
