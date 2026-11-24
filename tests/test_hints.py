import ast
import re
import subprocess
from pathlib import Path

from rich.console import Console

from filmkit.hints import hint, print_hint

ROOT = Path(__file__).resolve().parent.parent


def test_hint_relative_inside_cwd(tmp_path):
    assert hint("acs story write", tmp_path / "stories/moon", cwd=tmp_path) == "acs story write -p stories/moon"


def test_hint_absolute_outside_cwd(tmp_path):
    cwd = tmp_path / "a"
    cwd.mkdir()
    other = tmp_path / "b" / "x"
    assert hint("acs film sound plan", other, cwd=cwd) == f"acs film sound plan -p {other.resolve()}"


def test_hint_no_project():
    assert hint("acs doctor") == "acs doctor"


def test_hint_quotes_spaces(tmp_path):
    p = tmp_path / "Movies" / "Agentic Cinema Studio" / "stories" / "x"
    out = hint("acs story write", p, cwd=tmp_path / "elsewhere")
    assert out.endswith(f"-p '{p.resolve()}'")


def test_hint_never_wraps():
    c = Console(width=40, record=True, force_terminal=False)
    text = hint("acs story write", Path("/" + "/".join(["d" * 15] * 6)), cwd=Path("/nowhere"))
    print_hint(c, text)
    out = c.export_text()
    assert text in out and len(out.strip().splitlines()) == 1


# old command names (any verb), repo scripts and `uv run`: none of them works for someone who installed ACS
BAD = re.compile(r"(?<!-m )\b(storykit|filmkit) [a-z][a-z-]*\b|\bscripts/|\buv run\b")


def _py_strings(text: str):
    """(line, string) for every string literal in a Python file except docstrings: what can reach a person."""
    tree = ast.parse(text)
    docs = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                docs.add(id(first.value))
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
            yield node.lineno, node.value


def test_no_old_command_names_in_messages():
    files = subprocess.run(["git", "ls-files", "src/*.py", "web/src/*.tsx", "web/src/*.ts"], cwd=ROOT,
                           capture_output=True, text=True, check=True).stdout.split()
    bad = []
    for f in files:
        if f.startswith("src/acs/"):
            continue
        text = (ROOT / f).read_text()
        if f.endswith(".py"):
            bad += [f"{f}:{n}: {v.strip()[:100]}" for n, v in _py_strings(text) if BAD.search(v)]
            continue
        for n, line in enumerate(text.splitlines(), 1):
            m = BAD.search(line)
            if m and ('"' in line[:m.start()] or "'" in line[:m.start()] or "`" in line[:m.start()]):
                bad.append(f"{f}:{n}: {line.strip()[:100]}")
    assert not bad, "\n".join(bad)


def test_the_guard_sees_what_it_should():
    found = [v for _, v in _py_strings('"""storykit pipeline docstring"""\nx = f"run scripts/x.sh {y}"\n'
                                       'z = "acs setup"\nw = "uv run acs"\nv = "filmkit new-thing"\n')
             if BAD.search(v)]
    assert sorted(found) == ["filmkit new-thing", "run scripts/x.sh ", "uv run acs"]
    assert not BAD.search("python -m filmkit setup")
