from pathlib import Path

README = Path(__file__).resolve().parent.parent / "README.md"


def test_readme_top():
    text = README.read_text()
    assert text.startswith("# Agentic Cinema Studio\n")
    top = text.split("\n## Studio (web UI)\n", 1)[0]
    assert "curl -fsSL https://acs.slickagent.ai/install.sh | sh" in top
    assert "32 GB" in top
    assert "uv run" not in top
    assert "/Users/" not in top


def test_first_story_sets_the_models_folder_before_downloading():
    top = README.read_text().split("\n## Studio (web UI)\n", 1)[0]
    steps = top.split("## Your first story\n", 1)[1].split("\n## ", 1)[0]
    comfy, acs, folder, everything = (steps.index(s) for s in (
        "1. Open Comfy Desktop", "2. In Terminal, run `acs`", "3. Go to Setup and set ComfyUI's models folder",
        "4. Choose \"Get everything for stories\""))
    assert comfy < acs < folder < everything
