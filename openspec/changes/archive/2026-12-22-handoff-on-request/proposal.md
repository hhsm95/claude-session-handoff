## Why

When the user asks for a handoff in their own words ("create a handoff, next we fix the parser"),
Claude loads `/session-handoff:handoff` through the `Skill` tool. No `UserPromptSubmit` hook runs
for that, so the command body finds no `<session-handoff>` block and tells Claude to stop and ask
the user to type the command. The request was clear, and Claude has the whole session in context.

## What Changes

- A `PostToolUse` hook on the `Skill` tool gives Claude the warm-mode block when it loaded
  `session-handoff:handoff` itself, so it writes the handoff without the user typing the command.
- The command description tells Claude to use it only when the user asks for a handoff, and to
  pass what the user wants to continue with as the focus.
- A handoff with a focus opens with a `## Focus` section, in both modes and in Codex.
- When Claude chose the focus, its answer names it so the user can correct it.
- The fallback sentence of the command body no longer asks the user to type the command: a missing
  block now always means the hook did not run. A subagent gets a block that says why it cannot.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `handoff-mode`: a handoff requested in the user's own words is always warm.
- `handoff-generation`: the focus gets its own section in the document.

## Impact

- `hooks/hooks.json`, `commands/handoff.md`, `entry.py`, `command.py`, `hook_output.py`,
  `handoff_doc.py`, `constants.py`, README, CLAUDE.md and CHANGELOG.
- `/session-handoff:savings` and `/session-handoff:list` still have to be typed.
- Codex gets the `## Focus` section, but not the request in the user's own words.
