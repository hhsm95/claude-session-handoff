import io
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pytest import MonkeyPatch

from session_handoff import codex_hook
from session_handoff.codex_transcript import has_recent_model_activity, parse_codex_entries
from session_handoff.digest import build_digest


def _record(kind: str, **payload: object) -> str:
    return json.dumps({"type": kind, "payload": payload})


def _message(role: str, text: str) -> dict[str, object]:
    return {
        "type": "message",
        "role": role,
        "content": [{"type": "input_text" if role == "user" else "output_text", "text": text}],
    }


def test_codex_rollout_uses_compaction_replacement_and_skips_private_items() -> None:
    entries = parse_codex_entries(
        [
            _record("response_item", **_message("user", "Stale context")),
            _record("compacted", replacement_history=[_message("user", "Previous progress")]),
            "{",
            _record("response_item", type="reasoning", content="Private reasoning"),
            _record("response_item", **_message("developer", "Internal setup")),
            _record("response_item", **_message("user", ":handoff current priorities")),
            _record(
                "response_item",
                type="function_call",
                name="exec_command",
                call_id="call",
                arguments=json.dumps({"cmd": "git status"}),
            ),
        ]
    )
    digest = build_digest(entries)
    assert "Previous progress" in digest
    assert "Bash(command=git status)" in digest
    for omitted in ("Stale context", "Private reasoning", "Internal setup", ":handoff"):
        assert omitted not in digest


def test_codex_hook_saves_lists_and_selects_without_resending_prompt(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    monkeypatch.setattr(codex_hook, "copy_to_clipboard", lambda _: False)
    project = tmp_path / "project"
    project.mkdir()
    transcript = tmp_path / "rollout.jsonl"
    monkeypatch.setattr(codex_hook, "_logged_in_with_chatgpt", lambda _: True)
    transcript.write_text(
        _record("session_meta", model_provider="openai")
        + "\n"
        + _record("response_item", **_message("user", "Fix the parser"))
    )
    prompts: list[str] = []

    def summarize(prompt: str) -> str:
        prompts.append(prompt)
        return (
            "# Handoff: Parser\n\n## Goal\nFix it\n\n## Current state\nOpen\n\n## Next steps\nTest"
        )

    def submit(prompt: str) -> str:
        stdout = io.StringIO()
        codex_hook.run_hook(
            json.dumps(
                {
                    "hook_event_name": "UserPromptSubmit",
                    "prompt": prompt,
                    "cwd": str(project),
                    "session_id": "deadbeef",
                    "turn_id": "expected",
                    "transcript_path": str(transcript),
                }
            ),
            stdout,
            tmp_path / "handoffs",
            run_summary=summarize,
        )
        return stdout.getvalue()

    assert submit("Continue") == ""
    result = json.loads(submit(":handoff --cold prioritize coverage"))
    assert result["decision"] == "block"
    assert len(prompts) == 1
    assert "Fix the parser" in prompts[0]
    assert "prioritize coverage" in prompts[0]
    assert "--cold" not in prompts[0]
    documents = list((tmp_path / "handoffs").glob("*/*-deadbeef.md"))
    assert len(documents) == 1
    assert "## Branch / commits" in documents[0].read_text()
    listing = json.loads(submit(":handoffs"))
    assert listing["decision"] == "block"
    assert ":handoffs <number>" in listing["reason"]
    selection = json.loads(submit(":handoffs 1"))
    assert selection["decision"] == "block"
    assert selection["reason"] in result["reason"]
    assert "GPT-6 Luna" in result["reason"]
    assert len(prompts) == 1


def test_codex_hook_blocks_failed_generation(tmp_path: Path) -> None:
    stdout = io.StringIO()
    codex_hook.run_hook(
        json.dumps(
            {
                "hook_event_name": "UserPromptSubmit",
                "prompt": ":handoff",
                "cwd": str(tmp_path),
                "session_id": "deadbeef",
                "transcript_path": str(tmp_path / "missing.jsonl"),
            }
        ),
        stdout,
        tmp_path / "handoffs",
    )
    result = json.loads(stdout.getvalue())
    assert result["decision"] == "block"
    assert "Could not complete" in result["reason"]


def test_warm_handoff_uses_current_turn_and_saves_once(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    monkeypatch.setattr(codex_hook, "copy_to_clipboard", lambda _: False)
    transcript = tmp_path / "rollout.jsonl"
    monkeypatch.setattr(codex_hook, "_logged_in_with_chatgpt", lambda _: True)
    ancient = (datetime.now(UTC) - timedelta(days=2)).isoformat()
    transcript.write_text(
        "\n".join(
            [
                _record("session_meta", model_provider="openai"),
                _record("response_item", **_message("user", "Fix the parser")),
                json.dumps({"type": "token_usage_record", "timestamp": ancient}),
            ]
        )
    )

    def unexpected_summary(_: str) -> str:
        raise AssertionError("Warm handoff opened a separate session")

    def submit(event: str, **fields: object) -> dict[str, object]:
        stream = io.StringIO()
        codex_hook.run_hook(
            json.dumps(
                {
                    "hook_event_name": event,
                    "cwd": str(tmp_path),
                    "session_id": "deadbeef",
                    "transcript_path": str(transcript),
                    **fields,
                }
            ),
            stream,
            tmp_path / "handoffs",
            run_summary=unexpected_summary,
        )
        output: dict[str, object] = json.loads(stream.getvalue())
        return output

    warm = submit("UserPromptSubmit", turn_id="expected", prompt=":handoff prioritize coverage")
    assert "decision" not in warm
    assert "prioritize coverage" in json.dumps(warm["hookSpecificOutput"])
    assert "Fix the parser" not in json.dumps(warm)
    answer = "# Handoff: Parser\n\n## Goal\nFix it\n\n## Current state\nOpen\n\n## Next steps\nTest"
    assert submit("Stop", turn_id="unrelated", last_assistant_message=answer) == {}
    usage = _record(
        "token_usage_record",
        response_id="one",
        root_turn_id="expected",
        turn_id="expected",
        usage={"input_tokens": 10000, "cached_input_tokens": 9400},
    )
    unrelated = _record(
        "token_usage_record",
        response_id="two",
        root_turn_id="expected",
        turn_id="subagent",
        usage={"input_tokens": 2000, "cached_input_tokens": 0},
    )
    with transcript.open("a") as handle:
        handle.write("\n" + "\n".join((usage, unrelated, usage)))
    saved = submit("Stop", turn_id="expected", last_assistant_message=answer)
    assert "Warm handoff saved" in str(saved["systemMessage"])
    log = (tmp_path / "handoffs/handoff.log").read_text()
    assert "input_tokens=10000 cached_input_tokens=9400 cached_ratio=0.9400" in log
    assert submit("Stop", turn_id="expected", last_assistant_message=answer) == {}
    assert len(list((tmp_path / "handoffs").glob("*/*-deadbeef.md"))) == 1


def test_cache_heuristic_rejects_old_and_post_compaction_activity(tmp_path: Path) -> None:
    now = datetime.now(UTC)
    rollout = tmp_path / "rollout.jsonl"
    old = json.dumps(
        {"type": "token_usage_record", "timestamp": (now - timedelta(hours=1)).isoformat()}
    )
    rollout.write_text(old)
    assert not has_recent_model_activity(rollout, now)
    recent = json.dumps({"type": "token_usage_record", "timestamp": now.isoformat()})
    rollout.write_text(recent + "\n" + _record("compacted", message="Previous progress"))
    assert not has_recent_model_activity(rollout, now)


def test_custom_provider_keeps_time_based_fallback(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    monkeypatch.setattr(codex_hook, "_logged_in_with_chatgpt", lambda _: True)
    rollout = tmp_path / "rollout.jsonl"
    rollout.write_text(_record("session_meta", model_provider="custom"))
    assert not codex_hook._prefer_warm(rollout, tmp_path)
    with rollout.open("a") as handle:
        handle.write(
            "\n"
            + json.dumps({"type": "token_usage_record", "timestamp": datetime.now(UTC).isoformat()})
        )
    assert codex_hook._prefer_warm(rollout, tmp_path)
