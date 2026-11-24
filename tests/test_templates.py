import json
import pytest
import yaml
from filmkit.comfy.templates import BUILTIN_DIR, TemplateError, load_template

WORKFLOW = {
    "11": {"class_type": "LoadImage", "inputs": {"image": ""}},
    "12": {"class_type": "LoadImage", "inputs": {"image": ""}},
    "20": {"class_type": "Encode", "inputs": {"prompt": "", "image1": ["11", 0], "image2": ["12", 0]}},
    "40": {"class_type": "KSampler", "inputs": {"seed": 0, "positive": ["20", 0]}},
}
MANIFEST = {
    "kind": "video", "workflow": "t.json",
    "slots": {"prompt": [["20", "prompt"]], "seed": [["40", "seed"]]},
    "ref_nodes": ["11", "12"], "frames": {"multiple": 4, "offset": 1, "max": 81},
    "requires": {"nodes": ["Encode"], "models": [
        {"node": "Loader", "input": "unet_name", "file": "m.gguf", "folder": "diffusion_models"}]},
}


@pytest.fixture
def tdir(tmp_path):
    (tmp_path / "t.json").write_text(json.dumps(WORKFLOW))
    (tmp_path / "t.manifest.yaml").write_text(yaml.safe_dump(MANIFEST))
    return tmp_path


def test_load_and_info(tdir):
    info = load_template("t", [tdir]).info()
    assert (info.kind, info.max_refs, info.models) == ("video", 2, ["m.gguf"])
    assert (info.frame_multiple, info.frame_offset, info.max_frames) == (4, 1, 81)


def test_fill_sets_slots_and_ignores_unknown_values(tdir):
    t = load_template("t", [tdir])
    wf = t.fill({"prompt": "hello", "seed": 7, "width": 640}, ["a.png", "b.png"])
    assert wf["20"]["inputs"]["prompt"] == "hello" and wf["40"]["inputs"]["seed"] == 7
    assert wf["11"]["inputs"]["image"] == "a.png" and wf["12"]["inputs"]["image"] == "b.png"
    assert t.workflow["20"]["inputs"]["prompt"] == ""      # original untouched


def test_fill_removes_unused_ref_nodes_and_their_links(tdir):
    wf = load_template("t", [tdir]).fill({"prompt": "x"}, ["a.png"])
    assert "12" not in wf and "image2" not in wf["20"]["inputs"]
    assert wf["20"]["inputs"]["image1"] == ["11", 0]


def test_errors(tdir, tmp_path):
    with pytest.raises(TemplateError, match="not found"):
        load_template("nope", [tdir])
    with pytest.raises(TemplateError, match="at most 2"):
        load_template("t", [tdir]).fill({}, ["a", "b", "c"])
    bad = dict(MANIFEST, slots={"prompt": [["99", "prompt"]]})
    (tdir / "t.manifest.yaml").write_text(yaml.safe_dump(bad))
    with pytest.raises(TemplateError, match="node '99'"):
        load_template("t", [tdir])


def test_malformed_manifest_raises_template_error_not_a_raw_key_or_file_error(tmp_path):
    (tmp_path / "no_kind.manifest.yaml").write_text(yaml.safe_dump({"workflow": "t.json"}))
    with pytest.raises(TemplateError, match="kind"):
        load_template("no_kind", [tmp_path])

    (tmp_path / "no_workflow.manifest.yaml").write_text(yaml.safe_dump({"kind": "image"}))
    with pytest.raises(TemplateError, match="workflow"):
        load_template("no_workflow", [tmp_path])

    (tmp_path / "missing_file.manifest.yaml").write_text(
        yaml.safe_dump({"kind": "image", "workflow": "nope.json"}))
    with pytest.raises(TemplateError, match="does not exist"):
        load_template("missing_file", [tmp_path])


def test_project_dir_overrides_builtin(tdir, tmp_path):
    other = tmp_path / "proj"
    other.mkdir()
    (other / "t.json").write_text(json.dumps(WORKFLOW))
    (other / "t.manifest.yaml").write_text(yaml.safe_dump(dict(MANIFEST, kind="image")))
    assert load_template("t", [other, tdir]).kind == "image"


@pytest.mark.parametrize("name,kind,max_refs", [
    ("wan21_t2v_1_3b", "video", 0), ("qwen_edit_2509_lightning", "image", 3),
    ("wan22_ti2v_5b", "video", 0), ("wan22_i2v_14b_lightning", "video", 0),
    ("wan22_flf_14b_lightning", "video", 0)])
def test_builtin_templates_load_and_fill(name, kind, max_refs):
    t = load_template(name, [BUILTIN_DIR])
    assert t.kind == kind and t.info().max_refs == max_refs
    values = {"prompt": "p", "negative": "n", "seed": 1, "width": 832, "height": 480, "frames": 17,
              "fps": 16, "start_image": "x.png", "filename_prefix": "filmkit/x"}
    if t.info().has_end_image:
        values["end_image"] = "y.png"
    wf = t.fill(values, ["r.png"][:max_refs])
    for node in wf.values():                       # every link must point at a node that still exists
        for v in node["inputs"].values():
            if isinstance(v, list) and len(v) == 2 and isinstance(v[0], str):
                assert v[0] in wf


def test_has_end_image_true_only_for_flf_template():
    assert load_template("wan22_flf_14b_lightning", [BUILTIN_DIR]).info().has_end_image is True
    assert load_template("wan22_i2v_14b_lightning", [BUILTIN_DIR]).info().has_end_image is False


@pytest.mark.parametrize("name", ["qwen_edit_2511_lightning", "qwen_edit_2511_lightning_2x"])
@pytest.mark.parametrize("nrefs", [0, 1, 3])
def test_qwen_2511_templates_fill_to_consistent_graphs(name, nrefs):
    t = load_template(name, [BUILTIN_DIR])
    info = t.info()
    assert (info.kind, info.max_refs) == ("image", 3)
    assert "qwen-image-edit-2511-Q4_K_M.gguf" in info.models
    assert ("RealESRGAN_x2.pth" in info.models) == name.endswith("_2x")
    wf = t.fill({"prompt": "p", "negative": "n", "seed": 3, "width": 640, "height": 384},
                [f"r{i}.png" for i in range(nrefs)])
    for node in wf.values():
        for v in node["inputs"].values():
            if isinstance(v, list):
                assert v[0] in wf, (v, "dangling")
    assert wf["50"]["inputs"]["filename_prefix"] == "storykit/img"
    assert wf["1"]["inputs"]["unet_name"] == "qwen-image-edit-2511-Q4_K_M.gguf"
    assert wf["4"]["inputs"]["lora_name"] == "Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors"
    assert wf["40"]["inputs"]["positive"] == ["22", 0] and wf["40"]["inputs"]["negative"] == ["23", 0]
    assert wf["50"]["inputs"]["images"] == (["61", 0] if name.endswith("_2x") else ["41", 0])
    if name.endswith("_2x"):
        assert wf["61"]["inputs"] == {"upscale_model": ["60", 0], "image": ["41", 0]}


def test_ace_step_template_loads_and_fills():
    t = load_template("ace_step_15_turbo", [BUILTIN_DIR])
    info = t.info()
    assert info.kind == "audio" and info.max_refs == 0
    assert info.models == ["acestep_v1.5_turbo.safetensors", "qwen_0.6b_ace15.safetensors",
                           "qwen_1.7b_ace15.safetensors", "ace_1.5_vae.safetensors"]
    wf = t.fill({"seed": 9, "seconds": 42, "tags": "warm", "bpm": 70, "keyscale": "A minor"}, [])
    assert wf["5"]["inputs"]["seed"] == 9 and wf["8"]["inputs"]["seed"] == 9
    assert wf["5"]["inputs"]["duration"] == 42 and wf["7"]["inputs"]["seconds"] == 42
    assert wf["5"]["inputs"]["tags"] == "warm" and wf["5"]["inputs"]["bpm"] == 70
    assert wf["5"]["inputs"]["keyscale"] == "A minor"


def test_builtin_manifests_have_titles_and_sources():
    from filmkit.comfy.templates import BUILTIN_DIR, load_template
    names = sorted(p.name.removesuffix(".manifest.yaml") for p in BUILTIN_DIR.glob("*.manifest.yaml"))
    assert len(names) == 9
    for name in names:
        t = load_template(name, [BUILTIN_DIR])
        assert t.title and t.title != name, name
        for m in t.requires_models:
            src = m.get("source")
            assert src, f"{name}: {m['file']} has no source"
            assert set(src) == {"repo", "path", "bytes"}
            assert src["path"].endswith(m["file"])
            assert isinstance(src["bytes"], int) and src["bytes"] > 0


def test_title_falls_back_to_the_name(tmp_path):
    from filmkit.comfy.templates import load_template
    (tmp_path / "mine.json").write_text("{}")
    (tmp_path / "mine.manifest.yaml").write_text("kind: image\nworkflow: mine.json\n")
    assert load_template("mine", [tmp_path]).title == "mine"
