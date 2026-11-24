from __future__ import annotations

from pathlib import Path

from ..comfy.client import ComfyClient, ComfyError, combo_options
from ..comfy.templates import Template, TemplateError, load_template
from . import BackendError, ImageJob, Problem, TemplateInfo, VideoJob


class ComfyBackend:
    name = "comfy"

    def __init__(self, client: ComfyClient, template_dirs: list[Path]):
        self.client = client
        self.template_dirs = template_dirs
        self._cache: dict[str, Template] = {}

    def _template(self, name: str) -> Template:
        if name not in self._cache:
            self._cache[name] = load_template(name, self.template_dirs)
        return self._cache[name]

    def template_info(self, template: str) -> TemplateInfo:
        return self._template(template).info()

    def check(self, templates: list[str]) -> list[Problem]:
        try:
            info = self.client.object_info()
        except ComfyError as e:
            return [Problem(str(e))]
        problems: list[Problem] = []
        for name in templates:
            try:
                t = self._template(name)
            except TemplateError as e:
                problems.append(Problem(str(e)))
                continue
            for node in t.requires_nodes:
                if node not in info:
                    problems.append(Problem(
                        f"template '{name}' needs node '{node}', which ComfyUI does not have "
                        "(custom node pack not installed?)"))
            for m in t.requires_models:
                options = combo_options(info, m["node"], m["input"])
                if options is not None and m["file"] not in options:
                    problems.append(Problem(
                        f"template '{name}' needs model file '{m['file']}' — put it in models/{m['folder']} "
                        "and restart ComfyUI"))
        return problems

    def _run(self, template: str, values: dict, refs: list[Path], out_dir: Path, stem: str) -> list[Path]:
        try:
            t = self._template(template)
            names = [self.client.upload_image(r) for r in refs]
            values = {**values, "filename_prefix": f"filmkit/{stem}"}
            return self.client.run(t.fill(values, names), out_dir, stem)
        except (ComfyError, TemplateError) as e:
            raise BackendError(str(e)) from e

    def generate_image(self, job: ImageJob) -> list[Path]:
        values = {"prompt": job.prompt, "negative": job.negative, "seed": job.seed,
                  "width": job.width, "height": job.height}
        return self._run(job.template, values, job.refs, job.out_dir, job.stem)

    def generate_video(self, job: VideoJob) -> list[Path]:
        values = {"prompt": job.prompt, "negative": job.negative, "seed": job.seed, "width": job.width,
                  "height": job.height, "frames": job.frames, "fps": job.fps}
        try:
            if job.start_image is not None:
                values["start_image"] = self.client.upload_image(job.start_image)
            if job.end_image is not None:
                values["end_image"] = self.client.upload_image(job.end_image)
        except ComfyError as e:
            raise BackendError(str(e)) from e
        return self._run(job.template, values, [], job.out_dir, job.stem)
