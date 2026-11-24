import json
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / "web"


def test_web_package_is_acs_web():
    assert json.loads((WEB / "package.json").read_text())["name"] == "acs-web"
    lock = json.loads((WEB / "package-lock.json").read_text())
    assert lock["name"] == "acs-web" and lock["packages"][""]["name"] == "acs-web"
