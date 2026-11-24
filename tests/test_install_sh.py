import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "install.sh"
TOOLS = ["sh", "basename", "mktemp", "cat", "mkdir", "dirname", "env", "printf", "tr", "rm", "chmod", "sed", "head"]
NEXT = ("Next:\n  1. Install and open Comfy Desktop: https://www.comfy.org/download\n  2. Run: acs\n"
        "  3. On the studio's Setup page, set ComfyUI's models folder, then choose Get everything for stories.\n")
RELEASE_API = "https://api.github.com/repos/jishnupramod/agentic-cinema-studio/releases/latest"
WHEEL_URL = ("https://github.com/jishnupramod/agentic-cinema-studio/releases/download/v0.2.0/"
             "agentic_cinema_studio-0.2.0-py3-none-any.whl")
# the shape of GitHub's answer: pretty-printed, a source archive and a checksum next to the wheel
RELEASE_JSON = """{
  "tag_name": "v0.2.0",
  "assets": [
    {
      "name": "agentic_cinema_studio-0.2.0.tar.gz",
      "browser_download_url": "https://github.com/jishnupramod/agentic-cinema-studio/releases/download/v0.2.0/agentic_cinema_studio-0.2.0.tar.gz"
    },
    {
      "name": "agentic_cinema_studio-0.2.0-py3-none-any.whl",
      "browser_download_url": "%s"
    },
    {
      "name": "agentic_cinema_studio-0.2.0-py3-none-any.whl.sha256",
      "browser_download_url": "%s.sha256"
    }
  ]
}
""" % (WHEEL_URL, WHEEL_URL)


def _write(path: Path, body: str):
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


class Env:
    def __init__(self, tmp: Path, *, arch="arm64", mem="68719476736", with_uv=True,
                 with_claude=True, with_ffmpeg=True, with_brew=False, curl_fails=False, acs_on_path=False,
                 with_git=True, release_json=RELEASE_JSON):
        self.tmp = tmp
        self.home = tmp / "home"
        self.home.mkdir()
        self.bin = tmp / "stubs"
        self.bin.mkdir()
        self.log = tmp / "log.txt"
        self.log.write_text("")
        for t in TOOLS:
            real = shutil.which(t)
            if real:
                (self.bin / t).symlink_to(real)
        L = f'echo "$(basename "$0") $*" >> "{self.log}"\n'
        _write(self.bin / "uname", f'case "$1" in -s) echo Darwin;; -m) echo {arch};; esac\n')
        _write(self.bin / "sysctl", f"echo {mem}\n")
        _write(self.bin / "sudo", L + "exit 99\n")
        # curl answers GitHub's release API with `release_json`, and prints a tiny uv installer that drops a stub uv
        uvbody = self._uv_body()
        self.release = tmp / "release.json"
        if release_json is not None:
            self.release.write_text(release_json)
        if curl_fails:
            _write(self.bin / "curl", L + "exit 22\n")
        else:
            _write(self.bin / "curl", L +
                   f'for a in "$@"; do if [ "$a" = "{RELEASE_API}" ]; then\n'
                   f'  [ -f "{self.release}" ] || exit 22\n  cat "{self.release}"\n  exit 0\nfi; done\n'
                   'out=""\nwhile [ $# -gt 0 ]; do [ "$1" = "-o" ] && out="$2"; shift; done\n'
                   '[ -n "$out" ] || exit 2\n'
                   f'cat > "$out" <<\'EOT\'\nmkdir -p "$HOME/.local/bin"\ncat > "$HOME/.local/bin/uv" <<\'EOS\'\n#!/bin/sh\n{uvbody}EOS\nchmod +x "$HOME/.local/bin/uv"\nEOT\n')
        if acs_on_path:
            _write(self.bin / "acs", f'echo "acs $*" >> "{self.log}"\n')
        if with_uv:
            _write(self.bin / "uv", self._uv_body())
        if with_claude:
            _write(self.bin / "claude", "")
        if with_ffmpeg:
            _write(self.bin / "ffmpeg", "")
            _write(self.bin / "ffprobe", "")
        if with_git:
            _write(self.bin / "git", "")
        if with_brew:
            _write(self.bin / "brew", L + 'case "$1" in --prefix) echo "' + str(tmp) + '";; esac\n')

    def _uv_body(self):
        return (
            f'echo "uv $*" >> "{self.log}"\n'
            'if [ "$1 $2" = "tool install" ]; then\n'
            '  mkdir -p "$HOME/.local/bin"\n'
            '  printf \'#!/bin/sh\\necho "acs $*" >> "%s"\\n\' "' + str(self.log) + '" > "$HOME/.local/bin/acs"\n'
            '  chmod +x "$HOME/.local/bin/acs"\n'
            'fi\n'
        )

    def run(self, wheel="/tmp/x.whl"):
        env = {"PATH": str(self.bin), "HOME": str(self.home)}
        if wheel is not None:
            env["ACS_WHEEL"] = wheel
        r = subprocess.run(["sh", str(SCRIPT)], env=env, capture_output=True, text=True)
        return r, r.stdout + r.stderr

    def calls(self):
        return self.log.read_text().splitlines()


@pytest.fixture
def mk(tmp_path):
    n = [0]

    def make(**kw):
        n[0] += 1
        d = tmp_path / f"e{n[0]}"
        d.mkdir()
        return Env(d, **kw)
    return make


def test_refuses_intel(mk):
    e = mk(arch="x86_64")
    r, out = e.run()
    assert r.returncode == 1
    assert "Agentic Cinema Studio needs a Mac with Apple Silicon." in out
    assert not any(c.startswith("uv ") for c in e.calls())


def test_warns_low_memory(mk):
    e = mk(mem="17179869184")
    r, out = e.run()
    assert r.returncode == 0
    assert "This Mac has 16 GB of memory. Stories need 32 GB to run well; films won't fit." in out
    assert "uv tool install --force /tmp/x.whl" in e.calls()


def test_no_warning_with_enough_memory(mk):
    r, out = mk().run()
    assert "of memory" not in out


def test_installs_uv_when_missing(mk):
    e = mk(with_uv=False)
    r, out = e.run()
    assert r.returncode == 0, out
    assert any("https://astral.sh/uv/install.sh" in c for c in e.calls() if c.startswith("curl"))
    assert "uv tool install --force /tmp/x.whl" in e.calls()


def test_installs_wheel_from_acs_wheel(mk):
    e = mk()
    r, out = e.run(wheel="/tmp/x.whl")
    assert r.returncode == 0, out
    assert "uv tool install --force /tmp/x.whl" in e.calls()
    assert not any(c.startswith("curl") for c in e.calls())


def test_default_wheel_is_the_latest_releases_wheel(mk):
    e = mk()
    r, out = e.run(wheel=None)
    assert r.returncode == 0, out
    assert any(c.startswith("curl ") and RELEASE_API in c for c in e.calls())
    assert f"uv tool install --force {WHEEL_URL}" in e.calls()


def test_default_wheel_from_compact_json(mk):
    compact = "".join(line.strip() for line in RELEASE_JSON.splitlines())
    e = mk(release_json=compact)
    r, out = e.run(wheel=None)
    assert r.returncode == 0, out
    assert f"uv tool install --force {WHEEL_URL}" in e.calls()


@pytest.mark.parametrize("answer", [None, '{"message": "Not Found"}', '{"assets": []}'])
def test_no_release_wheel_stops_with_message(mk, answer):
    e = mk(release_json=answer)
    r, out = e.run(wheel=None)
    assert r.returncode == 1
    assert ("Couldn't find an Agentic Cinema Studio release to install. Check the internet connection and run "
            "this installer again.") in out
    assert not any("tool install" in c for c in e.calls())


def test_git_hint_only_when_missing(mk):
    hint = "Install Apple's command-line tools: xcode-select --install"
    assert hint not in mk().run()[1]
    r, out = mk(with_git=False).run()
    assert r.returncode == 0, out
    assert hint in out and out.endswith(NEXT)


def test_sets_projects_folder(mk):
    e = mk()
    r, out = e.run()
    assert f"acs setup projects-folder --if-unset {e.home}/Movies/Agentic Cinema Studio" in e.calls()


def test_claude_hint_only_when_missing(mk):
    assert "https://claude.com/claude-code" not in mk().run()[1]
    r, out = mk(with_claude=False).run()
    assert "Install Claude Code and log in: https://claude.com/claude-code" in out


def test_ffmpeg_without_brew_prints_hint(mk):
    r, out = mk(with_ffmpeg=False).run()
    assert r.returncode == 0
    assert "Install ffmpeg: brew install ffmpeg (or see https://ffmpeg.org/download.html)" in out


def test_ffmpeg_with_brew_installs(mk):
    e = mk(with_ffmpeg=False, with_brew=True)
    r, out = e.run()
    assert "brew install ffmpeg" in e.calls()


def test_ffmpeg_present_skips_brew(mk):
    e = mk(with_brew=True)
    e.run()
    assert "brew install ffmpeg" not in e.calls()


def test_never_calls_sudo(mk):
    for kw in [{}, {"with_uv": False}, {"with_ffmpeg": False, "with_brew": True},
               {"with_ffmpeg": False}, {"with_claude": False}, {"mem": "1073741824"}]:
        e = mk(**kw)
        e.run()
        assert not any(c.startswith("sudo") for c in e.calls()), kw


def test_rerun_is_clean(mk):
    e = mk(with_uv=False)
    assert e.run()[0].returncode == 0
    assert e.run()[0].returncode == 0


def test_prints_next_steps(mk):
    r, out = mk().run()
    assert out.endswith(NEXT), out


def test_update_shell_and_new_terminal_hint(mk):
    e = mk()
    r, out = e.run()
    assert "uv tool update-shell" in e.calls()
    assert "Open a new Terminal window before running acs." in out
    assert out.index("Open a new Terminal") < out.index("Next:")
    assert out.endswith(NEXT)


def test_no_terminal_hint_when_acs_already_on_path(mk):
    r, out = mk(acs_on_path=True).run()
    assert "Open a new Terminal" not in out
    assert out.endswith(NEXT)


def test_failed_uv_download_stops_with_message(mk):
    e = mk(with_uv=False, curl_fails=True)
    r, out = e.run()
    assert r.returncode == 1
    assert "Couldn't install uv. See https://docs.astral.sh/uv/ and run this installer again." in out
    assert not any("tool install" in c for c in e.calls())


def test_rerun_keeps_saved_projects_folder_flag(mk):
    e = mk()
    e.run()
    e.run()
    sets = [c for c in e.calls() if c.startswith("acs setup projects-folder")]
    assert len(sets) == 2 and all("--if-unset" in c for c in sets)
