---
description: List this project's saved handoffs and pick one to resume
argument-hint: "[number]"
---

The `session-handoff` hook handles this command before it reaches you. Look in your context for a
`<session-handoff>` block.

- If the block is present, follow the instructions inside it exactly.
- If the block is absent, the hook did not run: either the user did not type the command (you
  loaded it as a skill from a request in their own words) or the install is broken. Reply only
  with this sentence and do not use any tools: "Type /session-handoff:list yourself: the list only runs when you type the command. If you already typed it, the session-handoff hook is not active; check /hooks."

Arguments: $ARGUMENTS
