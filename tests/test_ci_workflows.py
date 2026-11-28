"""The CI rules from the public-repo design: cheap Linux runs on every push, macOS by hand only while the repo is
private, and a tag-triggered release that refuses a tag that doesn't match the package version."""
from pathlib import Path

import yaml

WF = Path(__file__).resolve().parent.parent / ".github" / "workflows"


def load(name):
    doc = yaml.safe_load((WF / name).read_text())
    return doc, doc.get("on", doc.get(True))     # YAML 1.1 reads a bare `on:` key as True


def test_ci_runs_on_every_push_and_pr_on_linux():
    doc, on = load("ci.yml")
    assert "push" in on and "pull_request" in on
    assert {job["runs-on"] for job in doc["jobs"].values()} == {"ubuntu-latest"}
    steps = " ".join(s.get("run", "") for job in doc["jobs"].values() for s in job["steps"])
    assert "uv run pytest" in steps and "npm --prefix web test" in steps and "npm --prefix web run build" in steps


def test_macos_suite_runs_on_pull_requests_and_release_tags():
    """The repository is public, so macOS minutes are free: the Mac suite (the platform ACS runs on) checks every
    pull request to main and every release tag, and can still be run by hand."""
    doc, on = load("macos.yml")
    assert on["pull_request"] == {"branches": ["main"]}
    assert on["push"] == {"tags": ["v*"]}
    assert "workflow_dispatch" in on
    assert doc["jobs"]["python"]["runs-on"].startswith("macos-")


def test_release_checks_the_tag_and_attaches_the_wheel():
    doc, on = load("release.yml")
    assert on == {"push": {"tags": ["v*"]}}
    job = doc["jobs"]["release"]
    assert job["permissions"] == {"contents": "write"}
    runs = [s.get("run", "") for s in job["steps"]]
    check = next(i for i, r in enumerate(runs) if "GITHUB_REF_NAME" in r and "pyproject.toml" in r)
    build = next(i for i, r in enumerate(runs) if "scripts/build_release.sh" in r)
    publish = next(i for i, r in enumerate(runs) if "gh release create" in r)
    assert check < build < publish and "dist/*.whl" in runs[publish]


def test_python_suite_has_room_on_hosted_runners():
    """The full suite takes about an hour on a 2-core hosted runner; the limit must leave headroom."""
    assert load("ci.yml")[0]["jobs"]["python"]["timeout-minutes"] >= 120
    assert load("macos.yml")[0]["jobs"]["python"]["timeout-minutes"] >= 120


def test_ci_tests_the_landing_page():
    doc, _ = load("ci.yml")
    site = doc["jobs"]["site"]
    runs = " ".join(s.get("run", "") for s in site["steps"])
    assert site["runs-on"] == "ubuntu-latest"
    assert "npm --prefix site ci" in runs and "npm --prefix site test" in runs
