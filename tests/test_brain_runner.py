import contextlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

import pytest

import filmkit.brain.runner as runner_module
from filmkit.brain import BrainError
from filmkit.brain.runner import BrainCall, ClaudeRunner, RunnerStats

SCHEMA = {
    "type": "object",
    "required": ["verdict"],
    "properties": {"verdict": {"type": "string"}},
}


def _success_payload(structured=None, *, duration_ms=1500, cost=0.01, num_turns=3,
                      input_tokens=100, cache_creation=5, cache_read=3, output_tokens=50):
    return {
        "is_error": False,
        "result": "ok",
        "duration_ms": duration_ms,
        "total_cost_usd": cost,
        "num_turns": num_turns,
        "usage": {
            "input_tokens": input_tokens,
            "cache_creation_input_tokens": cache_creation,
            "cache_read_input_tokens": cache_read,
            "output_tokens": output_tokens,
        },
        "structured_output": structured if structured is not None else {"verdict": "pass"},
    }


def _error_payload(result_text: str, returncode: int = 1):
    return {"payload": {"is_error": True, "result": result_text}, "returncode": returncode}


def _agent_success_payload(*, duration_ms=2000, cost=0.02, num_turns=4,
                            input_tokens=200, cache_creation=1, cache_read=2, output_tokens=80,
                            permission_denials=None, result="done"):
    """A top-level agent-mode reply: `ask_agent` returns this whole object, unlike `ask`
    which unwraps `structured_output`."""
    return {
        "is_error": False,
        "result": result,
        "duration_ms": duration_ms,
        "total_cost_usd": cost,
        "num_turns": num_turns,
        "usage": {
            "input_tokens": input_tokens,
            "cache_creation_input_tokens": cache_creation,
            "cache_read_input_tokens": cache_read,
            "output_tokens": output_tokens,
        },
        "permission_denials": permission_denials if permission_denials is not None else [],
    }


def write_stub(tmp_path: Path, name: str, responses: list[dict]) -> tuple[Path, Path]:
    """Write an executable python stub that records argv and replays `responses`
    in order (the last response repeats for any further invocation).

    Each response dict may have: stdout (str, default ""), returncode (int,
    default 0), sleep (float, seconds to sleep before exiting).

    Also records the process's cwd, one line per invocation, to a sibling
    `<name>.cwd.jsonl` file (see `_cwds`) — used to confirm which directory a
    call actually ran in.
    """
    calls_path = tmp_path / f"{name}.calls.jsonl"
    cwd_path = tmp_path / f"{name}.cwd.jsonl"
    responses_path = tmp_path / f"{name}.responses.json"
    responses_path.write_text(json.dumps(responses))
    script_path = tmp_path / name
    script_path.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, sys, time\n"
        f"calls_path = {str(calls_path)!r}\n"
        f"cwd_path = {str(cwd_path)!r}\n"
        f"responses_path = {str(responses_path)!r}\n"
        "with open(responses_path) as f:\n"
        "    responses = json.load(f)\n"
        "try:\n"
        "    with open(calls_path) as f:\n"
        "        index = sum(1 for _ in f)\n"
        "except FileNotFoundError:\n"
        "    index = 0\n"
        "with open(calls_path, 'a') as f:\n"
        "    f.write(json.dumps(sys.argv) + chr(10))\n"
        "with open(cwd_path, 'a') as f:\n"
        "    f.write(os.getcwd() + chr(10))\n"
        "resp = responses[min(index, len(responses) - 1)]\n"
        "if resp.get('sleep'):\n"
        "    time.sleep(resp['sleep'])\n"
        "sys.stdout.write(resp.get('stdout', ''))\n"
        "sys.stderr.write(resp.get('stderr', ''))\n"
        "sys.exit(resp.get('returncode', 0))\n"
    )
    script_path.chmod(0o755)
    return script_path, calls_path


def _calls(calls_path: Path) -> list[list[str]]:
    if not calls_path.exists():
        return []
    return [json.loads(line) for line in calls_path.read_text().splitlines() if line]


def _cwds(calls_path: Path) -> list[str]:
    """The cwd each invocation ran in, recorded by `write_stub` next to `calls_path`."""
    cwd_path = calls_path.parent / calls_path.name.replace(".calls.jsonl", ".cwd.jsonl")
    if not cwd_path.exists():
        return []
    return [line for line in cwd_path.read_text().splitlines() if line]


def _log_files(log_dir: Path) -> list[Path]:
    return sorted(log_dir.glob("*.json"))


@pytest.fixture
def add_dirs(tmp_path):
    d1 = tmp_path / "add1"
    d2 = tmp_path / "add2"
    d1.mkdir()
    d2.mkdir()
    return [d1, d2]


def make_runner(tmp_path, add_dirs, executable, timeout_s=5, model="claude-x", log_dir_name="logs",
                effort=None):
    return ClaudeRunner(
        model=model,
        timeout_s=timeout_s,
        log_dir=tmp_path / log_dir_name,
        add_dirs=add_dirs,
        executable=str(executable),
        effort=effort,
    )


# The flags that keep a review call lean: no user MCP servers, skills, slash commands,
# hooks or browser, and no interactive permission prompt to hang on.
LEAN_FLAGS = [
    "--safe-mode",
    "--strict-mcp-config",
    "--disable-slash-commands",
    "--no-chrome",
    "--permission-prompts", "none",
]


# --- success path: argv, structured_output, stats ---------------------------


def test_ask_success_builds_expected_argv_in_order(tmp_path, add_dirs):
    stub, calls_path = write_stub(tmp_path, "claude_stub", [{"stdout": json.dumps(_success_payload())}])
    runner = make_runner(tmp_path, add_dirs, stub)
    call = BrainCall(kind="review_keyframe", shot_id="s01_sh01", take_id="k001")

    result = runner.ask("Please review this frame", SCHEMA, "You are a careful reviewer", call)

    assert result == {"verdict": "pass"}
    argv = _calls(calls_path)
    assert len(argv) == 1
    expected = [
        str(stub), "-p",
        "--output-format", "json",
        "--json-schema", json.dumps(SCHEMA),
        "--model", "claude-x",
        "--system-prompt", "You are a careful reviewer",
        "--tools", "Read",
        "--allowedTools", "Read",
        "--no-session-persistence",
        *LEAN_FLAGS,
        "--add-dir", str(add_dirs[0]),
        "--add-dir", str(add_dirs[1]),
        "--", "Please review this frame",
    ]
    assert argv[0] == expected
    assert "--bare" not in argv[0]


def test_ask_prompt_starting_with_dash_is_never_read_as_an_option(tmp_path, add_dirs):
    stub, calls_path = write_stub(tmp_path, "claude_stub", [{"stdout": json.dumps(_success_payload())}])
    runner = make_runner(tmp_path, add_dirs, stub)
    call = BrainCall(kind="draft_voice", shot_id="s01_sh01", take_id="k001")
    prompt = '- appa "Appa": a warm, steady father in his fifties.'

    result = runner.ask(prompt, SCHEMA, "system", call)

    assert result == {"verdict": "pass"}
    argv = _calls(calls_path)[0]
    assert argv[-2:] == ["--", prompt]

    logs = _log_files(runner.log_dir)
    data = json.loads(logs[0].read_text())
    assert data["command"][-2:] == ["--", "<prompt>"]


def test_effort_is_passed_only_when_configured(tmp_path, add_dirs):
    stub, calls_path = write_stub(
        tmp_path, "claude_stub",
        [{"stdout": json.dumps(_success_payload())}, {"stdout": json.dumps(_success_payload())}],
    )
    call = BrainCall(kind="review_keyframe", shot_id="s01_sh01", take_id="k001")

    make_runner(tmp_path, add_dirs, stub).ask("p", SCHEMA, "s", call)
    make_runner(tmp_path, add_dirs, stub, effort="high").ask("p", SCHEMA, "s", call)

    without, with_effort = _calls(calls_path)
    assert "--effort" not in without
    assert with_effort[with_effort.index("--effort") + 1] == "high"
    assert with_effort[with_effort.index("--model") + 1] == "claude-x"


def test_ask_success_updates_stats_from_usage_and_duration(tmp_path, add_dirs):
    stub, _ = write_stub(tmp_path, "claude_stub", [{"stdout": json.dumps(_success_payload())}])
    runner = make_runner(tmp_path, add_dirs, stub)
    call = BrainCall(kind="review_keyframe", shot_id="s01_sh01", take_id="k001")

    runner.ask("prompt text", SCHEMA, "system text", call)

    assert runner.stats == RunnerStats(
        calls=1, turns=3, seconds=1.5, input_tokens=108, output_tokens=50, cost_usd=0.01,
        cache_creation_tokens=5, cache_read_tokens=3,
    )


def test_ask_stats_accumulate_across_separate_calls(tmp_path, add_dirs):
    stub, _ = write_stub(
        tmp_path, "claude_stub",
        [{"stdout": json.dumps(_success_payload())}, {"stdout": json.dumps(_success_payload())}],
    )
    runner = make_runner(tmp_path, add_dirs, stub)
    call = BrainCall(kind="review_keyframe", shot_id="s01_sh01", take_id="k001")

    runner.ask("first", SCHEMA, "system", call)
    runner.ask("second", SCHEMA, "system", call)

    assert runner.stats.calls == 2
    assert runner.stats.turns == 6
    assert runner.stats.seconds == pytest.approx(3.0)
    assert runner.stats.input_tokens == 216
    assert runner.stats.output_tokens == 100
    assert runner.stats.cache_creation_tokens == 10
    assert runner.stats.cache_read_tokens == 6
    assert runner.stats.cost_usd == pytest.approx(0.02)


# --- RunnerStats defaults -----------------------------------------------------


def test_runner_stats_defaults_are_zero():
    stats = RunnerStats()
    assert stats.calls == 0
    assert stats.turns == 0
    assert stats.seconds == 0
    assert stats.input_tokens == 0
    assert stats.output_tokens == 0
    assert stats.cache_creation_tokens == 0
    assert stats.cache_read_tokens == 0
    assert stats.cost_usd == 0


# --- not_installed ------------------------------------------------------------


def test_missing_executable_raises_not_installed(tmp_path, add_dirs):
    missing = tmp_path / "no-such-claude-binary"
    runner = make_runner(tmp_path, add_dirs, missing)
    call = BrainCall(kind="review_keyframe", shot_id="s01_sh01", take_id="k001")

    with pytest.raises(BrainError) as exc_info:
        runner.ask("prompt", SCHEMA, "system", call)

    assert exc_info.value.kind == "not_installed"
    assert "Claude Code CLI" in exc_info.value.message
    assert str(missing) in exc_info.value.message
    assert "not found on PATH" in exc_info.value.message
    assert runner.stats.calls == 0  # never actually invoked


# --- timeout: retries once, ~2s total ----------------------------------------


def test_timeout_retries_once_then_raises_timeout(tmp_path, add_dirs):
    stub, calls_path = write_stub(
        tmp_path, "claude_stub",
        [{"sleep": 2, "stdout": ""}, {"sleep": 2, "stdout": ""}],
    )
    runner = make_runner(tmp_path, add_dirs, stub, timeout_s=1)
    call = BrainCall(kind="review_keyframe", shot_id="s01_sh01", take_id="k001")

    with pytest.raises(BrainError) as exc_info:
        runner.ask("prompt", SCHEMA, "system", call)

    assert exc_info.value.kind == "timeout"
    assert len(_calls(calls_path)) == 2  # invoked exactly twice: original + one retry

    logs = _log_files(runner.log_dir)
    assert len(logs) == 2
    names = [p.name for p in logs]
    assert sum(name.endswith("-retry.json") for name in names) == 1
    for log in logs:
        data = json.loads(log.read_text())
        assert data["prompt"] == "prompt"
        assert data["error"]["kind"] == "timeout"


# --- invalid_reply: garbage stdout --------------------------------------------


def test_garbage_stdout_then_success_on_retry(tmp_path, add_dirs):
    stub, calls_path = write_stub(
        tmp_path, "claude_stub",
        [{"stdout": "not-json-at-all{{{"}, {"stdout": json.dumps(_success_payload())}],
    )
    runner = make_runner(tmp_path, add_dirs, stub)
    call = BrainCall(kind="review_keyframe", shot_id="s01_sh01", take_id="k001")

    result = runner.ask("prompt", SCHEMA, "system", call)

    assert result == {"verdict": "pass"}
    assert len(_calls(calls_path)) == 2

    logs = _log_files(runner.log_dir)
    assert len(logs) == 2
    names = [p.name for p in logs]
    assert sum(name.endswith("-retry.json") for name in names) == 1
    for log in logs:
        data = json.loads(log.read_text())
        assert data["prompt"] == "prompt"


def test_garbage_stdout_twice_raises_invalid_reply_after_two_invocations(tmp_path, add_dirs):
    stub, calls_path = write_stub(
        tmp_path, "claude_stub", [{"stdout": "not-json-at-all"}, {"stdout": "still garbage"}],
    )
    runner = make_runner(tmp_path, add_dirs, stub)
    call = BrainCall(kind="review_keyframe", shot_id="s01_sh01", take_id="k001")

    with pytest.raises(BrainError) as exc_info:
        runner.ask("prompt", SCHEMA, "system", call)

    assert exc_info.value.kind == "invalid_reply"
    assert len(_calls(calls_path)) == 2


def test_failed_call_with_non_json_stdout_is_classified_not_retried(tmp_path, add_dirs):
    """A crash before the CLI can emit JSON still says what went wrong in plain text —
    retrying a usage limit twice just wastes a minute and reports the wrong kind."""
    stub, calls_path = write_stub(
        tmp_path, "claude_stub",
        [{"stdout": "You've hit your usage limit for this plan.", "returncode": 1}],
    )
    runner = make_runner(tmp_path, add_dirs, stub)
    call = BrainCall(kind="review_keyframe", shot_id="s01_sh01", take_id="k001")

    with pytest.raises(BrainError) as exc_info:
        runner.ask("prompt", SCHEMA, "system", call)

    assert exc_info.value.kind == "usage_limit"
    assert len(_calls(calls_path)) == 1   # not retried


def test_failed_call_with_only_stderr_is_classified_from_stderr(tmp_path, add_dirs):
    stub, calls_path = write_stub(
        tmp_path, "claude_stub",
        [{"stdout": "", "stderr": "please run /login first", "returncode": 1}],
    )
    runner = make_runner(tmp_path, add_dirs, stub)
    call = BrainCall(kind="review_keyframe", shot_id="s01_sh01", take_id="k001")

    with pytest.raises(BrainError) as exc_info:
        runner.ask("prompt", SCHEMA, "system", call)

    assert exc_info.value.kind == "not_logged_in"
    assert len(_calls(calls_path)) == 1


def test_garbage_stdout_on_a_successful_exit_is_still_invalid_reply(tmp_path, add_dirs):
    stub, calls_path = write_stub(
        tmp_path, "claude_stub", [{"stdout": "not-json", "returncode": 0}] * 2,
    )
    runner = make_runner(tmp_path, add_dirs, stub)
    call = BrainCall(kind="review_keyframe", shot_id="s01_sh01", take_id="k001")

    with pytest.raises(BrainError) as exc_info:
        runner.ask("prompt", SCHEMA, "system", call)

    assert exc_info.value.kind == "invalid_reply"
    assert len(_calls(calls_path)) == 2   # a garbled reply is worth one retry


def test_structured_output_missing_required_key_is_invalid_reply(tmp_path, add_dirs):
    bad_payload = json.dumps(_success_payload(structured={"unrelated": True}))
    stub, calls_path = write_stub(
        tmp_path, "claude_stub", [{"stdout": bad_payload}, {"stdout": bad_payload}],
    )
    runner = make_runner(tmp_path, add_dirs, stub)
    call = BrainCall(kind="review_keyframe", shot_id="s01_sh01", take_id="k001")

    with pytest.raises(BrainError) as exc_info:
        runner.ask("prompt", SCHEMA, "system", call)

    assert exc_info.value.kind == "invalid_reply"
    assert "verdict" in exc_info.value.message
    assert len(_calls(calls_path)) == 2


# --- is_error / non-zero exit mapping -----------------------------------------


def test_usage_limit_error_raises_immediately_without_retry(tmp_path, add_dirs):
    payload = _error_payload("You've hit your usage limit for this plan.")
    stub, calls_path = write_stub(
        tmp_path, "claude_stub",
        [{"stdout": json.dumps(payload["payload"]), "returncode": payload["returncode"]}],
    )
    runner = make_runner(tmp_path, add_dirs, stub)
    call = BrainCall(kind="review_keyframe", shot_id="s01_sh01", take_id="k001")

    with pytest.raises(BrainError) as exc_info:
        runner.ask("prompt", SCHEMA, "system", call)

    assert exc_info.value.kind == "usage_limit"
    assert len(_calls(calls_path)) == 1  # not retried


def test_not_logged_in_error(tmp_path, add_dirs):
    payload = _error_payload("Please run /login to continue.")
    stub, calls_path = write_stub(
        tmp_path, "claude_stub",
        [{"stdout": json.dumps(payload["payload"]), "returncode": payload["returncode"]}],
    )
    runner = make_runner(tmp_path, add_dirs, stub)
    call = BrainCall(kind="review_keyframe", shot_id="s01_sh01", take_id="k001")

    with pytest.raises(BrainError) as exc_info:
        runner.ask("prompt", SCHEMA, "system", call)

    assert exc_info.value.kind == "not_logged_in"
    assert len(_calls(calls_path)) == 1


def test_generic_failure_maps_to_failed_with_truncated_message(tmp_path, add_dirs):
    message = "Internal server hiccup, please try again later." * 10  # long enough to exercise truncation
    payload = _error_payload(message)
    stub, calls_path = write_stub(
        tmp_path, "claude_stub",
        [{"stdout": json.dumps(payload["payload"]), "returncode": payload["returncode"]}],
    )
    runner = make_runner(tmp_path, add_dirs, stub)
    call = BrainCall(kind="review_keyframe", shot_id="s01_sh01", take_id="k001")

    with pytest.raises(BrainError) as exc_info:
        runner.ask("prompt", SCHEMA, "system", call)

    assert exc_info.value.kind == "failed"
    assert len(exc_info.value.message) <= 300
    assert len(_calls(calls_path)) == 1


# --- logging -------------------------------------------------------------------


def test_log_file_contains_prompt_and_placeholder_command(tmp_path, add_dirs):
    stub, _ = write_stub(tmp_path, "claude_stub", [{"stdout": json.dumps(_success_payload())}])
    runner = make_runner(tmp_path, add_dirs, stub)
    call = BrainCall(kind="review_keyframe", shot_id="s01_sh01", take_id="k001")

    runner.ask("a very specific prompt", SCHEMA, "a system prompt", call)

    logs = _log_files(runner.log_dir)
    assert len(logs) == 1
    data = json.loads(logs[0].read_text())
    assert data["prompt"] == "a very specific prompt"
    assert data["system"] == "a system prompt"
    assert data["schema"] == SCHEMA
    assert "a very specific prompt" not in data["command"]
    assert "<prompt>" in data["command"]
    assert data["returncode"] == 0
    assert data["seconds"] == pytest.approx(1.5)
    assert "error" not in data
    assert re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2}-review_keyframe-s01_sh01-k001\.json$", logs[0].name)


def test_log_dir_is_created_on_first_write(tmp_path, add_dirs):
    stub, _ = write_stub(tmp_path, "claude_stub", [{"stdout": json.dumps(_success_payload())}])
    runner = make_runner(tmp_path, add_dirs, stub, log_dir_name="nested/logs")
    assert not runner.log_dir.exists()
    call = BrainCall(kind="review_keyframe", shot_id="s01_sh01", take_id="k001")

    runner.ask("prompt", SCHEMA, "system", call)

    assert runner.log_dir.is_dir()
    assert len(_log_files(runner.log_dir)) == 1


def test_two_logs_in_same_second_get_unique_suffix(tmp_path, add_dirs, monkeypatch):
    frozen = datetime(2026, 1, 1, 12, 0, 0)

    class _FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return frozen.replace(tzinfo=tz) if tz else frozen

    monkeypatch.setattr(runner_module, "datetime", _FrozenDatetime)

    stub, _ = write_stub(
        tmp_path, "claude_stub",
        [{"stdout": json.dumps(_success_payload())}, {"stdout": json.dumps(_success_payload())}],
    )
    runner = make_runner(tmp_path, add_dirs, stub)
    call = BrainCall(kind="review_keyframe", shot_id="s01_sh01", take_id="k001")

    runner.ask("first", SCHEMA, "system", call)
    runner.ask("second", SCHEMA, "system", call)

    logs = _log_files(runner.log_dir)
    assert len(logs) == 2
    names = {p.name for p in logs}
    assert names == {
        "2026-01-01T12-00-00-review_keyframe-s01_sh01-k001.json",
        "2026-01-01T12-00-00-review_keyframe-s01_sh01-k001-2.json",
    }
    prompts = {json.loads(p.read_text())["prompt"] for p in logs}
    assert prompts == {"first", "second"}


# --- stdin is always closed, never waited on ----------------------------------


def _write_stdin_probe_stub(tmp_path: Path, name: str, record_name: str, stdout_payload: str) -> Path:
    """A minimal stub (not the calls/responses one above) that records what it read
    from stdin before replying, so a test can assert the read was immediate and empty."""
    record_path = tmp_path / record_name
    script_path = tmp_path / name
    script_path.write_text(
        "#!/usr/bin/env python3\n"
        "import sys\n"
        f"record_path = {str(record_path)!r}\n"
        "data = sys.stdin.read()\n"
        "with open(record_path, 'w') as f:\n"
        "    f.write(repr(data))\n"
        f"sys.stdout.write({stdout_payload!r})\n"
        "sys.exit(0)\n"
    )
    script_path.chmod(0o755)
    return record_path


@contextlib.contextmanager
def _stdin_would_block():
    """Temporarily replace the test process's real stdin (fd 0) with the read end of
    a pipe whose write end stays open — reading it blocks forever, since no data or
    EOF ever arrives. A test process's fd 0 is often already closed/devnull under a
    test runner, which would let a runner that forgets `stdin=subprocess.DEVNULL`
    pass anyway (the child inherits a harmless fd by accident). Forcing a
    fd 0 that would truly hang if inherited makes the test discriminate for real:
    it only passes when the code under test gives its subprocess its own stdin
    rather than letting it inherit the parent's."""
    read_fd, write_fd = os.pipe()
    saved_fd = os.dup(0)
    try:
        os.dup2(read_fd, 0)
        os.close(read_fd)
        yield
    finally:
        os.dup2(saved_fd, 0)
        os.close(saved_fd)
        os.close(write_fd)


def test_ask_never_waits_on_stdin(tmp_path, add_dirs):
    record_path = _write_stdin_probe_stub(
        tmp_path, "stdin_probe_ask", "stdin_ask.txt", json.dumps(_success_payload())
    )
    runner = make_runner(tmp_path, add_dirs, tmp_path / "stdin_probe_ask")
    call = BrainCall(kind="review_keyframe", shot_id="s01_sh01", take_id="k001")

    with _stdin_would_block():
        result = runner.ask("prompt", SCHEMA, "system", call)

    assert result == {"verdict": "pass"}
    assert record_path.read_text() == repr("")  # closed stdin reads EOF immediately


def test_ask_agent_never_waits_on_stdin(tmp_path, add_dirs):
    record_path = _write_stdin_probe_stub(
        tmp_path, "stdin_probe_agent", "stdin_agent.txt", json.dumps(_agent_success_payload())
    )
    runner = make_runner(tmp_path, add_dirs, tmp_path / "stdin_probe_agent", timeout_s=1)
    call = BrainCall(kind="draft_agent", shot_id="s01", take_id="draft")
    workdir = tmp_path / "staging"
    workdir.mkdir()

    with _stdin_would_block():
        result = runner.ask_agent("prompt", "system", workdir, call, max_turns=10, budget_usd=1.0)

    assert result["result"] == "done"
    assert record_path.read_text() == repr("")  # closed stdin reads EOF immediately


# --- ask_agent: confined agent call --------------------------------------------


def test_ask_agent_builds_expected_argv_and_runs_in_workdir(tmp_path, add_dirs):
    stub, calls_path = write_stub(
        tmp_path, "claude_agent_stub", [{"stdout": json.dumps(_agent_success_payload())}],
    )
    runner = make_runner(tmp_path, add_dirs, stub)
    call = BrainCall(kind="draft_agent", shot_id="s01", take_id="draft")
    workdir = tmp_path / "staging"
    workdir.mkdir()

    runner.ask_agent(
        "Draft the breakdown", "You are a careful drafter", workdir, call,
        max_turns=12, budget_usd=2.5,
    )

    argv = _calls(calls_path)
    assert len(argv) == 1
    expected = [
        str(stub), "-p",
        "--output-format", "json",
        "--model", "claude-x",
        "--system-prompt", "You are a careful drafter",
        "--tools", "Read,Write,Edit,Glob,Grep",
        "--permission-mode", "acceptEdits",
        "--restricted",
        "--no-session-persistence",
        *LEAN_FLAGS,
        "--max-turns", "12",
        "--max-budget-usd", "2.5",
        "--", "Draft the breakdown",
    ]
    assert argv[0] == expected
    for banned in ("--allowedTools", "--add-dir", "--json-schema"):
        assert banned not in argv[0]

    assert _cwds(calls_path) == [str(workdir)]


def test_ask_agent_prompt_starting_with_dash_is_never_read_as_an_option(tmp_path, add_dirs):
    stub, calls_path = write_stub(
        tmp_path, "claude_agent_stub", [{"stdout": json.dumps(_agent_success_payload())}],
    )
    runner = make_runner(tmp_path, add_dirs, stub)
    call = BrainCall(kind="draft_agent", shot_id="s01", take_id="draft")
    workdir = tmp_path / "staging"
    workdir.mkdir()
    prompt = '- appa "Appa": a warm, steady father in his fifties.'

    runner.ask_agent(prompt, "system", workdir, call, max_turns=10, budget_usd=1.0)

    argv = _calls(calls_path)[0]
    assert argv[-2:] == ["--", prompt]

    logs = _log_files(runner.log_dir)
    data = json.loads(logs[0].read_text())
    assert data["command"][-2:] == ["--", "<prompt>"]


def test_ask_agent_effort_is_passed_between_model_and_system_prompt(tmp_path, add_dirs):
    stub, calls_path = write_stub(
        tmp_path, "claude_agent_stub", [{"stdout": json.dumps(_agent_success_payload())}],
    )
    runner = make_runner(tmp_path, add_dirs, stub, effort="high")
    call = BrainCall(kind="draft_agent", shot_id="s01", take_id="draft")
    workdir = tmp_path / "staging"
    workdir.mkdir()

    runner.ask_agent("prompt", "system", workdir, call, max_turns=10, budget_usd=1.0)

    argv = _calls(calls_path)[0]
    assert argv[argv.index("--model") + 1 : argv.index("--model") + 4] == [
        "claude-x", "--effort", "high",
    ]
    assert argv[argv.index("--effort") + 2] == "--system-prompt"


def test_ask_agent_returns_full_reply_including_permission_denials(tmp_path, add_dirs):
    denials = [{"tool": "Write", "path": "/etc/passwd"}]
    payload = _agent_success_payload(permission_denials=denials)
    stub, _ = write_stub(tmp_path, "claude_agent_stub", [{"stdout": json.dumps(payload)}])
    runner = make_runner(tmp_path, add_dirs, stub)
    call = BrainCall(kind="draft_agent", shot_id="s01", take_id="draft")
    workdir = tmp_path / "staging"
    workdir.mkdir()

    result = runner.ask_agent("prompt", "system", workdir, call, max_turns=10, budget_usd=1.0)

    assert result == payload
    assert result["permission_denials"] == denials


def test_ask_agent_updates_stats(tmp_path, add_dirs):
    payload = _agent_success_payload()
    stub, _ = write_stub(tmp_path, "claude_agent_stub", [{"stdout": json.dumps(payload)}])
    runner = make_runner(tmp_path, add_dirs, stub)
    call = BrainCall(kind="draft_agent", shot_id="s01", take_id="draft")
    workdir = tmp_path / "staging"
    workdir.mkdir()

    runner.ask_agent("prompt", "system", workdir, call, max_turns=10, budget_usd=1.0)

    assert runner.stats == RunnerStats(
        calls=1, turns=4, seconds=2.0, input_tokens=203, output_tokens=80, cost_usd=0.02,
        cache_creation_tokens=1, cache_read_tokens=2,
    )


def test_ask_agent_writes_one_log_entry_with_placeholder_command(tmp_path, add_dirs):
    payload = _agent_success_payload()
    stub, _ = write_stub(tmp_path, "claude_agent_stub", [{"stdout": json.dumps(payload)}])
    runner = make_runner(tmp_path, add_dirs, stub)
    call = BrainCall(kind="draft_agent", shot_id="s01", take_id="draft")
    workdir = tmp_path / "staging"
    workdir.mkdir()

    runner.ask_agent("a very specific agent prompt", "system prompt", workdir, call, max_turns=10, budget_usd=1.0)

    logs = _log_files(runner.log_dir)
    assert len(logs) == 1
    data = json.loads(logs[0].read_text())
    assert data["prompt"] == "a very specific agent prompt"
    assert data["system"] == "system prompt"
    assert "a very specific agent prompt" not in data["command"]
    assert "<prompt>" in data["command"]
    assert data["returncode"] == 0
    assert "error" not in data


def test_ask_agent_missing_executable_raises_not_installed(tmp_path, add_dirs):
    missing = tmp_path / "no-such-claude-binary"
    runner = make_runner(tmp_path, add_dirs, missing)
    call = BrainCall(kind="draft_agent", shot_id="s01", take_id="draft")
    workdir = tmp_path / "staging"
    workdir.mkdir()

    with pytest.raises(BrainError) as exc_info:
        runner.ask_agent("prompt", "system", workdir, call, max_turns=10, budget_usd=1.0)

    assert exc_info.value.kind == "not_installed"
    assert runner.stats.calls == 0


def test_ask_agent_survives_a_run_longer_than_the_base_timeout(tmp_path, add_dirs):
    """The agent timeout is 4x timeout_s, not timeout_s — a run that would time out
    under `ask`'s budget must still succeed here."""
    stub, calls_path = write_stub(
        tmp_path, "claude_agent_stub", [{"sleep": 1, "stdout": json.dumps(_agent_success_payload())}],
    )
    runner = make_runner(tmp_path, add_dirs, stub, timeout_s=0.5)
    call = BrainCall(kind="draft_agent", shot_id="s01", take_id="draft")
    workdir = tmp_path / "staging"
    workdir.mkdir()

    result = runner.ask_agent("prompt", "system", workdir, call, max_turns=10, budget_usd=1.0)

    assert result["result"] == "done"
    assert len(_calls(calls_path)) == 1


def test_ask_agent_timeout_raises_without_retry(tmp_path, add_dirs):
    stub, calls_path = write_stub(tmp_path, "claude_agent_stub", [{"sleep": 4, "stdout": ""}])
    runner = make_runner(tmp_path, add_dirs, stub, timeout_s=0.5)  # agent timeout = 2s
    call = BrainCall(kind="draft_agent", shot_id="s01", take_id="draft")
    workdir = tmp_path / "staging"
    workdir.mkdir()

    with pytest.raises(BrainError) as exc_info:
        runner.ask_agent("prompt", "system", workdir, call, max_turns=10, budget_usd=1.0)

    assert exc_info.value.kind == "timeout"
    assert len(_calls(calls_path)) == 1  # never retried, unlike ask

    logs = _log_files(runner.log_dir)
    assert len(logs) == 1


def test_ask_agent_invalid_reply_does_not_retry(tmp_path, add_dirs):
    stub, calls_path = write_stub(tmp_path, "claude_agent_stub", [{"stdout": "not-json-at-all"}])
    runner = make_runner(tmp_path, add_dirs, stub)
    call = BrainCall(kind="draft_agent", shot_id="s01", take_id="draft")
    workdir = tmp_path / "staging"
    workdir.mkdir()

    with pytest.raises(BrainError) as exc_info:
        runner.ask_agent("prompt", "system", workdir, call, max_turns=10, budget_usd=1.0)

    assert exc_info.value.kind == "invalid_reply"
    assert len(_calls(calls_path)) == 1


def test_ask_agent_usage_limit_text_is_classified(tmp_path, add_dirs):
    payload = {**_agent_success_payload(), "is_error": True,
               "result": "You've hit your usage limit for this plan."}
    stub, calls_path = write_stub(tmp_path, "claude_agent_stub", [{"stdout": json.dumps(payload)}])
    runner = make_runner(tmp_path, add_dirs, stub)
    call = BrainCall(kind="draft_agent", shot_id="s01", take_id="draft")
    workdir = tmp_path / "staging"
    workdir.mkdir()

    with pytest.raises(BrainError) as exc_info:
        runner.ask_agent("prompt", "system", workdir, call, max_turns=10, budget_usd=1.0)

    assert exc_info.value.kind == "usage_limit"
    assert len(_calls(calls_path)) == 1


@pytest.mark.parametrize("subtype, cap_flag", [
    ("error_max_turns", "--max-turns"),
    ("error_max_budget_usd", "--max-budget-usd"),
])
def test_ask_agent_cap_subtype_raises_failed_naming_the_cap_without_retry(
    tmp_path, add_dirs, subtype, cap_flag,
):
    payload = {**_agent_success_payload(), "is_error": True, "subtype": subtype, "result": ""}
    stub, calls_path = write_stub(tmp_path, "claude_agent_stub", [{"stdout": json.dumps(payload)}])
    runner = make_runner(tmp_path, add_dirs, stub)
    call = BrainCall(kind="draft_agent", shot_id="s01", take_id="draft")
    workdir = tmp_path / "staging"
    workdir.mkdir()

    with pytest.raises(BrainError) as exc_info:
        runner.ask_agent("prompt", "system", workdir, call, max_turns=3, budget_usd=0.5)

    assert exc_info.value.kind == "failed"
    assert cap_flag in exc_info.value.message
    assert len(_calls(calls_path)) == 1  # never retried

    logs = _log_files(runner.log_dir)
    assert len(logs) == 1
    data = json.loads(logs[0].read_text())
    assert data["error"]["kind"] == "failed"


def test_ask_with_web_tools_joins_them_after_both_flags(tmp_path, add_dirs):
    stub, calls_path = write_stub(tmp_path, "claude_stub", [{"stdout": json.dumps(_success_payload())}])
    runner = make_runner(tmp_path, add_dirs, stub)
    call = BrainCall(kind="review_keyframe", shot_id="s01_sh01", take_id="k001")

    runner.ask("p", SCHEMA, "s", call, tools=("Read", "WebSearch", "WebFetch"))

    argv = _calls(calls_path)[0]
    assert argv[argv.index("--tools") + 1] == "Read,WebSearch,WebFetch"
    assert argv[argv.index("--allowedTools") + 1] == "Read,WebSearch,WebFetch"


def test_ask_retry_keeps_the_same_tools(tmp_path, add_dirs):
    stub, calls_path = write_stub(tmp_path, "claude_stub", [
        {"stdout": "not json"}, {"stdout": json.dumps(_success_payload())}])
    runner = make_runner(tmp_path, add_dirs, stub)
    call = BrainCall(kind="review_keyframe", shot_id="s01_sh01", take_id="k001")

    runner.ask("p", SCHEMA, "s", call, tools=("Read", "WebSearch"))

    argvs = _calls(calls_path)
    assert len(argvs) == 2
    for argv in argvs:
        assert argv[argv.index("--tools") + 1] == "Read,WebSearch"


def _stream(result_payload, tool_names):
    """What `claude -p --output-format stream-json --verbose` prints: one JSON event per line, tool calls in
    assistant messages, the final `result` event last (verified live 2026-09-30)."""
    events = [{"type": "system", "subtype": "init"}]
    for name in tool_names:
        events.append({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": name, "input": {}}]}})
    events.append({"type": "result", **result_payload})
    return "\n".join(json.dumps(e) for e in events) + "\n"


def test_ask_with_web_tools_streams_and_counts_tool_calls(tmp_path, add_dirs):
    stub, calls_path = write_stub(tmp_path, "claude_stub", [
        {"stdout": _stream(_success_payload({"verdict": "pass"}),
                           ["WebSearch", "WebSearch", "WebFetch", "StructuredOutput"])}])
    runner = make_runner(tmp_path, add_dirs, stub)
    call = BrainCall(kind="write", shot_id="-", take_id="-")
    out = runner.ask("p", SCHEMA, "s", call, tools=("Read", "WebSearch", "WebFetch"))
    assert out == {"verdict": "pass"}
    assert (runner.stats.web_searches, runner.stats.web_fetches) == (2, 1)
    assert runner.stats.calls == 1 and runner.stats.cost_usd == pytest.approx(0.01)
    argv = _calls(calls_path)[0]
    assert argv[argv.index("--output-format") + 1] == "stream-json" and "--verbose" in argv


def test_ask_without_web_tools_keeps_plain_json_output(tmp_path, add_dirs):
    stub, calls_path = write_stub(tmp_path, "claude_stub", [{"stdout": json.dumps(_success_payload())}])
    runner = make_runner(tmp_path, add_dirs, stub)
    runner.ask("p", SCHEMA, "s", BrainCall(kind="review", shot_id="x", take_id="k001"))
    argv = _calls(calls_path)[0]
    assert argv[argv.index("--output-format") + 1] == "json" and "--verbose" not in argv
    assert (runner.stats.web_searches, runner.stats.web_fetches) == (0, 0)


def test_ask_stream_without_a_result_event_is_an_invalid_reply(tmp_path, add_dirs):
    lines = json.dumps({"type": "system", "subtype": "init"}) + "\n"
    stub, _ = write_stub(tmp_path, "claude_stub", [{"stdout": lines}])
    runner = make_runner(tmp_path, add_dirs, stub)
    with pytest.raises(BrainError) as e:
        runner.ask("p", SCHEMA, "s", BrainCall(kind="write", shot_id="-", take_id="-"), tools=("WebSearch",))
    assert e.value.kind == "invalid_reply"
