from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from session_handoff.handoff_list import (
    SavedHandoff,
    list_handoffs,
    render_listing,
    render_picker_context,
    select_handoff,
)

CENTRAL = timezone(timedelta(hours=-6))


def write(folder: Path, name: str, text: str = "# Handoff: a title\n\n## Goal\n") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(text, encoding="utf-8")
    return path


def saved(number: int, title: str = "title") -> SavedHandoff:
    return SavedHandoff(
        path=Path(f"/h/2026120{number}-120000-abc.md"),
        saved_at=datetime(2026, 12, number, 12, 0, tzinfo=UTC),
        title=title,
    )


def test_a_missing_folder_has_no_handoffs(tmp_path: Path) -> None:
    assert list_handoffs(tmp_path / "missing") == ()


def test_only_handoffs_are_listed_newest_first(tmp_path: Path) -> None:
    older = write(tmp_path, "20261201-080000-aaaa1111.md")
    newer = write(tmp_path, "20261217-235701-e43eb30d.md")
    write(tmp_path, "20261217-235701-e43eb30d.digest.md")
    write(tmp_path, "20261216-100000-bbbb2222.compact.md")
    write(tmp_path, "notes.md")
    write(tmp_path, "handoff.log")

    listed = list_handoffs(tmp_path)

    assert [item.path for item in listed] == [newer, older]
    assert listed[0].saved_at == datetime(2026, 12, 17, 23, 57, 1, tzinfo=UTC)


def test_the_title_comes_from_the_first_line(tmp_path: Path) -> None:
    write(tmp_path, "20261217-235701-e43eb30d.md", "# Handoff: props — grupo 4\n\n## Goal\n")

    assert list_handoffs(tmp_path)[0].title == "props — grupo 4"


@pytest.mark.parametrize("text", ["", "no heading here\n", "# Handoff\n", "# Handoff:   \n"])
def test_a_missing_title_falls_back_to_the_file_name(tmp_path: Path, text: str) -> None:
    write(tmp_path, "20261217-235701-e43eb30d.md", text)

    assert list_handoffs(tmp_path)[0].title == "20261217-235701-e43eb30d.md"


def test_a_long_title_is_shortened(tmp_path: Path) -> None:
    write(tmp_path, "20261217-235701-e43eb30d.md", "# Handoff: " + "x" * 200 + "\n")

    title = list_handoffs(tmp_path)[0].title

    assert len(title) == 80
    assert title.endswith("…")


@pytest.mark.parametrize(("selection", "expected"), [("1", 0), ("2", 1), (" 2 ", 1)])
def test_a_number_selects_from_one(selection: str, expected: int) -> None:
    handoffs = (saved(2), saved(1))

    assert select_handoff(handoffs, selection) == handoffs[expected]


@pytest.mark.parametrize("selection", ["0", "3", "-1", "two", "1.5", ""])
def test_anything_else_selects_nothing(selection: str) -> None:
    assert select_handoff((saved(2), saved(1)), selection) is None


def test_the_listing_numbers_each_handoff_with_local_time_and_resume_line() -> None:
    second, first = saved(2, "second"), saved(1, "first")

    text = render_listing((second, first), CENTRAL)

    assert f"1. 2026-12-02 06:00 · second\n   @{second.path}" in text
    assert f"2. 2026-12-01 06:00 · first\n   @{first.path}" in text
    assert "/session-handoff:list <number>" in text


def test_the_picker_context_offers_the_newest_four_and_lists_them_all() -> None:
    handoffs = tuple(saved(number, f"title {number}") for number in range(6, 0, -1))

    text = render_picker_context(handoffs, CENTRAL)

    assert "AskUserQuestion" in text
    assert f"6. 2026-12-01 06:00 · title 1 — {handoffs[-1].path}" in text
    assert "first 4" in text
