"""filmkit and studio --help: pipeline order, one short sentence per command, a description for studio."""
import re

from typer.testing import CliRunner

from filmkit.cli import app as film
from studio.cli import app as studio

runner = CliRunner()
ORDER = ["new", "breakdown", "sheets", "voices", "dialogue", "keyframes", "videos", "review", "direct", "approve",
         "sound", "preview", "export", "status", "validate", "setup", "doctor", "bench"]


def test_film_commands_in_pipeline_order_and_init_hidden():
    out = runner.invoke(film, ["--help"], terminal_width=100).output
    names = re.findall(r"^│ (\w+)\s", out, re.M)
    assert names == ORDER
    assert runner.invoke(film, ["init", "--help"]).exit_code == 0


def test_film_command_lines_are_one_plain_sentence():
    out = runner.invoke(film, ["--help"], terminal_width=200).output
    for line in re.findall(r"^│ \w+\s+(.*?)\s*│$", out, re.M):
        assert not re.search(r"\.(yaml|md|mp4|png|fcpxml)\b|export/|--|`", line), line
        assert line.count(". ") == 0, line


def test_studio_help_has_a_description():
    assert "Open Agentic Cinema Studio in your browser." in runner.invoke(studio, ["--help"]).output
