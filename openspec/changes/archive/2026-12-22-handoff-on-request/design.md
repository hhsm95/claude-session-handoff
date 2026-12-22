## Context

Checked with a throwaway plugin on Claude Code 2.1.355:

- A model-invoked command fires `PreToolUse` and `PostToolUse` with `tool_name: "Skill"` and
  `tool_input: {"skill": "<plugin>:<command>", "args": "<text>"}`. `additionalContext` from either
  event reaches the model together with the command body.
- A typed command fires neither, so the two paths never run for the same request.

## Goals / Non-Goals

**Goals:** a request in the user's own words ends in the same file as warm mode, with the focus
visible in the document and in the answer.

**Non-Goals:** handoffs on Claude's own initiative; `savings` or `list` by request; Codex.

## Decisions

**D1. `PostToolUse` with matcher `Skill`.** Rejected: `PreToolUse`, which runs before the permission
check and would leave a digest and a changed clipboard behind a denied call; a script that Claude
runs with `Bash`, which needs a permission and the session id and transcript path that hooks get
for free; the format written into the command body, which loses the digest, the code-generated
sections and the retention.

**D2. Always warm.** Cold mode exists to keep the prompt away from the model. Here the model has
already read the context, so blocking saves nothing. `--haiku` is removed from the focus and
otherwise ignored.

**D3. Exact name, main thread only.** Only `session-handoff:handoff` counts: a bare `handoff` may be
somebody else's skill. A payload with `agent_id` comes from a subagent, which did not see the
session, so its block only tells it to say that and stop.

**D4. Failures are reported through the context.** The prompt can no longer be blocked. An error is
logged and the block tells Claude to report it and write nothing.

**D5. `## Focus` only when there is a focus.** It is the first section and is asked for in
`format_instructions`, which every writer shares. It is not a required section: a Haiku answer
without it is still a usable handoff.

## Risks / Trade-offs

- [Coming back to an expired session and asking in words pays the full re-read] → it is paid as
  soon as any prompt is sent. The README says to type the command in that case.
- [Claude infers a wrong focus, which drops content] → the description says to leave the arguments
  empty without a clear one, and the answer names the focus used.
