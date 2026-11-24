from __future__ import annotations

import hashlib
import time
import uuid
from pathlib import Path

import httpx


class ComfyError(Exception):
    pass


def combo_options(object_info: dict, node: str, input_name: str) -> list[str] | None:
    inputs = object_info.get(node, {}).get("input", {})
    spec = {**inputs.get("optional", {}), **inputs.get("required", {})}.get(input_name)
    if not spec:
        return None
    if isinstance(spec[0], list):
        return spec[0]
    if spec[0] == "COMBO" and len(spec) > 1:
        return list(spec[1].get("options", []))
    return None


class ComfyClient:
    def __init__(self, base_url: str, timeout_s: float = 7200, poll_s: float = 2.0,
                 poll_grace_s: float = 300, transport: httpx.BaseTransport | None = None,
                 config_name: str = "film.yaml"):
        self.config_name = config_name
        self.base_url = base_url.rstrip("/")
        self.timeout_s = timeout_s
        self.poll_s = poll_s
        self.poll_grace_s = poll_grace_s
        self.client_id = uuid.uuid4().hex
        self._http = httpx.Client(base_url=self.base_url, timeout=60, transport=transport)

    def _request(self, method: str, path: str, **kw) -> httpx.Response:
        try:
            return self._http.request(method, path, **kw)
        except httpx.TransportError as e:
            raise ComfyError(
                f"ComfyUI is not reachable at {self.base_url} ({e.__class__.__name__}). "
                f"Start Comfy Desktop, or fix comfy_url in {self.config_name}.") from e

    def system_stats(self) -> dict:
        return self._request("GET", "/system_stats").json()

    def memory_used_gb(self) -> float | None:
        devices = self.system_stats().get("devices") or []
        if not devices or "vram_total" not in devices[0]:
            return None
        return round((devices[0]["vram_total"] - devices[0]["vram_free"]) / 1024**3, 2)

    def object_info(self) -> dict:
        return self._request("GET", "/object_info").json()

    def upload_image(self, path: Path) -> str:
        data = Path(path).read_bytes()
        name = f"fk_{hashlib.sha1(data).hexdigest()[:16]}{Path(path).suffix.lower()}"
        r = self._request("POST", "/upload/image", files={"image": (name, data)}, data={"overwrite": "true"})
        if r.status_code != 200:
            raise ComfyError(f"image upload failed ({r.status_code}): {r.text[:200]}")
        body = r.json()
        return f"{body['subfolder']}/{body['name']}" if body.get("subfolder") else body["name"]

    def queue(self, workflow: dict) -> str:
        r = self._request("POST", "/prompt", json={"prompt": workflow, "client_id": self.client_id})
        if r.status_code != 200:
            try:
                body = r.json()
            except ValueError:
                raise ComfyError(f"ComfyUI rejected the workflow ({r.status_code}): {r.text[:300]}")
            lines = [body.get("error", {}).get("message", "workflow rejected")]
            for node_id, ne in (body.get("node_errors") or {}).items():
                for err in ne.get("errors", []):
                    lines.append(f"node {node_id} {ne.get('class_type')}: {err.get('message')} ({err.get('details')})")
            raise ComfyError("; ".join(lines))
        try:
            return r.json()["prompt_id"]
        except (ValueError, KeyError) as e:
            raise ComfyError(f"unexpected response from ComfyUI /prompt ({r.status_code}): "
                             f"{r.text[:300]}") from e

    def _interrupt(self) -> None:
        try:
            self._request("POST", "/interrupt")
        except Exception:
            pass   # best effort: we're already failing/bailing out, don't let this mask that

    def wait(self, prompt_id: str) -> dict:
        deadline = time.monotonic() + self.timeout_s
        failure_deadline: float | None = None   # set on the first poll failure, cleared on success
        vanished_checks = 0
        while True:
            try:
                entry = self._request("GET", f"/history/{prompt_id}").json().get(prompt_id)
            except (ComfyError, ValueError) as e:
                # Tolerate a blip (ReadTimeout, a connection drop, a malformed response) for a
                # grace window instead of failing the take while the ComfyUI job keeps running.
                now = time.monotonic()
                if failure_deadline is None:
                    failure_deadline = now + self.poll_grace_s
                if now >= failure_deadline:
                    self._interrupt()
                    raise ComfyError(f"lost contact with ComfyUI while waiting for "
                                     f"job {prompt_id}: {e}") from e
                if now >= deadline:
                    self._interrupt()
                    raise ComfyError(f"job {prompt_id} timed out after {self.timeout_s}s and was interrupted")
                time.sleep(self.poll_s)
                continue
            failure_deadline = None
            if entry:
                status = entry.get("status", {})
                if status.get("status_str") == "error":
                    for event, data in status.get("messages", []):
                        if event == "execution_error":
                            raise ComfyError(f"{data.get('node_type')}: {data.get('exception_message', '').strip()}")
                    raise ComfyError("ComfyUI job failed (no error detail in history)")
                return entry
            # No history entry yet. If ComfyUI restarted mid-job, it never will — confirm the
            # job is still known (running or queued) rather than spin for the full timeout.
            try:
                q = self._request("GET", "/queue").json()
                known = any(item[1] == prompt_id
                           for item in q.get("queue_running", []) + q.get("queue_pending", []))
            except (ComfyError, ValueError):
                known = True   # a /queue hiccup is not evidence the job vanished
            if known:
                vanished_checks = 0
            else:
                vanished_checks += 1
                if vanished_checks >= 2:
                    raise ComfyError(f"job {prompt_id} vanished from ComfyUI (server restarted?)")
            if time.monotonic() >= deadline:
                self._interrupt()
                raise ComfyError(f"job {prompt_id} timed out after {self.timeout_s}s and was interrupted")
            time.sleep(self.poll_s)

    def download(self, entry: dict, dest: Path) -> None:
        r = self._request("GET", "/view", params={"filename": entry["filename"],
                                                  "subfolder": entry.get("subfolder", ""),
                                                  "type": entry.get("type", "output")})
        if r.status_code != 200:
            raise ComfyError(f"could not download {entry['filename']} ({r.status_code})")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(r.content)

    def run(self, workflow: dict, out_dir: Path, stem: str) -> list[Path]:
        prompt_id = self.queue(workflow)
        try:
            history = self.wait(prompt_id)
        except KeyboardInterrupt:
            # Ctrl-C: cancel the in-flight ComfyUI job (best effort) so a resumed run doesn't
            # queue a duplicate behind the one we just abandoned.
            self._interrupt()
            raise
        entries = [item for node_out in history.get("outputs", {}).values()
                   for value in node_out.values() if isinstance(value, list)
                   for item in value if isinstance(item, dict) and "filename" in item]
        if not entries:
            raise ComfyError("job finished but produced no output files")
        files = []
        for i, entry in enumerate(entries):
            suffix = Path(entry["filename"]).suffix
            dest = Path(out_dir) / (f"{stem}{suffix}" if i == 0 else f"{stem}_{i + 1}{suffix}")
            self.download(entry, dest)
            files.append(dest)
        return files
