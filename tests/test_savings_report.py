from dataclasses import replace

import pytest

from session_handoff.constants import IDLE_COMPACTION_MIN_IDLE_SECONDS
from session_handoff.ledger import LedgerRecord
from session_handoff.savings import SavingsStatus
from session_handoff.savings_report import render_report

TTL_SECONDS = 3_600

BASE = LedgerRecord(
    session_id="s1",
    boundary_uuid="b",
    project="p",
    timestamp=None,
    trigger="auto",
    status=SavingsStatus.MEASURED,
    pre_tokens=None,
    post_tokens=None,
    gap_seconds=None,
    ttl_seconds=None,
    counterfactual_uncached=0,
    actual_uncached=0,
    saved=0,
    compaction_cached_read=0,
    compaction_output=0,
    plugin_version="x",
    recorded_at="t",
)


def measured(
    *,
    trigger: str = "auto",
    without: int,
    with_: int,
    expired: bool = True,
    cached_read: int = 0,
    output: int = 0,
    idle_before: int | None = None,
) -> LedgerRecord:
    gap = TTL_SECONDS + 1 if expired else TTL_SECONDS
    return replace(
        BASE,
        trigger=trigger,
        idle_before_seconds=idle_before,
        gap_seconds=gap,
        ttl_seconds=TTL_SECONDS,
        counterfactual_uncached=without,
        actual_uncached=with_,
        saved=without - with_,
        compaction_cached_read=cached_read,
        compaction_output=output,
    )


def unused(*, trigger: str = "auto", cached_read: int = 0, output: int = 0) -> LedgerRecord:
    return replace(
        BASE,
        trigger=trigger,
        status=SavingsStatus.UNUSED,
        compaction_cached_read=cached_read,
        compaction_output=output,
    )


def test_report_splits_savings_by_whether_the_cache_had_expired() -> None:
    records = [
        measured(without=1_000_000, with_=250_000, cached_read=1_000_000, output=10_000),
        measured(without=500_000, with_=250_000, cached_read=600_000, output=5_000),
        measured(trigger="manual", without=2_000, with_=50_000, expired=False, output=1_000),
        unused(cached_read=400_000, output=2_000),
        replace(BASE, status=SavingsStatus.UNKNOWN),
    ]

    report = render_report(records)

    assert report.splitlines() == [
        "Compaction savings (4 compactions: 3 measured, 1 unused)",
        "  Cache expired before you came back (2 compactions):",
        "    Uncached tokens without compacting: 1,500,000",
        "    Uncached tokens with compacting:      500,000",
        "    Saved: 1,000,000 tokens (66.7%)",
        "  Cache still alive (1 compaction): not counted;"
        " they save on later turns, which can't be measured",
        "  Compaction overhead: 2,000,000 cached read, 18,000 output",
        "  By trigger: auto 3 · manual 1",
        "  Not measurable (unknown cache TTL or metadata): 1",
    ]


def test_the_cache_counts_as_expired_only_when_the_gap_exceeds_its_ttl() -> None:
    at_ttl = measured(without=10, with_=500, expired=False)
    over_ttl = measured(without=1_000, with_=100)

    report = render_report([at_ttl, over_ttl])

    assert "Cache expired before you came back (1 compaction):" in report
    assert "Saved: 900 tokens (90.0%)" in report
    assert "Cache still alive (1 compaction): not counted" in report


EXPIRED_RECORD = measured(without=1_000, with_=100)


@pytest.mark.parametrize(
    "legacy",
    [replace(EXPIRED_RECORD, gap_seconds=None), replace(EXPIRED_RECORD, ttl_seconds=None)],
    ids=["no gap", "no ttl"],
)
def test_a_measured_record_without_gap_or_ttl_is_not_counted_as_savings(
    legacy: LedgerRecord,
) -> None:

    report = render_report([legacy])

    assert "Cache expired" not in report
    assert "Cache still alive (1 compaction)" in report


def test_compactions_with_the_cache_alive_never_lower_the_savings() -> None:
    records = [
        measured(without=1_000, with_=250),
        measured(without=10, with_=1_000_000, expired=False),
    ]

    report = render_report(records)

    assert "Saved: 750 tokens (75.0%)" in report


def test_without_compactions_on_a_live_cache_their_line_is_left_out() -> None:
    report = render_report([measured(without=100, with_=40)])

    assert "Cache still alive" not in report


def test_automatic_compactions_split_into_idle_and_limit_by_the_idle_before_them() -> None:
    records = [
        measured(without=1_000, with_=200, idle_before=IDLE_COMPACTION_MIN_IDLE_SECONDS),
        measured(without=1_000, with_=900, idle_before=IDLE_COMPACTION_MIN_IDLE_SECONDS - 1),
        measured(without=400, with_=400, idle_before=None),
        measured(trigger="manual", without=500, with_=250, idle_before=10 * 3_600),
        unused(),
    ]

    report = render_report(records)

    # the unused one carries no idle, so it stays plain `auto`
    assert "  By trigger: auto 2 · auto idle 1 · auto limit 1 · manual 1" in report.splitlines()


def test_unused_compactions_count_apart_and_add_only_their_overhead() -> None:
    report = render_report(
        [measured(without=100, with_=40, cached_read=7, output=1), unused(cached_read=3, output=2)]
    )

    assert "(2 compactions: 1 measured, 1 unused)" in report
    assert "Saved: 60 tokens (60.0%)" in report
    assert "10 cached read, 3 output" in report


def test_token_lines_align_on_the_larger_figure() -> None:
    report = render_report([measured(without=1, with_=123_456_789)])

    assert "    Uncached tokens without compacting:           1" in report.splitlines()
    assert "    Uncached tokens with compacting:    123,456,789" in report.splitlines()


def test_percentage_has_one_decimal_and_can_be_negative() -> None:
    report = render_report([measured(without=300, with_=400)])

    assert "Saved: -100 tokens (-33.3%)" in report


def test_without_measured_compactions_on_an_expired_cache_the_savings_block_is_left_out() -> None:
    report = render_report([unused(), unused(trigger="manual")])

    assert "Cache expired" not in report
    assert "Saved" not in report
    assert "%" not in report
    assert "By trigger: auto 1 · manual 1" in report


def test_live_compactions_show_no_token_figure_of_their_own() -> None:
    records = [
        measured(without=1_000, with_=300, expired=False),
        measured(without=10, with_=100_000, expired=False),
    ]

    report = render_report(records)

    assert "Cache still alive (2 compactions)" in report
    assert "100,000" not in report
    assert "700" not in report
    assert "Estimate" not in report


def test_the_header_says_compaction_for_a_single_one() -> None:
    report = render_report([measured(without=100, with_=40)])

    assert report.splitlines()[0] == "Compaction savings (1 compaction: 1 measured, 0 unused)"


def test_unknown_records_are_only_counted() -> None:
    unknown = replace(
        BASE, status=SavingsStatus.UNKNOWN, counterfactual_uncached=999, compaction_output=999
    )

    report = render_report([unknown, unknown])

    assert "(0 compactions: 0 measured, 0 unused)" in report
    assert "999" not in report
    assert "unknown cache TTL or metadata): 2" in report


def test_empty_ledger_says_no_compactions_were_found() -> None:
    report = render_report([])

    assert "no compactions found" in report.lower()
    assert "Compaction savings" not in report
