"""Hook orchestration: the handoff pipeline, for a typed `/handoff` and for a model's request.

`run_hook` is the whole pipeline with injectable dependencies; `main` only binds it to the real
stdin, stdout, clock and tools.
"""

import functools
import json
import sys
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TextIO

from session_handoff.backfill import backfill_ledger
from session_handoff.clipboard import copy_to_clipboard
from session_handoff.command import (
    HandoffCommand,
    ListCommand,
    is_savings_command,
    parse_command,
    parse_list_command,
    parse_skill_call,
)
from session_handoff.compaction_hooks import run_post_compact, run_pre_compact, run_stop
from session_handoff.constants import (
    CHARS_PER_TOKEN,
    CLIPBOARD_NOTE,
    COLD_READY_MESSAGE_TEMPLATE,
    ERROR_BLOCK_MESSAGE_TEMPLATE,
    HANDOFFS_DIR,
    HOOK_EVENT_KEY,
    KEY_FILES_MAX,
    LIST_BAD_SELECTION_TEMPLATE,
    LIST_EMPTY_MESSAGE,
    LIST_ERROR_BLOCK_MESSAGE_TEMPLATE,
    LIST_FAILURE_LOG_MESSAGE,
    LIST_SELECTED_CLIPBOARD_NOTE,
    LIST_SELECTED_TEMPLATE,
    LOG_FILE_NAME,
    MODEL_DOCUMENT_MAX_CHARS,
    POST_COMPACT_EVENT_NAME,
    POST_TOOL_USE_EVENT_NAME,
    PRE_COMPACT_EVENT_NAME,
    REQUESTED_BLOCK_INTRO,
    REQUESTED_BY_SUBAGENT_MESSAGE,
    REQUESTED_ERROR_TEMPLATE,
    REQUESTED_FOCUS_CLOSING_TEMPLATE,
    RESUME_LINE_TEMPLATE,
    SAVINGS_ERROR_BLOCK_MESSAGE_TEMPLATE,
    SAVINGS_FAILURE_LOG_MESSAGE,
    SECTION_SEPARATOR,
    STOP_EVENT_NAME,
    UNKNOWN_IDLE_PLACEHOLDER,
    USER_PROMPT_SUBMIT_EVENT_NAME,
    WARM_BLOCK_INTRO,
    WARM_CLOSING_TEMPLATE,
    WARM_CONTEXT_MAX_CHARS,
    WARM_FOCUS_MAX_CHARS,
    WARM_FORMAT_HEADING,
    WARM_SECTIONS_END,
    WARM_SECTIONS_INTRO,
    WARM_SECTIONS_START,
    WARM_TARGET_TEMPLATE,
)
from session_handoff.digest import build_digest, collect_file_activity, keep_start
from session_handoff.git_info import collect_git_info
from session_handoff.haiku import run_haiku
from session_handoff.handoff_doc import (
    HandoffExtras,
    assemble_handoff,
    build_haiku_input,
    build_system_prompt,
    format_instructions,
    render_deterministic_sections,
    validate_model_answer,
)
from session_handoff.handoff_list import (
    SavedHandoff,
    list_handoffs,
    render_listing,
    render_picker_context,
    select_handoff,
)
from session_handoff.hook_output import context_block, emit_block, emit_context
from session_handoff.hook_runtime import (
    LOGGER,
    HookDependencies,
    apply_retention_safely,
    base_dir_of,
    file_logging,
    string_fields,
)
from session_handoff.ledger import read_ledger
from session_handoff.mode import Mode, ModeDecision, decide_mode_safely
from session_handoff.savings_report import render_report
from session_handoff.storage import (
    HandoffPaths,
    handoff_paths,
    project_slug,
    write_digest,
    write_handoff,
)
from session_handoff.transcript import Transcript, read_transcript


@dataclass(frozen=True)
class _HookInput:
    session_id: str
    transcript_path: Path
    cwd: Path


@dataclass(frozen=True)
class _Prepared:
    """What both modes need: the saved digest and the deterministic parts of the handoff."""

    paths: HandoffPaths
    digest: str
    extras: HandoffExtras


@dataclass(frozen=True)
class _OnFailure:
    """How a failed pipeline is logged and told to the user, by default blocking the prompt."""

    reason_template: str
    log_message: str
    emit: Callable[[str, TextIO], None] = emit_block


@dataclass(frozen=True)
class _WarmTexts:
    """What the warm block says differently for a typed command and for a request."""

    event: str
    intro: str
    closing_template: str


_TYPED_TEXTS = _WarmTexts(USER_PROMPT_SUBMIT_EVENT_NAME, WARM_BLOCK_INTRO, WARM_CLOSING_TEMPLATE)
_REQUESTED_TEXTS = _WarmTexts(
    POST_TOOL_USE_EVENT_NAME, REQUESTED_BLOCK_INTRO, REQUESTED_FOCUS_CLOSING_TEMPLATE
)
_REQUESTED_TEXTS_WITHOUT_FOCUS = replace(_REQUESTED_TEXTS, closing_template=WARM_CLOSING_TEMPLATE)


def main(raw_input: str) -> None:
    """Run the hook on the raw stdin text that `hooks/run.py` already read."""
    dependencies = HookDependencies(
        now=lambda: datetime.now(UTC),
        base_dir=None,
        run_haiku=run_haiku,
        copy_to_clipboard=copy_to_clipboard,
    )
    dispatch_hook(raw_input, sys.stdout, dependencies)


def dispatch_hook(raw_input: str, stdout: TextIO, dependencies: HookDependencies) -> None:
    """Route one hook call by its `hook_event_name`; an unknown event is ignored silently.

    A payload without the field is a `UserPromptSubmit`, the only event the plugin had before.
    """
    event = _event_of(raw_input)
    handler = _EVENT_HANDLERS.get(event) if event is not None else None
    if handler is not None:
        handler(raw_input, stdout, dependencies)


def _event_of(raw_input: str) -> str | None:
    try:
        payload = json.loads(raw_input)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    event = payload.get(HOOK_EVENT_KEY, USER_PROMPT_SUBMIT_EVENT_NAME)
    return event if isinstance(event, str) else None


def run_hook(raw_input: str, stdout: TextIO, dependencies: HookDependencies) -> None:
    """Answer one hook call. Prompts that are not `/handoff` get no output at all.

    Whatever fails after the command is recognised, including the logging setup, ends in a block.
    A failure of the block itself propagates to `hooks/run.py`, which exits 2.
    """
    prompt = _prompt_of(raw_input)
    if prompt is None:
        return
    command = parse_command(prompt)
    if command is not None:

        def deliver_handoff(base_dir: Path) -> None:
            _deliver(json.loads(raw_input), command, dependencies, base_dir, stdout)

        _run_reporting_failures(
            deliver_handoff,
            _OnFailure(ERROR_BLOCK_MESSAGE_TEMPLATE, "handoff failed"),
            dependencies,
            stdout,
        )
    elif is_savings_command(prompt):

        def deliver_savings(base_dir: Path) -> None:
            _deliver_savings(dependencies, base_dir, stdout)

        _run_reporting_failures(
            deliver_savings,
            _OnFailure(SAVINGS_ERROR_BLOCK_MESSAGE_TEMPLATE, SAVINGS_FAILURE_LOG_MESSAGE),
            dependencies,
            stdout,
        )
    elif (list_command := parse_list_command(prompt)) is not None:

        def deliver_list(base_dir: Path) -> None:
            _deliver_list(json.loads(raw_input), list_command, dependencies, base_dir, stdout)

        _run_reporting_failures(
            deliver_list,
            _OnFailure(LIST_ERROR_BLOCK_MESSAGE_TEMPLATE, LIST_FAILURE_LOG_MESSAGE),
            dependencies,
            stdout,
        )


def run_post_tool_use(raw_input: str, stdout: TextIO, dependencies: HookDependencies) -> None:
    """Give the model the warm block when it loaded the handoff command itself.

    Always warm: the model already read its context to get here, so there is no re-read to avoid.
    """
    payload = json.loads(raw_input)
    command = parse_skill_call(payload)
    if command is None:
        return
    if payload.get("agent_id"):
        _tell_model_to_stop(REQUESTED_BY_SUBAGENT_MESSAGE, stdout)
        return

    def deliver_request(base_dir: Path) -> None:
        hook_input = _parse_input(payload)
        transcript = read_transcript(hook_input.transcript_path)
        prepared = _prepare(hook_input, transcript, dependencies.now(), base_dir)
        LOGGER.info("mode=%s requested by the model", Mode.WARM.value)
        texts = _REQUESTED_TEXTS if command.focus else _REQUESTED_TEXTS_WITHOUT_FOCUS
        _deliver_warm(command, prepared, dependencies, stdout, texts)

    _run_reporting_failures(
        deliver_request,
        _OnFailure(ERROR_BLOCK_MESSAGE_TEMPLATE, "requested handoff failed", _tell_model_to_stop),
        dependencies,
        stdout,
    )


def _tell_model_to_stop(reason: str, stdout: TextIO) -> None:
    text = REQUESTED_ERROR_TEMPLATE.format(reason=reason)
    emit_context(text, stdout, event=POST_TOOL_USE_EVENT_NAME)


def _run_reporting_failures(
    deliver: Callable[[Path], None],
    on_failure: _OnFailure,
    dependencies: HookDependencies,
    stdout: TextIO,
) -> None:
    """Run a command's pipeline under the file log; any failure is reported, by default as a block.

    Only a typed command can still be blocked; a request the model made reports to the model.
    """
    log_location = f"{HANDOFFS_DIR}/{LOG_FILE_NAME}"
    try:
        base_dir = base_dir_of(dependencies)
        log_path = base_dir / LOG_FILE_NAME
        log_location = str(log_path)
        with file_logging(log_path):
            try:
                deliver(base_dir)
            except Exception:
                LOGGER.exception(on_failure.log_message)
                raise
    except Exception as error:  # fail safe: a failed typed command must never reach the model
        reason = on_failure.reason_template.format(
            error=str(error) or type(error).__name__, log_path=log_location
        )
        on_failure.emit(reason, stdout)


def _deliver_savings(dependencies: HookDependencies, base_dir: Path, stdout: TextIO) -> None:
    """Back-fill the ledger from the transcripts, then block with the report."""
    backfill_ledger(
        dependencies.projects_dir,
        base_dir,
        read_timeline=dependencies.read_timeline,
        plugin_version=dependencies.plugin_version,
        recorded_at=dependencies.now(),
    )
    emit_block(render_report(read_ledger(base_dir)), stdout)


def _deliver_list(
    payload: object,
    command: ListCommand,
    dependencies: HookDependencies,
    base_dir: Path,
    stdout: TextIO,
) -> None:
    """Block with the list or the chosen line; only a fresh session hands the picker to the model.

    In a session with history every model request re-reads it, so the list stays free there.
    """
    fields = string_fields(payload, ("transcript_path", "cwd"))
    handoffs = list_handoffs(base_dir / project_slug(Path(fields["cwd"])))
    local_tz = dependencies.now().astimezone().tzinfo or UTC
    if not handoffs:
        emit_block(LIST_EMPTY_MESSAGE, stdout)
    elif command.selection:
        chosen = select_handoff(handoffs, command.selection)
        if chosen is None:
            reason = LIST_BAD_SELECTION_TEMPLATE.format(
                selection=command.selection, count=len(handoffs)
            )
            emit_block(reason, stdout)
        else:
            emit_block(_copy_selected(chosen, handoffs.index(chosen) + 1, dependencies), stdout)
    elif not _is_fresh_session(Path(fields["transcript_path"])):
        emit_block(render_listing(handoffs, local_tz), stdout)
    elif len(handoffs) == 1:  # a picker needs two options: nothing to choose, so copy it
        emit_block(_copy_selected(handoffs[0], 1, dependencies), stdout)
    else:
        emit_context(render_picker_context(handoffs, local_tz), stdout)


def _copy_selected(chosen: SavedHandoff, number: int, dependencies: HookDependencies) -> str:
    resume_line = RESUME_LINE_TEMPLATE.format(path=chosen.path)
    copied = dependencies.copy_to_clipboard(resume_line)
    return LIST_SELECTED_TEMPLATE.format(
        number=number,
        title=chosen.title,
        resume_line=resume_line,
        clipboard_note=LIST_SELECTED_CLIPBOARD_NOTE if copied else "",
    )


def _is_fresh_session(transcript_path: Path) -> bool:
    """No model request yet: the transcript is missing or holds only the user's side."""
    if not transcript_path.exists():
        return True
    return not read_transcript(transcript_path).requests


_EVENT_HANDLERS: dict[str, Callable[[str, TextIO, HookDependencies], None]] = {
    USER_PROMPT_SUBMIT_EVENT_NAME: run_hook,
    POST_TOOL_USE_EVENT_NAME: run_post_tool_use,
    PRE_COMPACT_EVENT_NAME: run_pre_compact,
    POST_COMPACT_EVENT_NAME: run_post_compact,
    STOP_EVENT_NAME: run_stop,
}


def _prompt_of(raw_input: str) -> str | None:
    try:
        payload = json.loads(raw_input)
    except json.JSONDecodeError:
        return None
    prompt = payload.get("prompt") if isinstance(payload, dict) else None
    return prompt if isinstance(prompt, str) else None


def _deliver(
    payload: object,
    command: HandoffCommand,
    dependencies: HookDependencies,
    base_dir: Path,
    stdout: TextIO,
) -> None:
    hook_input = _parse_input(payload)
    now = dependencies.now()
    load_transcript = functools.cache(lambda: read_transcript(hook_input.transcript_path))
    decision = decide_mode_safely(load_transcript, now, force_haiku=command.force_haiku)
    prepared = _prepare(hook_input, load_transcript(), now, base_dir)
    LOGGER.info("mode=%s idle_minutes=%s", decision.mode.value, decision.idle_minutes)
    if decision.mode is Mode.WARM:
        _deliver_warm(command, prepared, dependencies, stdout, _TYPED_TEXTS)
    else:
        _deliver_cold(command, decision, prepared, dependencies, stdout)


def _parse_input(payload: object) -> _HookInput:
    fields = string_fields(payload, ("session_id", "transcript_path", "cwd"))
    return _HookInput(
        session_id=fields["session_id"],
        transcript_path=Path(fields["transcript_path"]),
        cwd=Path(fields["cwd"]),
    )


def _prepare(
    hook_input: _HookInput, transcript: Transcript, now: datetime, base_dir: Path
) -> _Prepared:
    activity = collect_file_activity(transcript.entries, cwd=hook_input.cwd)
    digest = build_digest(transcript.entries, activity=activity)  # redacted and neutralized
    paths = handoff_paths(hook_input.cwd, hook_input.session_id, now, base_dir)
    write_digest(paths, digest)
    extras = HandoffExtras(
        activity=activity,
        git_text=collect_git_info(hook_input.cwd),
        digest_path=paths.digest,
    )
    return _Prepared(paths=paths, digest=digest, extras=extras)


def _deliver_cold(
    command: HandoffCommand,
    decision: ModeDecision,
    prepared: _Prepared,
    dependencies: HookDependencies,
    stdout: TextIO,
) -> None:
    system_prompt = build_system_prompt(command.focus, MODEL_DOCUMENT_MAX_CHARS)
    haiku_input = build_haiku_input(prepared.extras.git_text, prepared.digest)
    answer = dependencies.run_haiku(haiku_input, system_prompt)
    document = assemble_handoff(validate_model_answer(answer), prepared.extras)
    write_handoff(prepared.paths, document)
    apply_retention_safely(prepared.paths.handoff.parent)
    copied = dependencies.copy_to_clipboard(_resume_line(prepared.paths))
    idle = decision.idle_minutes
    message = COLD_READY_MESSAGE_TEMPLATE.format(
        chars=len(document),
        tokens=len(document) // CHARS_PER_TOKEN,
        idle_minutes=UNKNOWN_IDLE_PLACEHOLDER if idle is None else idle,
        clipboard_note=CLIPBOARD_NOTE if copied else "",
        path=prepared.paths.handoff,
    )
    emit_block(message, stdout)


def _deliver_warm(
    command: HandoffCommand,
    prepared: _Prepared,
    dependencies: HookDependencies,
    stdout: TextIO,
    texts: _WarmTexts,
) -> None:
    apply_retention_safely(prepared.paths.handoff.parent)
    dependencies.copy_to_clipboard(_resume_line(prepared.paths))
    emit_context(_warm_block_text(command, prepared, texts), stdout, event=texts.event)


def _warm_block_text(command: HandoffCommand, prepared: _Prepared, texts: _WarmTexts) -> str:
    """The warm block under the context limit: the focus is capped, then key files drop, then git.

    The limit is measured on the final text, wrapped as it is emitted.
    """
    focus = keep_start(command.focus, WARM_FOCUS_MAX_CHARS)
    for key_files_limit in range(min(len(prepared.extras.activity), KEY_FILES_MAX), -1, -1):
        text = _compose_warm_block(focus, prepared, key_files_limit, texts)
        overflow = len(context_block(text)) - WARM_CONTEXT_MAX_CHARS
        if overflow <= 0:
            return text
    git_text = prepared.extras.git_text
    shortened = replace(
        prepared.extras, git_text=keep_start(git_text, max(0, len(git_text) - overflow))
    )
    return _compose_warm_block(focus, replace(prepared, extras=shortened), 0, texts)


def _compose_warm_block(
    focus: str, prepared: _Prepared, key_files_limit: int, texts: _WarmTexts
) -> str:
    target = prepared.paths.handoff
    instructions = format_instructions(focus, MODEL_DOCUMENT_MAX_CHARS)
    return SECTION_SEPARATOR.join(
        [
            texts.intro,
            WARM_TARGET_TEMPLATE.format(path=target),
            texts.closing_template.format(path=target),
            f"{WARM_FORMAT_HEADING}\n{instructions}",
            "\n".join(
                [
                    WARM_SECTIONS_INTRO,
                    WARM_SECTIONS_START,
                    render_deterministic_sections(prepared.extras, key_files_limit=key_files_limit),
                    WARM_SECTIONS_END,
                ]
            ),
        ]
    )


def _resume_line(paths: HandoffPaths) -> str:
    return RESUME_LINE_TEMPLATE.format(path=paths.handoff)
