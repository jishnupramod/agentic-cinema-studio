import re
from pathlib import Path

README = Path(__file__).resolve().parent.parent / "README.md"
DOCS = README.parent / "docs"
GUIDES = ["getting-started", "stories", "studio", "films", "voices-and-sound", "troubleshooting", "reference"]


def test_readme_top():
    text = README.read_text()
    assert text.startswith("# Agentic Cinema Studio\n")
    assert "curl -fsSL https://acs.slickagent.ai/install.sh | sh" in text
    assert "32 GB" in text
    assert "uv run" not in text
    assert "/Users/" not in text


def test_first_story_sets_the_models_folder_before_downloading():
    steps = README.read_text().split("## Your first story\n", 1)[1].split("\n## ", 1)[0]
    comfy, acs, folder, everything = (steps.index(s) for s in (
        "1. Open Comfy Desktop", "2. In Terminal, run `acs`", "3. Go to Setup and set ComfyUI's models folder",
        "4. Choose \"Get everything for stories\""))
    assert comfy < acs < folder < everything


def test_readme_is_a_front_page():
    assert len(README.read_bytes()) <= 8 * 1024


def test_every_relative_link_resolves():
    for page in [README, *DOCS.glob("*.md")]:
        for target in re.findall(r"\]\((?!https?://|#|mailto:|YOUTUBE_URL_PENDING)([^)#\s]+)", page.read_text()):
            assert (page.parent / target).exists(), f"{page.name} -> {target}"


def test_every_anchor_link_resolves():
    def anchors(text):
        return {re.sub(r"[^\w\- ]", "", h.strip().lower()).replace(" ", "-")
                for h in re.findall(r"^#+ (.+)$", text, re.M)}
    for page in [README, *DOCS.glob("*.md")]:
        text = page.read_text()
        for target, anchor in re.findall(r"\]\(([^)#\s]*)#([^)\s]+)\)", text):
            if target.startswith("http"):
                continue
            dest = (page.parent / target) if target else page
            assert anchor in anchors(dest.read_text()), f"{page.name} -> {target}#{anchor}"


def test_readme_links_every_guide():
    text = README.read_text()
    assert all(f"docs/{g}.md" in text for g in GUIDES)


def test_films_are_labelled_experimental():
    assert "experimental" in (DOCS / "films.md").read_text().split("\n\n", 2)[1].lower()


def test_no_internal_language():
    for page in [README, *DOCS.glob("*.md")]:
        text = page.read_text()
        assert not re.search(r"acceptance run|\bslice \d|docs/superpowers|bench/NOTES|/Users/", text), page.name


SHOTS = ["studio-storyboard.jpg", "studio-render.jpg", "studio-publish.jpg"]


def test_screenshots_are_shown_and_small():
    readme, studio = README.read_text(), (DOCS / "studio.md").read_text()
    for name in SHOTS:
        assert f"docs/images/{name}" in readme and f"images/{name}" in studio, name
    for image in (DOCS / "images").iterdir():
        assert image.stat().st_size <= 300 * 1024, image.name


def test_images_are_referenced_with_alt_text():
    for page in [README, *DOCS.glob("*.md")]:
        for alt in re.findall(r'<img [^>]*?alt="([^"]*)"', page.read_text()) + re.findall(r"!\[([^\]]*)\]", page.read_text()):
            assert alt.strip(), page.name


def test_quoted_section_names_are_on_the_same_page():
    """After the split, `see "Voices"` must name a heading on this page; a section on another page is a link."""
    for page in DOCS.glob("*.md"):
        text = page.read_text()
        heads = {h.strip() for h in re.findall(r"^#+ (.+)$", text, re.M)}
        for name in re.findall(r'see "([^"]+)"', text):
            for part in re.split(r'" and "', name):
                assert any(h.startswith(part) for h in heads), f'{page.name}: see "{part}"'


def test_guides_only_name_commands_that_exist():
    gone = ["acs story report", "run ACS board"]
    for page in [README, *DOCS.glob("*.md")]:
        text = " ".join(page.read_text().split())
        for phrase in gone:
            assert phrase not in text, f"{page.name}: {phrase}"


def test_reference_has_no_dangling_promise():
    assert "Everything below" not in (DOCS / "reference.md").read_text()
