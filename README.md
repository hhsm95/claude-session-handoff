# claude-session-handoff

A plugin for **Claude Code and Codex CLI** that turns a long session into a short Markdown
handoff you can resume in a fresh session. It can reuse the current session or generate the
handoff from a compact digest in a separate model session.

See [Claude Code installation](#claude-code) or [Codex CLI installation and usage](#codex-cli).

```text
> /session-handoff:handoff keep going with the parser bug; CI is fine now
  UserPromptSubmit operation blocked by hook:
  Handoff ready with Haiku (18,402 chars, ~4,600 tokens; idle 72 min).
  To resume: /clear, then paste this line (already in your clipboard):
  @/Users/you/.claude/handoffs/-Users-you-code-app/20261123-141205-ab12cd34.md
```

Type `/hand` and accept the autocomplete: plugin commands are namespaced, so the full name is
`/session-handoff:handoff`.

## Why

Claude Code caches the prompt prefix of a session. The cache is keyed by the exact content of
that prefix, and it expires one TTL after the last request that read it: 1 hour on a
subscription, or 5 minutes in usage overage. An active session never loses it. An idle one does.

When you come back to an expired session, the next turn re-writes the whole conversation at full
price. `/compact` does not avoid that: compacting is itself a request that reads the whole
conversation, and the compacted prompt is new content that the next turn writes again.

Measured on the author's own transcripts (aggregate numbers only):

- Resuming within the TTL hits the cache: one resume read 252,487 cached tokens and wrote 820.
- Pauses of 40–55 minutes: 12 of 12 hits. Pauses over 60 minutes: 23 of 25 misses, each
  re-writing the whole conversation (for example 222,309 tokens after 63.6 minutes).
- With Opus 5.5 prices (input $4/MTok, 1-hour cache write $8/MTok, cache read $0.20/MTok), a miss
  costs about 40× more per token than a hit.

For a 240K-token context:

| Option | Cost when you come back | What you lose |
|---|---|---|
| Keep going (cache expired) | re-write 240K ≈ $1.92 | nothing |
| `/compact` after it expired | read 240K uncached + write ~100K ≈ $1.80–2.70 | old detail |
| `/compact` before it expires | read 240K cached ≈ $0.05 + write ~100K later ≈ $0.80 | old detail |
| **`/session-handoff:handoff`, then `/clear`** | cents (see [Modes](#modes)) | what the handoff misses |

## How it works

`/session-handoff:handoff` is handled by a `UserPromptSubmit` hook before the prompt reaches the
model. The hook reads the session transcript and picks one of two modes.

### Modes

| Mode | When | Who writes the handoff | Cost |
|---|---|---|---|
| **Cold** | The cache has expired, or the hook cannot be sure it is alive | Claude Haiku, through `claude -p` on your subscription. The hook **blocks** the prompt, so the session's model receives nothing | A fraction of a cent of Haiku |
| **Warm** | Less than 50 minutes since the last request (4 minutes with a 5-minute TTL) | The session's own model, which saw everything. The prompt goes through with instructions, and the context is read from cache | Cents: a cached read plus about 6K output tokens |

- Any doubt (unknown TTL, unreadable transcript, an error) means cold. For a
  typed command there is deliberately no way to force warm, because forcing it with an expired cache would pay the full re-read.
- `--haiku` forces cold when you want to save quota on the large model.
- If the hook itself cannot run (for example, `python3` older than 3.11), it still blocks
  `/session-handoff:handoff` with exit code 2, and every other prompt is left alone.

### Asking in your own words

You can also just ask: "create a handoff, next we fix the parser bug". Claude loads the command
itself, a `PostToolUse` hook on the `Skill` tool gives it the warm-mode instructions, and it writes
the handoff with what you want to do next as the focus. Its answer names that focus, so you can
correct it.

This path is always warm, because your message has already reached the model. If you come back to a
session whose cache has expired, type the command instead: only a typed command can be blocked
before the full re-read. `/session-handoff:savings` and `/session-handoff:list` always have to be
typed.

### The handoff

Cold mode first builds a deterministic **digest** of the transcript with plain code:

- your messages, the model's answers, and every tool call with its key parameters;
- for tool results, only the status, plus the first 15 lines of errors;
- a file list with read/edit/write counts. Files named in `Bash` commands (`sed -n`, `cat`,
  `rtk read`, `pytest tests/x.py`, …) count as "bash refs" when they exist inside the project;
- branch, last commits and `git status`;
- no thinking blocks, no subagent traffic, no local commands. If the session was compacted
  before, it starts from the last compaction summary.

Haiku turns the digest into a fixed format: Goal, Current state, Decisions and why, Ruled out and
why, Next steps, How to verify. If you gave a focus, the document opens with a Focus section that
states it. Code then appends Key files and Branch / commits, plus a pointer
to the full digest. Warm mode gives the session's model the same format and the same
code-generated sections.

The handoff is capped at 32,000 characters (about 8K tokens).

## Requirements

- Claude Code, logged in with a subscription (`/login`). Cold mode calls `claude -p --model haiku`
  and removes `ANTHROPIC_API_KEY` and other provider routing from that call's environment, so it
  uses the subscription.
- `python3` 3.11 or newer on your `PATH`. Only the standard library is used.
- `git` on your `PATH` (optional; without it the Branch / commits section says so).
- macOS or Linux. `pbcopy` (macOS) is used for the clipboard when it exists. Windows is untested:
  the hook calls `python3`, which many Windows setups do not provide.

## Install

### Claude Code

In Claude Code:

```text
/plugin marketplace add hhsm95/claude-session-handoff
/plugin install session-handoff@session-handoff
```

To try a local checkout without installing it:

```bash
claude --plugin-dir /path/to/claude-session-handoff
```

### Codex CLI

The local marketplace also packages a Codex CLI handoff. From the repository root:

```bash
codex plugin marketplace add "$PWD"
codex plugin add session-handoff@session-handoff
```

Start Codex, open `/hooks` and review and trust both Session Handoff hooks. Run the install
command again to update an existing install.

- `:handoff [focus]` uses the current session when the OpenAI provider is signed in with
  ChatGPT. The `Stop` hook saves the final answer as Markdown, regardless of elapsed time.
- `:handoff --cold [focus]` always sends a compact digest to an ephemeral
  `codex exec --model gpt-6-luna` session. The prompt hook blocks the command in the original
  session. With API-key, custom-provider, or unrecognized authentication, the plugin uses the
  warm path only when the rollout shows model activity within the last four minutes.
- `:handoffs` lists saved handoffs for the current directory.
- `:handoffs 1` returns the prompt for opening the first listed handoff.

Start a fresh Codex session and paste the prompt returned by the hook. On macOS it is also copied to
the clipboard when available. Files live under `${CODEX_HOME:-~/.codex}/handoffs/`. When the
rollout reports usage for a warm handoff, `handoff.log` records input tokens, cached input
tokens, and their ratio. The cold path requires access to GPT-6 Luna.

## Usage

```text
/session-handoff:handoff [--haiku] [focus]
```

1. In the session you want to leave, type `/hand`, accept the autocomplete, and optionally add a
   focus: what the next session should prioritize, or what no longer matters.
2. Run `/clear`.
3. Paste the `@<path>` line. The `@` mention attaches the file to that same request, without a
   `Read` tool call.

`/clear` stays a plain `/clear`: the plugin injects nothing into new sessions, so using a handoff
is always your choice.

### Finding a saved handoff

```text
/session-handoff:list [number]
```

Lists the handoffs saved for the current folder (at most the 10 newest are kept), newest first,
with their date in local time and their title. Worktrees have folders of their own, so run it from
the folder where the handoff was made.

- **In a fresh session** (right after `/clear`, before any reply), Claude shows a picker with the
  four newest: move with the arrows and press Enter, and it reads the chosen handoff. Type the
  number of an older one under *Other*. This costs two short requests over an almost empty,
  cached context. With a single handoff there is nothing to pick: its `@<path>` line goes to the
  clipboard instead, without Claude.
- **In a session with history** the hook prints the numbered list itself and the prompt never
  reaches Claude, so it costs no tokens: every request there would re-read the whole session.
- `/session-handoff:list 3` copies the `@<path>` line of handoff 3 to the clipboard, also without
  Claude. Paste it to resume.

## Keeping the cache warm

```text
/session-handoff:ping
```

Sends one minimal message to the current session; the model replies `pong` without using tools.
The request reads the whole conversation prefix from the prompt cache, which restarts its 1-hour
TTL at about a tenth of the base input price, instead of paying the full rewrite when you come
back after it expired. Type it manually (about 50 minutes after your last turn) only when you
will be back within the hour. The ping must run in the same session: a separate `claude -p` does
not share its cache.

## Compactions and savings

The plugin also shapes the compactions Claude Code does on its own. Every compaction, whether it
fires when the session has been idle, when the context hits its limit, or when you type
`/compact`, is asked to write its summary in the handoff format, and the plugin keeps a copy next
to your handoffs as `<UTC timestamp>-<session>.compact.md`.

```text
/session-handoff:savings
```

This command reads the transcripts Claude Code already keeps under `~/.claude/projects/`, measures
each compaction and reports the totals. It never reaches the model.

- **What it compares.** Without the compaction, coming back after the cache TTL has passed would
  re-write the whole context (`preTokens`) as uncached input. With it, the first request after the
  compaction writes a much smaller context. The report shows both totals and the difference.
- **Only an expired cache has a measurable saving.** If you came back while the cache was still
  alive, there was no full re-write to avoid. Those compactions are mostly the ones Claude Code
  makes anyway when the context fills up; the plugin only gives their summary the handoff format.
  They do save tokens, on every later turn that reads the smaller context instead of the whole
  history, but there is no session without the compaction to compare with. The report only counts
  them, with no token figure, and they never change the savings.
- **Auto idle and auto limit.** Automatic compactions are counted in two groups: `auto idle`,
  when the session had been idle for 30 minutes or more, and `auto limit`, when the context
  filled up while you were working.
- **Overhead is separate.** The compaction itself reads the old context from the cache and writes
  a summary. Those tokens are of different kinds than the uncached input being compared, so they
  are reported on their own line and never subtracted from the savings.
- **Unused compactions count apart.** A compaction with no later request in the same transcript
  has nothing to compare against yet. It is counted as unused, adds its overhead, and becomes a
  measured one the next time you run the command after the session continues.
- **Where the results live.** Measurements are appended to `~/.claude/handoffs/savings.jsonl`
  (private, never trimmed by retention), so running the command twice does not count anything
  twice.

No savings figure is published here yet: the numbers come from your own sessions.

## Files and privacy

- Handoffs and digests are saved under `~/.claude/handoffs/<project>/` as
  `<UTC timestamp>-<session>.md` and `.digest.md`. The last 10 pairs per project are kept.
- The summary of each compaction is saved next to them as `<UTC timestamp>-<session>.compact.md`,
  with secrets redacted. The last 10 of these per project are kept, counted apart from the pairs.
- The savings ledger is `~/.claude/handoffs/savings.jsonl`: one line per measured compaction (token
  counts, trigger, timestamps and the project's folder name; no conversation text). It is never
  deleted automatically.
- `~/.claude/handoffs/pending/` holds empty marker files, one per session that was compacted and
  is not measured yet. `Stop` removes each one once it has measured that session.
- Diagnostics go to `~/.claude/handoffs/handoff.log`.
- Folders are created `0700` and files `0600`. In warm mode, Claude Code's `Write` tool creates the
  handoff with your umask; the `0700` folder still keeps other users out.
- Before anything is saved or sent, values that look like secrets (`*_KEY=`, `*_TOKEN=`,
  `Bearer …`, `sk-…`, `ghp_…`, `glpat-…`) are replaced with `[REDACTED]`. This is pattern-based
  and will not catch everything.
- `@path` mentions in the digest are neutralized with an invisible U+2060 after the `@`. Without
  it, `claude -p` would attach those files to the Haiku call.
- Nothing leaves your machine except the cold-mode Haiku call, which goes to Anthropic through
  your own Claude Code login.

## Measurement tools

`tools/` holds the two scripts behind the numbers above. Run them with `python3 -I`, because they
read transcripts:

- `cache_gaps.py <transcript.jsonl> [min_gap_min]` lists main-thread requests with the pause
  before each one and how many tokens they read from or wrote to the cache.
- `compact_cost.py <transcript.jsonl>...` shows, for each compaction, its trigger, the context
  size before it, the idle time before it and the cache use around it.

## Development

Requires [uv](https://docs.astral.sh/uv/) and, optionally, [Task](https://taskfile.dev).

```bash
uv sync
task check       # ruff + mypy (strict) + pytest, what CI runs
task dev         # claude --plugin-dir .
task dev TARGET=/abs/project  # same plugin, Claude Code started in another folder
```

The design, specs and task list live in `openspec/`. See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[MIT](LICENSE)
