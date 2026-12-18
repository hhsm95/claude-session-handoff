import io
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from conftest import TranscriptWriter
from session_handoff.entry import run_hook
from session_handoff.hook_runtime import HookDependencies
from session_handoff.storage import project_slug

NOW = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)


def never_called(_digest: str, _system_prompt: str) -> str:
    raise AssertionError("the list command must not call Haiku")


class Clipboard:
    def __init__(self, *, works: bool = True) -> None:
        self.works = works
        self.copied: list[str] = []

    def __call__(self, text: str) -> bool:
        self.copied.append(text)
        return self.works


def save_handoffs(base: Path, cwd: Path, count: int) -> list[Path]:
    """`count` handoffs for `cwd`, returned newest first."""
    folder = base / project_slug(cwd)
    folder.mkdir(parents=True, exist_ok=True)
    paths = []
    for day in range(1, count + 1):
        path = folder / f"202612{day:02d}-120000-abcd{day:04d}.md"
        path.write_text(f"# Handoff: work of day {day}\n\n## Goal\n", encoding="utf-8")
        paths.append(path)
    return paths[::-1]


def run_list(
    tmp_path: Path,
    prompt: str,
    *,
    transcript: Path,
    clipboard: Clipboard | None = None,
    base: Path | None = None,
) -> str:
    stdout = io.StringIO()
    dependencies = HookDependencies(
        now=lambda: NOW,
        base_dir=base if base is not None else tmp_path / "handoffs",
        run_haiku=never_called,
        copy_to_clipboard=clipboard if clipboard is not None else Clipboard(),
    )
    payload = {
        "prompt": prompt,
        "session_id": "live",
        "transcript_path": str(transcript),
        "cwd": str(tmp_path),
    }
    run_hook(json.dumps(payload), stdout, dependencies)
    return stdout.getvalue()


def blocked_reason(output: str) -> str:
    answer = json.loads(output)
    assert answer["decision"] == "block"
    reason: str = answer["reason"]
    return reason


@pytest.fixture
def busy_transcript(write_transcript: TranscriptWriter) -> Path:
    return write_transcript(NOW, cache_1h=True)


@pytest.fixture
def fresh_transcript(tmp_path: Path) -> Path:
    path = tmp_path / "fresh.jsonl"
    record = {
        "type": "user",
        "isSidechain": False,
        "timestamp": NOW.isoformat(),
        "message": {"role": "user", "content": "/session-handoff:list"},
    }
    path.write_text(json.dumps(record) + "\n", encoding="utf-8")
    return path


def test_no_handoffs_blocks_with_a_short_message(tmp_path: Path, busy_transcript: Path) -> None:
    reason = blocked_reason(run_list(tmp_path, "/list", transcript=busy_transcript))

    assert "no handoffs" in reason.lower()


def test_a_session_with_history_gets_the_listing_without_the_model(
    tmp_path: Path, busy_transcript: Path
) -> None:
    paths = save_handoffs(tmp_path / "handoffs", tmp_path, 3)
    clipboard = Clipboard()

    reason = blocked_reason(
        run_list(tmp_path, "/session-handoff:list", transcript=busy_transcript, clipboard=clipboard)
    )

    assert "1. 2026-12-03" in reason
    assert f"@{paths[0]}" in reason and f"@{paths[2]}" in reason
    assert clipboard.copied == []


@pytest.mark.parametrize("missing", [False, True])
def test_a_fresh_session_gets_the_picker(
    tmp_path: Path, fresh_transcript: Path, missing: bool
) -> None:
    paths = save_handoffs(tmp_path / "handoffs", tmp_path, 2)
    if missing:
        fresh_transcript.unlink()

    answer = json.loads(run_list(tmp_path, "/list", transcript=fresh_transcript))

    assert "decision" not in answer
    context = answer["hookSpecificOutput"]["additionalContext"]
    assert "AskUserQuestion" in context
    assert str(paths[1]) in context


def test_a_fresh_session_with_one_handoff_copies_it_without_the_model(
    tmp_path: Path, fresh_transcript: Path
) -> None:
    (path,) = save_handoffs(tmp_path / "handoffs", tmp_path, 1)
    clipboard = Clipboard()

    reason = blocked_reason(
        run_list(tmp_path, "/list", transcript=fresh_transcript, clipboard=clipboard)
    )

    assert clipboard.copied == [f"@{path}"]
    assert f"@{path}" in reason
    assert "already in your clipboard" in reason


def test_a_number_copies_that_resume_line(tmp_path: Path, fresh_transcript: Path) -> None:
    paths = save_handoffs(tmp_path / "handoffs", tmp_path, 3)
    clipboard = Clipboard()

    reason = blocked_reason(
        run_list(tmp_path, "/list 2", transcript=fresh_transcript, clipboard=clipboard)
    )

    assert clipboard.copied == [f"@{paths[1]}"]
    assert f"@{paths[1]}" in reason
    assert "already in your clipboard" in reason


def test_without_a_clipboard_the_line_is_shown_without_claiming_it_was_copied(
    tmp_path: Path, busy_transcript: Path
) -> None:
    paths = save_handoffs(tmp_path / "handoffs", tmp_path, 2)

    reason = blocked_reason(
        run_list(tmp_path, "/list 1", transcript=busy_transcript, clipboard=Clipboard(works=False))
    )

    assert f"@{paths[0]}" in reason
    assert "already in your clipboard" not in reason


@pytest.mark.parametrize("prompt", ["/list 9", "/list zero"])
def test_a_bad_selection_explains_and_copies_nothing(
    tmp_path: Path, busy_transcript: Path, prompt: str
) -> None:
    save_handoffs(tmp_path / "handoffs", tmp_path, 2)
    clipboard = Clipboard()

    reason = blocked_reason(
        run_list(tmp_path, prompt, transcript=busy_transcript, clipboard=clipboard)
    )

    assert "between 1 and 2" in reason
    assert clipboard.copied == []


def test_a_failure_still_ends_in_a_block(tmp_path: Path) -> None:
    save_handoffs(tmp_path / "handoffs", tmp_path, 2)
    unreadable = tmp_path / "transcript-folder"
    unreadable.mkdir()

    reason = blocked_reason(run_list(tmp_path, "/list", transcript=unreadable))

    assert reason.startswith("Listing handoffs failed:")
