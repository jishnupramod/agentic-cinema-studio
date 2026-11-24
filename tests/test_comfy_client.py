import json
from pathlib import Path

import httpx
import pytest
from filmkit.comfy.client import ComfyClient, ComfyError, combo_options


def make_client(handler, **kw):
    return ComfyClient("http://comfy.test", poll_s=0, transport=httpx.MockTransport(handler), **kw)


def test_unreachable_gives_clear_error():
    def handler(req):
        raise httpx.ConnectError("refused")
    with pytest.raises(ComfyError, match="not reachable at http://comfy.test"):
        make_client(handler).system_stats()


def test_memory_used_gb():
    gb = 1024**3
    c = make_client(lambda r: httpx.Response(200, json={"devices": [{"vram_total": 36 * gb, "vram_free": 30 * gb}]}))
    assert c.memory_used_gb() == 6.0


def test_upload_uses_content_hash_name(tmp_path):
    img = tmp_path / "ref.png"; img.write_bytes(b"pngbytes")
    seen = {}
    def handler(req):
        seen["body"] = req.content
        return httpx.Response(200, json={"name": "fk_abc.png", "subfolder": "", "type": "input"})
    assert make_client(handler).upload_image(img) == "fk_abc.png"
    assert b'filename="fk_' in seen["body"] and b"pngbytes" in seen["body"]


def test_queue_reports_node_errors():
    body = {"error": {"message": "Prompt outputs failed validation"},
            "node_errors": {"1": {"class_type": "UNETLoader",
                                  "errors": [{"message": "Value not in list", "details": "unet_name: 'x'"}]}}}
    with pytest.raises(ComfyError, match="UNETLoader.*Value not in list.*unet_name"):
        make_client(lambda r: httpx.Response(400, json=body)).queue({})


def test_run_polls_then_downloads(tmp_path):
    polls = {"n": 0}
    def handler(req):
        if req.url.path == "/prompt":
            assert "prompt" in json.loads(req.content)
            return httpx.Response(200, json={"prompt_id": "p1"})
        if req.url.path == "/history/p1":
            polls["n"] += 1
            if polls["n"] < 3:
                return httpx.Response(200, json={})
            return httpx.Response(200, json={"p1": {
                "status": {"status_str": "success", "completed": True, "messages": []},
                "outputs": {"9": {"images": [{"filename": "x_00001.mp4", "subfolder": "filmkit", "type": "output"}],
                                  "animated": [True]}}}})
        if req.url.path == "/view":
            assert req.url.params["filename"] == "x_00001.mp4" and req.url.params["subfolder"] == "filmkit"
            return httpx.Response(200, content=b"VIDEO")
        if req.url.path == "/queue":
            return httpx.Response(200, json={"queue_running": [[0, "p1"]], "queue_pending": []})
        raise AssertionError(req.url)
    files = make_client(handler).run({"1": {}}, tmp_path, "v001")
    assert files == [tmp_path / "v001.mp4"] and files[0].read_bytes() == b"VIDEO" and polls["n"] == 3


def test_wait_raises_on_execution_error():
    entry = {"p1": {"outputs": {}, "status": {"status_str": "error", "completed": False, "messages": [
        ["execution_error", {"node_type": "KSampler", "exception_message": "MPS out of memory"}]]}}}
    with pytest.raises(ComfyError, match="KSampler: MPS out of memory"):
        make_client(lambda r: httpx.Response(200, json=entry)).wait("p1")


def test_wait_times_out_and_interrupts():
    calls = []
    def handler(req):
        calls.append(req.url.path)
        return httpx.Response(200, json={"queue_running": [], "queue_pending": []})
    with pytest.raises(ComfyError, match="timed out"):
        make_client(handler, timeout_s=0).wait("p1")
    assert "/interrupt" in calls


def test_wait_tolerates_a_transient_poll_failure_within_the_grace_window():
    polls = {"n": 0}
    def handler(req):
        if req.url.path == "/history/p1":
            polls["n"] += 1
            if polls["n"] == 1:
                raise httpx.ReadTimeout("blip")
            return httpx.Response(200, json={"p1": {
                "status": {"status_str": "success", "completed": True, "messages": []},
                "outputs": {}}})
        raise AssertionError(req.url)
    entry = make_client(handler).wait("p1")
    assert entry["status"]["status_str"] == "success" and polls["n"] == 2


def test_wait_gives_up_after_the_poll_grace_window_and_interrupts():
    calls = []
    def handler(req):
        calls.append(req.url.path)
        if req.url.path == "/history/p1":
            raise httpx.ReadTimeout("down")
        return httpx.Response(200, json={})
    with pytest.raises(ComfyError, match="lost contact"):
        make_client(handler, timeout_s=9999, poll_grace_s=0).wait("p1")
    assert "/interrupt" in calls


def test_wait_raises_when_job_vanishes_from_comfyui():
    def handler(req):
        if req.url.path == "/history/p1":
            return httpx.Response(200, json={})
        if req.url.path == "/queue":
            return httpx.Response(200, json={"queue_running": [], "queue_pending": []})
        raise AssertionError(req.url)
    with pytest.raises(ComfyError, match="vanished"):
        make_client(handler, timeout_s=9999).wait("p1")


def test_wait_does_not_declare_vanished_while_still_queued_or_running():
    polls = {"n": 0}
    def handler(req):
        if req.url.path == "/history/p1":
            polls["n"] += 1
            if polls["n"] < 3:
                return httpx.Response(200, json={})
            return httpx.Response(200, json={"p1": {
                "status": {"status_str": "success", "completed": True, "messages": []},
                "outputs": {}}})
        if req.url.path == "/queue":
            return httpx.Response(200, json={"queue_running": [[0, "p1"]], "queue_pending": []})
        raise AssertionError(req.url)
    entry = make_client(handler).wait("p1")
    assert entry["status"]["status_str"] == "success"


def test_run_interrupts_comfyui_job_on_keyboard_interrupt():
    calls = []
    def handler(req):
        calls.append(req.url.path)
        if req.url.path == "/prompt":
            return httpx.Response(200, json={"prompt_id": "p1"})
        if req.url.path == "/history/p1":
            raise KeyboardInterrupt()
        if req.url.path == "/interrupt":
            return httpx.Response(200, json={})
        raise AssertionError(req.url)
    with pytest.raises(KeyboardInterrupt):
        make_client(handler).run({"1": {}}, Path("/tmp/nonexistent"), "x")
    assert calls.count("/interrupt") == 1


def test_wait_wraps_non_json_history_response_as_comfy_error():
    def handler(req):
        if req.url.path == "/history/p1":
            return httpx.Response(500, content=b"<html>Internal Server Error</html>")
        if req.url.path == "/interrupt":
            return httpx.Response(200, json={})
        raise AssertionError(req.url)
    # poll_grace_s=0: no tolerance, so this raises on the very first failed poll instead of
    # waiting out the (default 300s) grace window added by I-4.
    with pytest.raises(ComfyError):
        make_client(handler, timeout_s=9999, poll_grace_s=0).wait("p1")


def test_queue_wraps_non_json_5xx_response():
    # Already-correct behaviour (the != 200 branch already guards r.json()); kept as a
    # regression test since this is one of the two paths the finding calls out.
    with pytest.raises(ComfyError, match="rejected the workflow"):
        make_client(lambda r: httpx.Response(500, content=b"<html>Server Error</html>")).queue({})


def test_queue_wraps_non_json_200_response():
    # A 200 with a body that isn't valid JSON (or is missing prompt_id) must not raise a raw
    # ValueError/KeyError out of queue().
    with pytest.raises(ComfyError):
        make_client(lambda r: httpx.Response(200, content=b"not json")).queue({})


def test_run_without_outputs_is_an_error(tmp_path):
    def handler(req):
        if req.url.path == "/prompt":
            return httpx.Response(200, json={"prompt_id": "p1"})
        return httpx.Response(200, json={"p1": {"outputs": {}, "status": {"status_str": "success", "completed": True}}})
    with pytest.raises(ComfyError, match="produced no output files"):
        make_client(handler).run({}, tmp_path, "k001")


def test_combo_options_both_formats():
    info = {"A": {"input": {"required": {"f": [["a.gguf", "b.gguf"]]}}},
            "B": {"input": {"required": {"f": ["COMBO", {"options": ["c.safetensors"]}]}}}}
    assert combo_options(info, "A", "f") == ["a.gguf", "b.gguf"]
    assert combo_options(info, "B", "f") == ["c.safetensors"]
    assert combo_options(info, "Z", "f") is None and combo_options(info, "A", "nope") is None
