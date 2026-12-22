"""Recognise the plugin's commands in a raw prompt and split out their arguments."""

import re
from dataclasses import dataclass

from session_handoff.constants import (
    HAIKU_FLAG,
    HANDOFF_COMMAND_PATTERN,
    HANDOFF_SKILL_NAME,
    LIST_COMMAND_PATTERN,
    SAVINGS_COMMAND_PATTERN,
    SKILL_TOOL,
)
from session_handoff.redact import redact_secrets

_COMMAND = re.compile(HANDOFF_COMMAND_PATTERN)
_SAVINGS_COMMAND = re.compile(SAVINGS_COMMAND_PATTERN)
_LIST_COMMAND = re.compile(LIST_COMMAND_PATTERN)


@dataclass(frozen=True)
class HandoffCommand:
    force_haiku: bool
    focus: str


@dataclass(frozen=True)
class ListCommand:
    selection: str
    """The argument as typed, whitespace normalized; empty when there is none."""


def is_savings_command(prompt: str) -> bool:
    """Whether the prompt is `/savings`, which takes no arguments and ignores any given."""
    return _SAVINGS_COMMAND.match(prompt) is not None


def parse_command(prompt: str) -> HandoffCommand | None:
    """The parsed command, or `None` when the prompt is not `/handoff`."""
    match = _COMMAND.match(prompt)
    if match is None:
        return None
    return _with_arguments(prompt[match.end() :])


def parse_skill_call(payload: object) -> HandoffCommand | None:
    """The handoff a model asked for with the `Skill` tool, or `None` for any other call."""
    if not isinstance(payload, dict):
        return None
    tool_input = payload.get("tool_input")
    if payload.get("tool_name") != SKILL_TOOL or not isinstance(tool_input, dict):
        return None
    skill = tool_input.get("skill")
    if not isinstance(skill, str) or skill.strip().removeprefix("/") != HANDOFF_SKILL_NAME:
        return None
    arguments = tool_input.get("args")
    return _with_arguments(arguments if isinstance(arguments, str) else "")


def _with_arguments(arguments: str) -> HandoffCommand:
    """The focus is redacted because the handoff repeats it."""
    words = arguments.split()
    focus_words = [word for word in words if word != HAIKU_FLAG]
    return HandoffCommand(
        force_haiku=len(focus_words) != len(words),
        focus=redact_secrets(" ".join(focus_words)),
    )


def parse_list_command(prompt: str) -> ListCommand | None:
    """The parsed command, or `None` when the prompt is not `/list`."""
    match = _LIST_COMMAND.match(prompt)
    if match is None:
        return None
    return ListCommand(selection=" ".join(prompt[match.end() :].split()))
