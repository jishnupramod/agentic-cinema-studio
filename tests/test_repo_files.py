import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_licence_is_apache_2():
    text = (ROOT / "LICENSE").read_text()
    assert "Apache License" in text and "Version 2.0, January 2004" in text


def test_package_metadata():
    meta = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    assert meta["license"] == "Apache-2.0" and meta["readme"] == "README.md"
    assert meta["authors"] == [{"name": "Jishnu Pramod"}]
    assert meta["urls"]["Repository"] == "https://github.com/jishnupramod/agentic-cinema-studio"
    assert "Claude Code" in meta["description"]


def test_third_party_names_the_non_commercial_and_gated_licences():
    text = (ROOT / "THIRD_PARTY.md").read_text()
    for needle in ("OmniVoice", "CC-BY-NC", "non-commercial", "Stable Audio", "SIL Open Font License"):
        assert needle in text


def test_contributor_files_exist():
    for f in ("SECURITY.md", "CONTRIBUTING.md", ".github/PULL_REQUEST_TEMPLATE.md",
              ".github/ISSUE_TEMPLATE/bug_report.yml", ".github/ISSUE_TEMPLATE/feature_idea.yml"):
        assert (ROOT / f).is_file(), f


def test_no_internal_spec_paths_in_shipped_code():
    hits = [p for p in (ROOT / "src").rglob("*.py") if "docs/superpowers" in p.read_text()]
    assert hits == []


def test_third_party_lists_every_setup_install_and_source():
    text = (ROOT / "THIRD_PARTY.md").read_text()
    for needle in ("Comfy-Org/Wan_2.1_ComfyUI_repackaged", "FFmpeg", "astral-sh/uv"):
        assert needle in text, needle


def test_third_party_names_the_landing_page_fonts():
    text = (ROOT / "THIRD_PARTY.md").read_text()
    for font in ("Big Shoulders Display", "Instrument Sans", "Caveat"):
        assert font in text
    assert "site/assets/fonts/LICENSE.md" in text


def test_site_readme_covers_media_preview_deploy_and_the_switch():
    text = (ROOT / "site" / "README.md").read_text()
    for needle in ("make-media.sh", "npm test", "npm run dev", "npm run deploy", "sourceUrl", "install.sh"):
        assert needle in text


def test_contributing_points_at_the_landing_page():
    assert "site/README.md" in (ROOT / "CONTRIBUTING.md").read_text()
