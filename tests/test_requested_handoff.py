"""A handoff the user asked for in their own words: the model loads the command with `Skill`."""

import io
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from conftest import GIT_WORST_CASE_COMMANDS, TranscriptWriter
from session_handoff.constants import (
    CLIPBOARD_TIMEOUT_SECONDS,
    GIT_TIMEOUT_SECONDS,
    LOG_FILE_NAME,
    WARM_CONTEXT_MAX_CHARS,
)
from session_handoff.entry import dispatch_hook
from session_handoff.haiku import HaikuError
from session_handoff.hook_runtime import HookDependencies

NOW = datetime(2026, 5, 1, 12, 0, tzinfo=UTC)
JUST_NOW = NOW - timedelta(minutes=1)
LONG_AGO = NOW - timedelta(hours=5)
HANDOFF_SKILL = "session-handoff:handoff"
HOOKS_FILE = Path(__file__).resolve().parent.parent / "hooks" / "hooks.json"


def unused_haiku(_digest: str, _system_prompt: str) -> str:
    raise HaikuError("must not be called")


def dispatch(
    tmp_path: Path, transcript: Path, tool_input: object, copied: list[str], **extra: object
) -> str:
    def copy(text: str) -> bool:
        copied.append(text)
        return True

    payload = {
        "hook_event_name": "PostToolUse",
        "tool_name": "Skill",
        "tool_input": tool_input,
        "session_id": "0f3a9c21-aaaa",
        "transcript_path": str(transcript),
        "cwd": str(tmp_path),
        **extra,
    }
    stdout = io.StringIO()
    dependencies = HookDependencies(
        now=lambda: NOW,
        base_dir=tmp_path / "handoffs",
        run_haiku=unused_haiku,
        copy_to_clipboard=copy,
    )
    dispatch_hook(json.dumps(payload), stdout, dependencies)
    return stdout.getvalue()


def context_of(output: str) -> str:
    parsed = json.loads(output)
    assert "decision" not in parsed
    assert parsed["hookSpecificOutput"]["hookEventName"] == "PostToolUse"
    return str(parsed["hookSpecificOutput"]["additionalContext"])


@pytest.mark.parametrize("last_activity", [JUST_NOW, LONG_AGO])
def test_a_request_gets_the_warm_block_whatever_the_idle_time(
    tmp_path: Path, write_transcript: TranscriptWriter, last_activity: datetime
) -> None:
    transcript = write_transcript(last_activity, cache_1h=True)
    copied: list[str] = []

    output = dispatch(
        tmp_path, transcript, {"skill": HANDOFF_SKILL, "args": "the parser bug"}, copied
    )

    context = context_of(output)
    digest = next((tmp_path / "handoffs").rglob("*.digest.md"))
    target = digest.with_name(digest.name.removesuffix(".digest.md") + ".md")
    assert context.startswith("<session-handoff>")
    assert f"Target file (absolute path): {target}" in context
    assert "User priority: the parser bug" in context
    assert copied == [f"@{target}"]


def test_a_request_with_a_focus_asks_the_answer_to_name_it_before_the_resume_line(
    tmp_path: Path, write_transcript: TranscriptWriter
) -> None:
    transcript = write_transcript(JUST_NOW, cache_1h=True)

    output = dispatch(tmp_path, transcript, {"skill": HANDOFF_SKILL, "args": "the parser"}, [])

    context = context_of(output)
    digest = next((tmp_path / "handoffs").rglob("*.digest.md"))
    target = digest.with_name(digest.name.removesuffix(".digest.md") + ".md")
    lines = context.splitlines()
    ready = lines.index("Handoff ready. To resume: /clear, then paste this line:")
    assert lines[ready - 1].startswith("**Focus:**")
    assert lines[ready + 1] == f"@{target}"


@pytest.mark.parametrize(
    "tool_input", [{"skill": HANDOFF_SKILL}, {"skill": HANDOFF_SKILL, "args": ""}]
)
def test_a_request_without_a_focus_does_not_mention_one(
    tmp_path: Path, write_transcript: TranscriptWriter, tool_input: dict[str, str]
) -> None:
    transcript = write_transcript(JUST_NOW, cache_1h=True)

    context = context_of(dispatch(tmp_path, transcript, tool_input, []))

    assert "User priority" not in context
    assert "Focus" not in context


def test_a_request_with_a_huge_focus_stays_under_the_context_limit(
    tmp_path: Path, write_transcript: TranscriptWriter
) -> None:
    transcript = write_transcript(JUST_NOW, cache_1h=True)

    output = dispatch(tmp_path, transcript, {"skill": HANDOFF_SKILL, "args": "word " * 3000}, [])

    assert len(context_of(output)) <= WARM_CONTEXT_MAX_CHARS


@pytest.mark.parametrize(
    ("tool_input", "extra"),
    [
        ({"skill": "handoff"}, {}),
        ({"skill": "other:handoff"}, {}),
        ({"skill": "session-handoff:list"}, {}),
        ({"skill": "session-handoff:savings"}, {}),
        ({"skill": 7}, {}),
        ({}, {}),
        ("session-handoff:handoff", {}),
        ({"skill": HANDOFF_SKILL}, {"tool_name": "Bash"}),
    ],
)
def test_anything_else_gets_no_output_and_writes_nothing(
    tmp_path: Path,
    write_transcript: TranscriptWriter,
    tool_input: object,
    extra: dict[str, object],
) -> None:
    transcript = write_transcript(JUST_NOW, cache_1h=True)

    output = dispatch(tmp_path, transcript, tool_input, [], **extra)

    assert output == ""
    assert not (tmp_path / "handoffs").exists()


@pytest.mark.parametrize("skill", ["/session-handoff:handoff", " session-handoff:handoff "])
def test_the_command_name_is_recognised_with_a_slash_or_spaces(
    tmp_path: Path, write_transcript: TranscriptWriter, skill: str
) -> None:
    transcript = write_transcript(JUST_NOW, cache_1h=True)

    assert "Target file" in context_of(dispatch(tmp_path, transcript, {"skill": skill}, []))


def test_the_haiku_flag_is_dropped_and_the_request_stays_warm(
    tmp_path: Path, write_transcript: TranscriptWriter
) -> None:
    transcript = write_transcript(LONG_AGO, cache_1h=True)

    output = dispatch(
        tmp_path, transcript, {"skill": HANDOFF_SKILL, "args": "--haiku the parser"}, []
    )

    assert "User priority: the parser\n" in context_of(output)


def test_a_subagent_is_told_why_it_cannot_write_one_and_nothing_is_written(
    tmp_path: Path, write_transcript: TranscriptWriter
) -> None:
    transcript = write_transcript(JUST_NOW, cache_1h=True)
    copied: list[str] = []

    output = dispatch(tmp_path, transcript, {"skill": HANDOFF_SKILL}, copied, agent_id="a1")

    context = context_of(output)
    assert "only the main conversation can write one" in context
    assert "Target file" not in context
    assert copied == []
    assert not (tmp_path / "handoffs").exists()


def test_a_failure_is_logged_and_the_model_is_told_to_report_it(tmp_path: Path) -> None:
    output = dispatch(tmp_path, tmp_path / "missing.jsonl", {"skill": HANDOFF_SKILL}, [])

    context = context_of(output)
    assert "Reply only with this sentence: Handoff failed: " in context
    assert "Do not write a handoff" in context
    assert "Target file" not in context
    log = (tmp_path / "handoffs" / LOG_FILE_NAME).read_text(encoding="utf-8")
    assert "Traceback" in log


def test_the_hook_only_runs_for_the_skill_tool_and_has_time_to_finish() -> None:
    group = json.loads(HOOKS_FILE.read_text(encoding="utf-8"))["hooks"]["PostToolUse"][0]
    margin_seconds = 10

    worst_case = (
        len(GIT_WORST_CASE_COMMANDS) * GIT_TIMEOUT_SECONDS
        + CLIPBOARD_TIMEOUT_SECONDS
        + margin_seconds
    )

    assert group["matcher"] == "Skill"
    assert worst_case < group["hooks"][0]["timeout"]
