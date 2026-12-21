"""Read recorded Codex rollout items into the shared digest representation."""

import json
from collections.abc import Iterable
from datetime import datetime, timedelta
from pathlib import Path

from session_handoff.constants import (
    BASH_TOOL,
    CODEX_CONTROL_COMMANDS,
    CODEX_OPENAI_PROVIDER,
    CODEX_PATCH_TOOL,
    CODEX_SHELL_TOOL,
    CODEX_WARM_MAX_IDLE_SECONDS,
)
from session_handoff.transcript import Entry, JsonObject, TextBlock, ToolUseBlock


def uses_openai_provider(path: Path) -> bool:
    with path.open(encoding="utf-8", errors="replace") as handle:
        for line in handle:
            record = _object(line)
            if record.get("type") == "session_meta":
                payload = record.get("payload")
                return (
                    isinstance(payload, dict)
                    and payload.get("model_provider") == CODEX_OPENAI_PROVIDER
                )
    return False


def read_turn_cache_usage(path: Path, turn_id: str) -> tuple[int, int]:
    """Sum per-request usage for the handoff turn, excluding other turns and subagents."""
    input_tokens = cached_tokens = 0
    seen: set[str] = set()
    with path.open(encoding="utf-8", errors="replace") as handle:
        for line in handle:
            record = _object(line)
            payload = record.get("payload")
            if record.get("type") != "token_usage_record" or not isinstance(payload, dict):
                continue
            if payload.get("turn_id") != turn_id or payload.get("root_turn_id") != turn_id:
                continue
            response_id, usage = payload.get("response_id"), payload.get("usage")
            if not isinstance(response_id, str) or response_id in seen:
                continue
            if not isinstance(usage, dict):
                continue
            total, cached = usage.get("input_tokens"), usage.get("cached_input_tokens")
            if type(total) is int and type(cached) is int and 0 <= cached <= total:
                input_tokens += total
                cached_tokens += cached
                seen.add(response_id)
    return input_tokens, cached_tokens


def has_recent_model_activity(path: Path, now: datetime) -> bool:
    """Use completed requests as a local estimate of cache eligibility."""
    latest: object = None
    with path.open(encoding="utf-8", errors="replace") as handle:
        for line in handle:
            record = _object(line)
            kind, payload = record.get("type"), record.get("payload")
            if kind == "compacted":
                latest = None
            elif kind == "token_usage_record" or _completed_turn(kind, payload):
                latest = record.get("timestamp")
    if not isinstance(latest, str):
        return False
    try:
        timestamp = datetime.fromisoformat(latest)
    except ValueError:
        return False
    return timestamp.tzinfo is not None and (
        timedelta(0) <= now - timestamp < timedelta(seconds=CODEX_WARM_MAX_IDLE_SECONDS)
    )


def _completed_turn(kind: object, payload: object) -> bool:
    return (
        kind == "event_msg"
        and isinstance(payload, dict)
        and payload.get("type") == "task_complete"
        and bool(payload.get("last_agent_message"))
    )


def read_codex_entries(path: Path) -> tuple[Entry, ...]:
    with path.open(encoding="utf-8", errors="replace") as handle:
        return parse_codex_entries(handle)


def parse_codex_entries(lines: Iterable[str]) -> tuple[Entry, ...]:
    entries: list[Entry] = []
    for line in lines:
        record = _object(line)
        payload = record.get("payload")
        if not isinstance(payload, dict):
            continue
        if record.get("type") == "compacted":
            replacement = payload.get("replacement_history")
            if isinstance(replacement, list):
                rebuilt = [entry for item in replacement if (entry := _entry(item))]
                if rebuilt:
                    entries = rebuilt
                    continue
            summary = payload.get("message")
            if isinstance(summary, str) and summary.strip():
                entries = [Entry("assistant", (TextBlock(summary),), is_compact_summary=True)]
        elif record.get("type") == "response_item" and (entry := _entry(payload)):
            entries.append(entry)
    return tuple(entries)


def _object(raw: object) -> JsonObject:
    if not isinstance(raw, str):
        return {}
    try:
        value: object = json.loads(raw)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _entry(item: object) -> Entry | None:
    if not isinstance(item, dict):
        return None
    kind = item.get("type")
    if kind == "message":
        return _message(item)
    if kind in ("function_call", "custom_tool_call"):
        return _tool_call(item)
    return None


def _message(item: JsonObject) -> Entry | None:
    role, content = item.get("role"), item.get("content")
    if role not in ("user", "assistant") or not isinstance(content, list):
        return None
    text = "\n".join(
        part["text"]
        for part in content
        if isinstance(part, dict)
        and part.get("type") in ("input_text", "output_text")
        and isinstance(part.get("text"), str)
    ).strip()
    if not text or text.split(maxsplit=1)[0] in CODEX_CONTROL_COMMANDS:
        return None
    if role == "user" and text.startswith(("<environment_context>", "# AGENTS.md instructions")):
        return None
    return Entry("user" if role == "user" else "assistant", (TextBlock(text),))


def _tool_call(item: JsonObject) -> Entry | None:
    name, call_id = item.get("name"), item.get("call_id")
    if not isinstance(name, str) or not isinstance(call_id, str):
        return None
    arguments = _object(item.get("arguments"))
    if name == CODEX_SHELL_TOOL:
        name = BASH_TOOL
        arguments["command"] = arguments.get("cmd")
    elif name == CODEX_PATCH_TOOL and isinstance(patch := item.get("input"), str):
        paths = [
            line.split(": ", maxsplit=1)[1]
            for line in patch.splitlines()
            if line.startswith(("*** Update File: ", "*** Add File: ", "*** Delete File: "))
        ]
        arguments["path"] = ", ".join(paths)
    return Entry("assistant", (ToolUseBlock(call_id, name, arguments),))
