"""ClaudeRunner: the only place that shells out to the headless `claude` CLI.

`ask` turns a (prompt, schema, system) request into a schema-validated JSON
reply. `ask_agent` runs the same CLI as a confined coding agent (file tools,
`cwd` pinned to a staging folder, no schema) and returns its raw top-level
reply. Both build the argv for a single `claude -p ... --output-format json
...` invocation — deliberately lean, so none of the user's own MCP servers,
skills, slash commands or hooks are loaded into a call — run it as a
subprocess (no shell, stdin always closed so the CLI never waits on piped
input), map every failure mode to a `BrainError` kind, log every attempt to
disk, and keep a running total of calls/turns/seconds/tokens/cost on `stats`.
`ask` retries once on the two transient kinds (`invalid_reply`, `timeout`);
`ask_agent` never retries.
"""

from __future__ import annotations

import json
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import NoReturn

from ..project import atomic_write_text
from . import BrainError

_RETRYABLE_KINDS = ("invalid_reply", "timeout")
_WEB_TOOLS = ("WebSearch", "WebFetch")

_USAGE_LIMIT_MARKERS = ("usage limit", "rate limit", "quota", "limit reached")
_NOT_LOGGED_IN_MARKERS = ("login", "logged in", "authenticate", "api key", "unauthorized")


@dataclass
class BrainCall:
    kind: str
    shot_id: str
    take_id: str


# Flags that keep every headless call lean: neither a one-shot JSON judge nor a
# confined coding agent has any use for the user's MCP servers, skills, slash
# commands, hooks or browser — and loading them costs input tokens on every call.
# `--permission-prompts none` keeps a headless call from blocking on a prompt
# nobody is there to answer.
_LEAN_FLAGS = (
    "--safe-mode",
    "--strict-mcp-config",
    "--disable-slash-commands",
    "--no-chrome",
    "--permission-prompts",
    "none",
)

# subtype values the CLI uses when an agent-mode run is cut off by one of its own
# caps rather than failing on its own terms; `ask_agent` maps either straight to a
# "failed" BrainError that names the cap, regardless of what `result` says.
_CAP_SUBTYPE_FLAGS = {
    "error_max_turns": "--max-turns",
    "error_max_budget_usd": "--max-budget-usd",
}


@dataclass
class RunnerStats:
    calls: int = 0
    turns: int = 0
    seconds: float = 0.0
    input_tokens: int = 0          # includes the cache figures below
    output_tokens: int = 0
    cache_creation_tokens: int = 0
    cache_read_tokens: int = 0
    cost_usd: float = 0.0
    web_searches: int = 0            # WebSearch / WebFetch tool calls (streamed web-tool calls only)
    web_fetches: int = 0


class ClaudeRunner:
    def __init__(
        self,
        model: str,
        timeout_s: int,
        log_dir: Path,
        add_dirs: list[Path],
        executable: str = "claude",
        effort: str | None = None,
    ) -> None:
        self.model = model
        self.timeout_s = timeout_s
        self.log_dir = Path(log_dir)
        self.add_dirs = [Path(d) for d in add_dirs]
        self.executable = executable
        self.effort = effort
        self.stats = RunnerStats()

    def ask(self, prompt: str, schema: dict, system: str, call: BrainCall,
            tools: tuple[str, ...] = ("Read",)) -> dict:
        """Run one headless claude call and return its structured_output.

        Retries once, with a fresh log entry, when the first attempt fails
        with an `invalid_reply` or `timeout` BrainError. Any other kind (or
        a failure on the retry itself) is raised immediately.
        """
        try:
            return self._attempt(prompt, schema, system, call, retry=False, tools=tools)
        except BrainError as err:
            if err.kind not in _RETRYABLE_KINDS:
                raise
            return self._attempt(prompt, schema, system, call, retry=True, tools=tools)

    def ask_agent(
        self,
        prompt: str,
        system: str,
        workdir: Path,
        call: BrainCall,
        max_turns: int,
        budget_usd: float,
        tools: tuple[str, ...] = ("Read", "Write", "Edit", "Glob", "Grep"),
    ) -> dict:
        """Run one headless claude call in agent mode, confined to `workdir`.

        `cwd` is `workdir` (not `add_dirs[0]`); the command carries no
        `--allowedTools`, `--add-dir` or `--json-schema` — confinement comes
        entirely from `--restricted` plus `cwd`, per the design's verified
        flag combination. Returns the parsed top-level reply object, not a
        `structured_output` (there is no schema), so the caller can read
        fields such as `permission_denials`. Never retried, and capped at
        `4 * timeout_s` wall time rather than `timeout_s`, since an agent run
        can take several turns.
        """
        workdir = Path(workdir)
        command = self._command_agent(prompt, system, tools, max_turns, budget_usd)
        loggable_command = list(command)
        loggable_command[-1] = "<prompt>"  # never persist the prompt text inside "command"
        log: dict = {
            "prompt": prompt,
            "system": system,
            "command": loggable_command,
        }

        parsed, result = self._run_and_parse(command, workdir, self.timeout_s * 4, log, call, retry=False)

        subtype = parsed.get("subtype")
        cap_flag = _CAP_SUBTYPE_FLAGS.get(subtype)
        if cap_flag is not None:
            err = BrainError("failed", f"claude agent call hit its {cap_flag} cap (subtype={subtype})")
            self._raise(log, call, False, err)

        if parsed.get("is_error") or result.returncode != 0:
            self._raise(log, call, False,
                        self._failure_from(f"{parsed.get('result', '')}\n{result.stderr}"))

        self._write_log(call, False, log)
        return parsed

    def _command(self, prompt: str, schema: dict, system: str,
                 tools: tuple[str, ...] = ("Read",)) -> list[str]:
        # `-p` is a boolean flag in the headless CLI, not an option that takes a value —
        # the prompt is a positional argument. It goes last, after a `--` separator, so
        # a prompt that itself starts with "-" is never mistaken for an unknown option.
        # A call allowed to use the web streams its transcript, so the WebSearch / WebFetch tool calls can be
        # counted; they are client-side tools and never show up in the result's usage figures.
        stream = any(t in _WEB_TOOLS for t in tools)
        return [
            self.executable,
            "-p",
            "--output-format",
            "stream-json" if stream else "json",
        ] + (["--verbose"] if stream else []) + [
            "--json-schema",
            json.dumps(schema),
            "--model",
            self.model,
        ] + (["--effort", self.effort] if self.effort else []) + [
            "--system-prompt",
            system,
            "--tools",
            ",".join(tools),
            "--allowedTools",
            ",".join(tools),
            "--no-session-persistence",
            *_LEAN_FLAGS,
        ] + [x for d in self.add_dirs for x in ("--add-dir", str(d))] + [
            "--",
            prompt,
        ]

    def _command_agent(
        self, prompt: str, system: str, tools: tuple[str, ...], max_turns: int, budget_usd: float
    ) -> list[str]:
        # See `_command`: the prompt is a positional argument and goes last, after `--`.
        return [
            self.executable,
            "-p",
            "--output-format",
            "json",
            "--model",
            self.model,
        ] + (["--effort", self.effort] if self.effort else []) + [
            "--system-prompt",
            system,
            "--tools",
            ",".join(tools),
            "--permission-mode",
            "acceptEdits",
            "--restricted",
            "--no-session-persistence",
            *_LEAN_FLAGS,
            "--max-turns",
            str(max_turns),
            "--max-budget-usd",
            str(budget_usd),
            "--",
            prompt,
        ]

    def _attempt(self, prompt: str, schema: dict, system: str, call: BrainCall, retry: bool,
                 tools: tuple[str, ...] = ("Read",)) -> dict:
        command = self._command(prompt, schema, system, tools)
        loggable_command = list(command)
        loggable_command[-1] = "<prompt>"  # never persist the prompt text inside "command"
        log: dict = {
            "prompt": prompt,
            "system": system,
            "schema": schema,
            "command": loggable_command,
        }

        parsed, result = self._run_and_parse(command, self.add_dirs[0], self.timeout_s, log, call, retry)

        if parsed.get("is_error") or result.returncode != 0:
            self._raise(log, call, retry,
                        self._failure_from(f"{parsed.get('result', '')}\n{result.stderr}"))

        structured = parsed.get("structured_output")
        if not isinstance(structured, dict):
            err = BrainError("invalid_reply", "claude reply had no structured_output object")
            self._raise(log, call, retry, err)

        missing = [key for key in (schema.get("required") or []) if key not in structured]
        if missing:
            err = BrainError(
                "invalid_reply", f"structured_output missing required key(s): {', '.join(missing)}"
            )
            self._raise(log, call, retry, err)

        self._write_log(call, retry, log)
        return structured

    def _run_and_parse(
        self, command: list[str], cwd: Path, timeout: float, log: dict, call: BrainCall, retry: bool
    ) -> tuple[dict, subprocess.CompletedProcess[str]]:
        """Run `command` with stdin closed and return its parsed JSON stdout alongside
        the completed process. Shared by `ask` and `ask_agent`: raises (having
        already logged) for every failure mode common to both — missing executable,
        timeout, and stdout that isn't a JSON object (classified from plain text
        when the exit was non-zero, else `invalid_reply`). The caller still checks
        `is_error`/non-zero itself, since what counts as a further failure (and how
        to report it) differs between a schema call and an agent call.
        """
        started = time.monotonic()
        try:
            result = subprocess.run(
                command, capture_output=True, text=True, timeout=timeout, cwd=cwd,
                stdin=subprocess.DEVNULL,
            )
        except FileNotFoundError:
            err = BrainError("not_installed", f"Claude Code CLI '{self.executable}' was not found on PATH")
            self._raise(log, call, retry, err)
        except subprocess.TimeoutExpired:
            elapsed = time.monotonic() - started
            log["seconds"] = self._record_stats(None, elapsed)
            err = BrainError("timeout", f"claude call timed out after {timeout}s")
            self._raise(log, call, retry, err)

        elapsed = time.monotonic() - started
        log["returncode"] = result.returncode
        log["stderr"] = result.stderr

        parsed = self._parse_json(result.stdout)
        if parsed is None:
            parsed, searches, fetches = self._parse_stream(result.stdout)
            self.stats.web_searches += searches
            self.stats.web_fetches += fetches
            log["web_tool_calls"] = {"WebSearch": searches, "WebFetch": fetches}
        log["stdout"] = parsed if parsed is not None else result.stdout

        if not isinstance(parsed, dict):
            log["seconds"] = self._record_stats(None, elapsed)
            if result.returncode != 0:
                # A call that died before it could emit JSON still says why in plain
                # text; reading it beats reporting (and retrying) "invalid_reply".
                self._raise(log, call, retry, self._failure_from(f"{result.stdout}\n{result.stderr}"))
            err = BrainError("invalid_reply", "claude did not return a JSON object on stdout")
            self._raise(log, call, retry, err)

        log["seconds"] = self._record_stats(parsed, elapsed)
        return parsed, result

    @staticmethod
    def _parse_stream(text: str) -> tuple[dict | None, int, int]:
        """Read `--output-format stream-json` output: the last `result` event is the reply; count the
        WebSearch / WebFetch tool calls in the assistant messages. (None, …) when there is no result event."""
        result: dict | None = None
        searches = fetches = 0
        for line in (text or "").splitlines():
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(event, dict):
                continue
            if event.get("type") == "result":
                result = event
            elif event.get("type") == "assistant":
                for block in (event.get("message") or {}).get("content") or []:
                    if isinstance(block, dict) and block.get("type") == "tool_use":
                        searches += block.get("name") == "WebSearch"
                        fetches += block.get("name") == "WebFetch"
        return result, searches, fetches

    @staticmethod
    def _parse_json(text: str) -> object | None:
        try:
            return json.loads(text)
        except (json.JSONDecodeError, TypeError):
            return None

    @staticmethod
    def _failure_from(combined: str) -> BrainError:
        lowered = combined.lower()
        if any(marker in lowered for marker in _USAGE_LIMIT_MARKERS):
            kind = "usage_limit"
        elif any(marker in lowered for marker in _NOT_LOGGED_IN_MARKERS):
            kind = "not_logged_in"
        else:
            kind = "failed"
        return BrainError(kind, combined.strip()[:300])

    def _raise(self, log: dict, call: BrainCall, retry: bool, err: BrainError) -> NoReturn:
        log["error"] = {"kind": err.kind, "message": err.message}
        self._write_log(call, retry, log)
        raise err

    def _record_stats(self, parsed: dict | None, elapsed: float) -> float:
        self.stats.calls += 1
        duration_ms = parsed.get("duration_ms") if parsed else None
        seconds = duration_ms / 1000 if isinstance(duration_ms, (int, float)) else elapsed
        self.stats.seconds += seconds
        if parsed:
            self.stats.turns += int(parsed.get("num_turns", 0) or 0)
            usage = parsed.get("usage") or {}
            cache_creation = int(usage.get("cache_creation_input_tokens", 0) or 0)
            cache_read = int(usage.get("cache_read_input_tokens", 0) or 0)
            self.stats.input_tokens += int(usage.get("input_tokens", 0) or 0) + cache_creation + cache_read
            self.stats.cache_creation_tokens += cache_creation
            self.stats.cache_read_tokens += cache_read
            self.stats.output_tokens += int(usage.get("output_tokens", 0) or 0)
            cost = parsed.get("total_cost_usd")
            if isinstance(cost, (int, float)):
                self.stats.cost_usd += cost
        return seconds

    def _log_path(self, call: BrainCall, retry: bool) -> Path:
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%S")
        base = f"{ts}-{call.kind}-{call.shot_id}-{call.take_id}"
        if retry:
            base += "-retry"
        path = self.log_dir / f"{base}.json"
        n = 2
        while path.exists():
            path = self.log_dir / f"{base}-{n}.json"
            n += 1
        return path

    def _write_log(self, call: BrainCall, retry: bool, payload: dict) -> None:
        atomic_write_text(self._log_path(call, retry), json.dumps(payload, indent=2, default=str))
