"""The saved handoffs of one project: find them, pick one, and render them for `/list`."""

import re
from dataclasses import dataclass
from datetime import UTC, datetime, tzinfo
from pathlib import Path

from session_handoff.constants import (
    FILE_TIMESTAMP_FORMAT,
    HANDOFF_FILE_SUFFIX,
    HANDOFF_STEM_PATTERN,
    HANDOFF_TITLE_PREFIX,
    LIST_DATE_FORMAT,
    LIST_ENTRY_TEMPLATE,
    LIST_FOOTER,
    LIST_HEADER,
    LIST_PICKER_ENTRY_TEMPLATE,
    LIST_PICKER_MAX_OPTIONS,
    LIST_PICKER_TEMPLATE,
    LIST_TITLE_ELLIPSIS,
    LIST_TITLE_MAX_CHARS,
    SECTION_SEPARATOR,
)

_HANDOFF_FILE = re.compile(rf"(?P<stem>{HANDOFF_STEM_PATTERN}){re.escape(HANDOFF_FILE_SUFFIX)}")
_TIMESTAMP_CHARS = len("YYYYmmdd-HHMMSS")  # the stem starts with `FILE_TIMESTAMP_FORMAT`
_TITLE_SEPARATOR = ":"


@dataclass(frozen=True)
class SavedHandoff:
    path: Path
    saved_at: datetime
    """When it was written, in UTC, as its file name records it."""
    title: str


def list_handoffs(project_dir: Path) -> tuple[SavedHandoff, ...]:
    """The handoffs in `project_dir`, newest first; digests and summaries are skipped."""
    if not project_dir.is_dir():
        return ()
    handoffs = []
    for path in project_dir.iterdir():
        match = _HANDOFF_FILE.fullmatch(path.name)
        if match is None or not path.is_file():
            continue
        saved_at = datetime.strptime(
            match["stem"][:_TIMESTAMP_CHARS], FILE_TIMESTAMP_FORMAT
        ).replace(tzinfo=UTC)
        handoffs.append(SavedHandoff(path=path, saved_at=saved_at, title=_title_of(path)))
    return tuple(sorted(handoffs, key=lambda item: item.path.name, reverse=True))


def select_handoff(handoffs: tuple[SavedHandoff, ...], selection: str) -> SavedHandoff | None:
    """The handoff numbered `selection` (from 1, as listed), or `None` for anything else."""
    text = selection.strip()
    if not (text.isascii() and text.isdigit()):
        return None
    number = int(text)
    return handoffs[number - 1] if 1 <= number <= len(handoffs) else None


def render_listing(
    handoffs: tuple[SavedHandoff, ...], local_tz: tzinfo, *, footer: str = LIST_FOOTER
) -> str:
    entries = "\n".join(
        LIST_ENTRY_TEMPLATE.format(
            number=number,
            saved_at=_local_time(item, local_tz),
            title=item.title,
            path=item.path,
        )
        for number, item in enumerate(handoffs, start=1)
    )
    return SECTION_SEPARATOR.join((LIST_HEADER, entries, footer))


def render_picker_context(handoffs: tuple[SavedHandoff, ...], local_tz: tzinfo) -> str:
    """Instructions for the model to offer the newest handoffs in a picker and load the choice."""
    entries = "\n".join(
        LIST_PICKER_ENTRY_TEMPLATE.format(
            number=number,
            saved_at=_local_time(item, local_tz),
            title=item.title,
            path=item.path,
        )
        for number, item in enumerate(handoffs, start=1)
    )
    options = min(LIST_PICKER_MAX_OPTIONS, len(handoffs))
    return LIST_PICKER_TEMPLATE.format(options=options, entries=entries)


def _local_time(item: SavedHandoff, local_tz: tzinfo) -> str:
    return item.saved_at.astimezone(local_tz).strftime(LIST_DATE_FORMAT)


def _title_of(path: Path) -> str:
    """The text after `# Handoff:` on the first line, shortened; else the file name."""
    try:
        with path.open(encoding="utf-8", errors="replace") as handle:
            first_line = handle.readline().strip()
    except OSError:
        return path.name
    if not first_line.startswith(HANDOFF_TITLE_PREFIX):
        return path.name
    title = first_line.removeprefix(HANDOFF_TITLE_PREFIX).lstrip(_TITLE_SEPARATOR).strip()
    if not title:
        return path.name
    if len(title) > LIST_TITLE_MAX_CHARS:
        return title[: LIST_TITLE_MAX_CHARS - len(LIST_TITLE_ELLIPSIS)] + LIST_TITLE_ELLIPSIS
    return title
