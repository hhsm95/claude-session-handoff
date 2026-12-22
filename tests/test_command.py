import pytest

from session_handoff.command import (
    HandoffCommand,
    ListCommand,
    is_savings_command,
    parse_command,
    parse_list_command,
)


@pytest.mark.parametrize(
    "prompt",
    ["/savings", "/session-handoff:savings", "  /savings", "\t/savings\n", "/savings extra words"],
)
def test_savings_command_is_recognised(prompt: str) -> None:
    assert is_savings_command(prompt)
    assert parse_command(prompt) is None


@pytest.mark.parametrize(
    "prompt",
    ["/savingsx", "please /savings", "", "/handoff", "/session-handoff:savingsx", "//savings"],
)
def test_other_prompts_are_not_the_savings_command(prompt: str) -> None:
    assert not is_savings_command(prompt)


@pytest.mark.parametrize(
    "prompt",
    ["/handoff", "/session-handoff:handoff", "   /handoff", "\t/handoff\n", "/handoff  "],
)
def test_bare_command_has_no_focus_and_no_flag(prompt: str) -> None:
    assert parse_command(prompt) == HandoffCommand(force_haiku=False, focus="")


def test_arguments_become_the_focus_with_whitespace_normalized() -> None:
    command = parse_command("/handoff   continue  with\nthe parser ")

    assert command == HandoffCommand(force_haiku=False, focus="continue with the parser")


@pytest.mark.parametrize(
    ("prompt", "expected_focus"),
    [
        ("/handoff --haiku", ""),
        ("/handoff --haiku continue with the parser", "continue with the parser"),
        ("/handoff continue --haiku with the parser", "continue with the parser"),
        ("/session-handoff:handoff continue with the parser --haiku", "continue with the parser"),
    ],
)
def test_haiku_flag_anywhere_forces_cold_and_leaves_the_focus(
    prompt: str, expected_focus: str
) -> None:
    assert parse_command(prompt) == HandoffCommand(force_haiku=True, focus=expected_focus)


def test_flag_lookalike_stays_in_the_focus() -> None:
    command = parse_command("/handoff --haikus now")

    assert command == HandoffCommand(force_haiku=False, focus="--haikus now")


@pytest.mark.parametrize(
    "prompt",
    ["/handoffx", "please /handoff", "", "hello", "/session-handoff:handoffs", "//handoff"],
)
def test_other_prompts_are_not_the_command(prompt: str) -> None:
    assert parse_command(prompt) is None


@pytest.mark.parametrize(
    "prompt", ["/list", "/session-handoff:list", "  /list", "\t/list\n", "/list  "]
)
def test_bare_list_command_has_no_selection(prompt: str) -> None:
    assert parse_list_command(prompt) == ListCommand(selection="")
    assert parse_command(prompt) is None
    assert not is_savings_command(prompt)


@pytest.mark.parametrize(
    ("prompt", "selection"),
    [("/list 3", "3"), ("/session-handoff:list  12 ", "12"), ("/list two words", "two words")],
)
def test_list_arguments_become_the_selection(prompt: str, selection: str) -> None:
    assert parse_list_command(prompt) == ListCommand(selection=selection)


@pytest.mark.parametrize(
    "prompt", ["/listx", "please /list", "", "/handoff", "/session-handoff:lists", "//list"]
)
def test_other_prompts_are_not_the_list_command(prompt: str) -> None:
    assert parse_list_command(prompt) is None


def test_a_secret_in_the_focus_is_redacted() -> None:
    command = parse_command("/handoff deploy with TOKEN=abc123secret")

    assert command is not None
    assert "abc123secret" not in command.focus
    assert command.focus.startswith("deploy with")
