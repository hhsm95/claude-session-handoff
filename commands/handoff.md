---
description: Save this session as a handoff document you can resume in a fresh session. Use it only when the user asks for a handoff, typed or in their own words. Pass as arguments what they want the next session to focus on, in their words; leave them empty when the request and the conversation give no clear focus.
argument-hint: "[--haiku] [focus]"
---

The `session-handoff` hook prepares this command. Look in your context for a `<session-handoff>`
block that arrived with this request, not an earlier one.

- If the block is present, follow the instructions inside it exactly.
- If the block is absent, the hook did not run. Reply only with this sentence and do not use any
  tools: "No handoff was written: the session-handoff hook did not run. Check /hooks and ~/.claude/handoffs/handoff.log."

Arguments: $ARGUMENTS
