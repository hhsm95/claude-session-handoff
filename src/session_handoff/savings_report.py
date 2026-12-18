"""Pure text of the savings report, from the ledger's folded records."""

from collections import defaultdict
from collections.abc import Iterable

from session_handoff.constants import (
    IDLE_COMPACTION_MIN_IDLE_SECONDS,
    SAVINGS_AUTO_IDLE_LABEL,
    SAVINGS_AUTO_LIMIT_LABEL,
    SAVINGS_AUTO_TRIGGER,
    SAVINGS_COMPACTION_PLURAL,
    SAVINGS_COMPACTION_SINGULAR,
    SAVINGS_COUNT_TEMPLATE,
    SAVINGS_EMPTY_MESSAGE,
    SAVINGS_EXPIRED_TEMPLATE,
    SAVINGS_HEADER_TEMPLATE,
    SAVINGS_LIVE_TEMPLATE,
    SAVINGS_NO_TRIGGER_LABEL,
    SAVINGS_OVERHEAD_TEMPLATE,
    SAVINGS_PERCENT_TEMPLATE,
    SAVINGS_SAVED_TEMPLATE,
    SAVINGS_TRIGGER_SEPARATOR,
    SAVINGS_TRIGGER_TEMPLATE,
    SAVINGS_TRIGGERS_PREFIX,
    SAVINGS_UNKNOWN_TEMPLATE,
    SAVINGS_WITH_TEMPLATE,
    SAVINGS_WITHOUT_TEMPLATE,
)
from session_handoff.ledger import LedgerRecord
from session_handoff.savings import SavingsStatus


def render_report(records: Iterable[LedgerRecord]) -> str:
    """The report over `measured` and `unused` records; `unknown` ones are only counted.

    Savings come only from `measured` records whose cache had expired by the return. With the
    cache alive the saving falls on later turns and cannot be measured, so those compactions are
    only counted, with no token figure of their own.
    """
    everything = list(records)
    if not everything:
        return SAVINGS_EMPTY_MESSAGE
    counted = [record for record in everything if record.status is not SavingsStatus.UNKNOWN]
    unknown_count = len(everything) - len(counted)
    expired, live = _split_by_cache(counted)
    lines = [
        SAVINGS_HEADER_TEMPLATE.format(
            total=_compactions(len(counted)),
            measured=_count(counted, SavingsStatus.MEASURED),
            unused=_count(counted, SavingsStatus.UNUSED),
        )
    ]
    if expired:
        lines.append(SAVINGS_EXPIRED_TEMPLATE.format(count=_compactions(len(expired))))
        lines.extend(_savings_lines(expired))
    if live:
        lines.append(SAVINGS_LIVE_TEMPLATE.format(count=_compactions(len(live))))
    lines.append(
        SAVINGS_OVERHEAD_TEMPLATE.format(
            cached_read=f"{sum(record.compaction_cached_read for record in counted):,}",
            output=f"{sum(record.compaction_output for record in counted):,}",
        )
    )
    if counted:
        lines.append(SAVINGS_TRIGGERS_PREFIX + _triggers(counted))
    if unknown_count:
        lines.append(SAVINGS_UNKNOWN_TEMPLATE.format(count=unknown_count))
    return "\n".join(lines)


def _split_by_cache(records: list[LedgerRecord]) -> tuple[list[LedgerRecord], list[LedgerRecord]]:
    """The `measured` records whose cache had expired, and those whose cache was still alive.

    A record whose gap or TTL is unknown counts as alive, so it never adds to the savings.
    `unused` records belong to neither.
    """
    expired: list[LedgerRecord] = []
    live: list[LedgerRecord] = []
    for record in records:
        if record.status is not SavingsStatus.MEASURED:
            continue
        gap, ttl = record.gap_seconds, record.ttl_seconds
        target = expired if gap is not None and ttl is not None and gap > ttl else live
        target.append(record)
    return expired, live


def _savings_lines(records: list[LedgerRecord]) -> list[str]:
    without = sum(record.counterfactual_uncached for record in records)
    with_compaction = sum(record.actual_uncached for record in records)
    saved = sum(record.saved for record in records)
    width = len(f"{max(without, with_compaction):,}")
    return [
        SAVINGS_WITHOUT_TEMPLATE.format(tokens=f"{without:,}", width=width),
        SAVINGS_WITH_TEMPLATE.format(tokens=f"{with_compaction:,}", width=width),
        SAVINGS_SAVED_TEMPLATE.format(saved=f"{saved:,}", percent=_percent(saved, without)),
    ]


def _compactions(count: int) -> str:
    noun = SAVINGS_COMPACTION_SINGULAR if count == 1 else SAVINGS_COMPACTION_PLURAL
    return SAVINGS_COUNT_TEMPLATE.format(count=count, noun=noun)


def _count(records: list[LedgerRecord], status: SavingsStatus) -> int:
    return sum(record.status is status for record in records)


def _percent(saved: int, without: int) -> str:
    if without == 0:
        return ""
    return SAVINGS_PERCENT_TEMPLATE.format(value=saved / without * 100)


def _trigger_label(record: LedgerRecord) -> str:
    """The trigger, with `auto` split by the idle before it; without that figure it stays `auto`."""
    if record.trigger != SAVINGS_AUTO_TRIGGER or record.idle_before_seconds is None:
        return record.trigger or SAVINGS_NO_TRIGGER_LABEL
    if record.idle_before_seconds >= IDLE_COMPACTION_MIN_IDLE_SECONDS:
        return SAVINGS_AUTO_IDLE_LABEL
    return SAVINGS_AUTO_LIMIT_LABEL


def _triggers(records: list[LedgerRecord]) -> str:
    by_trigger: dict[str, list[LedgerRecord]] = defaultdict(list)
    for record in records:
        by_trigger[_trigger_label(record)].append(record)
    return SAVINGS_TRIGGER_SEPARATOR.join(
        SAVINGS_TRIGGER_TEMPLATE.format(trigger=trigger, count=len(group))
        for trigger, group in sorted(by_trigger.items())
    )
