"""Generate and retrieve handoffs from Codex CLI's prompt hook."""

import json
import os
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TextIO

from session_handoff.clipboard import copy_to_clipboard
from session_handoff.codex_transcript import (
    has_recent_model_activity,
    read_codex_entries,
    read_turn_cache_usage,
    uses_openai_provider,
)
from session_handoff.constants import (
    CLIPBOARD_NOTE,
    CODEX_CHATGPT_LOGIN_STATUS,
    CODEX_COLD_FLAG,
    CODEX_COLD_READY,
    CODEX_CONTROL_COMMANDS,
    CODEX_HANDOFF_COMMAND,
    CODEX_HANDOFF_SUBDIR,
    CODEX_HOME_ENV,
    CODEX_HOOK_FAILED,
    CODEX_LIST_FOOTER,
    CODEX_LOGIN_STATUS_COMMAND,
    CODEX_LOGIN_STATUS_TIMEOUT_SECONDS,
    CODEX_READY,
    CODEX_RESUME,
    CODEX_SUMMARY_COMMAND,
    CODEX_SUMMARY_DATA_RULE,
    CODEX_SUMMARY_FAILED,
    CODEX_SUMMARY_TIMEOUT_SECONDS,
    CODEX_WARM_FAILED,
    CODEX_WARM_INSTRUCTIONS,
    CODEX_WARM_PENDING_DIR,
    CODEX_WARM_READY,
    CODEX_WARM_USAGE_LOG,
    LIST_BAD_SELECTION_TEMPLATE,
    LIST_EMPTY_MESSAGE,
    LOG_FILE_NAME,
    STOP_EVENT_NAME,
    USER_PROMPT_SUBMIT_EVENT_NAME,
    WARM_FOCUS_MAX_CHARS,
)
from session_handoff.digest import build_digest, collect_file_activity, keep_start
from session_handoff.git_info import collect_git_info
from session_handoff.handoff_doc import (
    HandoffExtras,
    assemble_handoff,
    build_haiku_input,
    build_system_prompt,
    format_instructions,
    validate_model_answer,
)
from session_handoff.handoff_list import list_handoffs, render_listing, select_handoff
from session_handoff.hook_runtime import (
    LOGGER,
    apply_retention_safely,
    file_logging,
    string_fields,
)
from session_handoff.pending import pending_marker_path
from session_handoff.redact import neutralize_mentions, redact_secrets
from session_handoff.storage import (
    ensure_private_dir,
    handoff_paths,
    open_private_file,
    project_slug,
    write_digest,
    write_handoff,
)
from session_handoff.transcript import JsonObject

Summarizer = Callable[[str], str]


def main() -> None:
    codex_home = Path(os.environ.get(CODEX_HOME_ENV) or Path.home() / ".codex").expanduser()
    run_hook(sys.stdin.read(), sys.stdout, codex_home / CODEX_HANDOFF_SUBDIR)


def summarize(prompt: str) -> str:
    with TemporaryDirectory(prefix="codex-handoff-") as scratch:
        result = subprocess.run(
            CODEX_SUMMARY_COMMAND,
            cwd=scratch,
            input=prompt,
            text=True,
            capture_output=True,
            timeout=CODEX_SUMMARY_TIMEOUT_SECONDS,
            check=False,
        )
    if result.returncode:
        raise RuntimeError(CODEX_SUMMARY_FAILED)
    return result.stdout


def run_hook(
    raw_input: str,
    stdout: TextIO,
    base_dir: Path,
    *,
    run_summary: Summarizer = summarize,
) -> None:
    try:
        payload = json.loads(raw_input)
    except ValueError:
        return
    if not isinstance(payload, dict):
        return
    output: JsonObject | None
    event = payload.get("hook_event_name")
    if event == STOP_EVENT_NAME:
        output = _finish_warm(payload, base_dir)
    elif event == USER_PROMPT_SUBMIT_EVENT_NAME:
        output = _submit(payload, base_dir, run_summary)
    else:
        return
    if output is not None:
        stdout.write(json.dumps(output, ensure_ascii=False))


def _submit(payload: JsonObject, base_dir: Path, run_summary: Summarizer) -> JsonObject | None:
    prompt = payload.get("prompt")
    parts = prompt.split(maxsplit=1) if isinstance(prompt, str) else []
    if not parts or parts[0] not in CODEX_CONTROL_COMMANDS:
        return None
    command, argument = parts[0], parts[1].strip() if len(parts) > 1 else ""
    log_path = base_dir / LOG_FILE_NAME
    try:
        with file_logging(log_path):
            cwd = Path(string_fields(payload, ("cwd",))["cwd"])
            if command == CODEX_HANDOFF_COMMAND:
                return _create(payload, cwd, argument, base_dir, run_summary)
            reason = _list(cwd, argument, base_dir)
    except Exception:
        with file_logging(log_path):
            LOGGER.exception("Codex handoff command failed")
        reason = CODEX_HOOK_FAILED.format(log_path=log_path)
    return {"decision": "block", "reason": reason}


def _create(
    payload: JsonObject, cwd: Path, focus: str, base_dir: Path, run_summary: Summarizer
) -> JsonObject:
    fields = string_fields(payload, ("session_id", "transcript_path"))
    session_id, transcript = fields["session_id"], Path(fields["transcript_path"])
    option = focus.split(maxsplit=1)
    force_cold = bool(option and option[0] == CODEX_COLD_FLAG)
    if force_cold:
        focus = option[1] if len(option) > 1 else ""
    focus = neutralize_mentions(redact_secrets(keep_start(focus, WARM_FOCUS_MAX_CHARS)))
    if not force_cold and _prefer_warm(transcript, cwd):
        warm = _start_warm(payload, base_dir, session_id, focus)
        if warm is not None:
            return warm

    instructions = build_system_prompt(focus)

    def cold_answer(git_text: str, digest: str) -> str:
        return run_summary(
            f"{instructions}\n{CODEX_SUMMARY_DATA_RULE}\n\n{build_haiku_input(git_text, digest)}"
        )

    resume = _save(transcript, cwd, session_id, base_dir, cold_answer)
    return {"decision": "block", "reason": CODEX_COLD_READY.format(resume=resume)}


def _prefer_warm(transcript: Path, cwd: Path) -> bool:
    if uses_openai_provider(transcript) and _logged_in_with_chatgpt(cwd):
        return True
    return has_recent_model_activity(transcript, datetime.now(UTC))


def _logged_in_with_chatgpt(cwd: Path) -> bool:
    try:
        result = subprocess.run(
            CODEX_LOGIN_STATUS_COMMAND,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=CODEX_LOGIN_STATUS_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0 and (
        CODEX_CHATGPT_LOGIN_STATUS in (result.stdout + "\n" + result.stderr).splitlines()
    )


def _log_warm_usage(transcript: Path, turn_id: str, log_path: Path) -> None:
    with file_logging(log_path):
        try:
            total, cached = read_turn_cache_usage(transcript, turn_id)
        except OSError:
            LOGGER.debug("Could not read Codex warm handoff usage", exc_info=True)
            return
        if total:
            LOGGER.info(CODEX_WARM_USAGE_LOG, total, cached, cached / total)


def _warm_marker(base_dir: Path, session_id: str) -> Path | None:
    return pending_marker_path(base_dir / CODEX_WARM_PENDING_DIR, session_id)


def _start_warm(
    payload: JsonObject, base_dir: Path, session_id: str, focus: str
) -> JsonObject | None:
    marker = _warm_marker(base_dir, session_id)
    turn_id = payload.get("turn_id")
    if marker is None or not isinstance(turn_id, str) or not turn_id:
        return None
    ensure_private_dir(marker.parent.parent)
    ensure_private_dir(marker.parent)
    with os.fdopen(
        open_private_file(marker, os.O_WRONLY | os.O_TRUNC), "w", encoding="utf-8"
    ) as handle:
        handle.write(turn_id)
    return {
        "hookSpecificOutput": {
            "hookEventName": USER_PROMPT_SUBMIT_EVENT_NAME,
            "additionalContext": f"{CODEX_WARM_INSTRUCTIONS}\n\n{format_instructions(focus)}",
        }
    }


def _finish_warm(payload: JsonObject, base_dir: Path) -> JsonObject:
    session_id = payload.get("session_id")
    turn_id = payload.get("turn_id")
    if not isinstance(session_id, str) or not isinstance(turn_id, str):
        return {}
    marker = _warm_marker(base_dir, session_id)
    if marker is None or not marker.is_file():
        return {}
    log_path = base_dir / LOG_FILE_NAME
    try:
        if marker.read_text(encoding="utf-8") != turn_id:
            return {}
        marker.unlink()
        fields = string_fields(payload, ("cwd", "transcript_path", "last_assistant_message"))
        answer = fields["last_assistant_message"]
        transcript = Path(fields["transcript_path"])
        resume = _save(
            transcript,
            Path(fields["cwd"]),
            session_id,
            base_dir,
            lambda _git, _digest: answer,
        )
        _log_warm_usage(transcript, turn_id, log_path)
        return {"systemMessage": CODEX_WARM_READY.format(resume=resume)}
    except Exception:
        with file_logging(log_path):
            LOGGER.exception("Codex warm handoff failed")
        return {"systemMessage": CODEX_WARM_FAILED.format(log_path=log_path)}


def _save(
    transcript: Path,
    cwd: Path,
    session_id: str,
    base_dir: Path,
    get_answer: Callable[[str, str], str],
) -> str:
    entries = read_codex_entries(transcript)
    activity = collect_file_activity(entries, cwd=cwd)
    digest = build_digest(entries, activity=activity)
    git_text = neutralize_mentions(redact_secrets(collect_git_info(cwd)))
    model_text = redact_secrets(validate_model_answer(get_answer(git_text, digest)))
    paths = handoff_paths(cwd, session_id, datetime.now(UTC), base_dir)
    document = assemble_handoff(model_text, HandoffExtras(activity, git_text, paths.digest))
    write_digest(paths, digest)
    write_handoff(paths, document)
    apply_retention_safely(paths.handoff.parent)
    return _resume(paths.handoff)


def _list(cwd: Path, selection: str, base_dir: Path) -> str:
    handoffs = list_handoffs(base_dir / project_slug(cwd))
    if not handoffs:
        return LIST_EMPTY_MESSAGE
    if not selection:
        local_tz = datetime.now().astimezone().tzinfo or UTC
        return render_listing(handoffs, local_tz, footer=CODEX_LIST_FOOTER)
    chosen = select_handoff(handoffs, selection)
    if chosen is None:
        return LIST_BAD_SELECTION_TEMPLATE.format(selection=selection, count=len(handoffs))
    return _resume(chosen.path)


def _resume(path: Path) -> str:
    resume = CODEX_RESUME.format(path=json.dumps(str(path), ensure_ascii=False))
    copied = copy_to_clipboard(resume)
    return CODEX_READY.format(
        resume=resume, clipboard_note=CLIPBOARD_NOTE if copied else ""
    ).strip()
