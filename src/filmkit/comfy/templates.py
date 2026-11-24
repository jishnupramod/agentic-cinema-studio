from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from ..backends import TemplateInfo

BUILTIN_DIR = Path(__file__).resolve().parent.parent / "workflows"


class TemplateError(Exception):
    pass


@dataclass
class Template:
    name: str
    kind: str
    workflow: dict
    title: str = ""
    slots: dict[str, list[list[str]]] = field(default_factory=dict)
    ref_nodes: list[str] = field(default_factory=list)
    requires_nodes: list[str] = field(default_factory=list)
    requires_models: list[dict] = field(default_factory=list)
    frames: dict = field(default_factory=dict)

    def info(self) -> TemplateInfo:
        return TemplateInfo(kind=self.kind, max_refs=len(self.ref_nodes),
                            models=[m["file"] for m in self.requires_models],
                            frame_multiple=self.frames.get("multiple", 1),
                            frame_offset=self.frames.get("offset", 0),
                            max_frames=self.frames.get("max", 100000),
                            has_start_image="start_image" in self.slots,
                            has_end_image="end_image" in self.slots)

    def fill(self, values: dict[str, object], ref_names: list[str]) -> dict:
        if len(ref_names) > len(self.ref_nodes):
            raise TemplateError(f"template '{self.name}' accepts at most {len(self.ref_nodes)} reference images")
        wf = copy.deepcopy(self.workflow)
        for slot, value in values.items():
            for node, inp in self.slots.get(slot, []):
                wf[node]["inputs"][inp] = value
        for i, node in enumerate(self.ref_nodes):
            if i < len(ref_names):
                wf[node]["inputs"]["image"] = ref_names[i]
                continue
            del wf[node]
            for other in wf.values():
                for key in [k for k, v in other["inputs"].items()
                            if isinstance(v, list) and len(v) == 2 and v[0] == node]:
                    del other["inputs"][key]
        return wf


def load_template(name: str, search_dirs: list[Path]) -> Template:
    for d in search_dirs:
        manifest_path = Path(d) / f"{name}.manifest.yaml"
        if manifest_path.exists():
            break
    else:
        raise TemplateError(f"workflow template '{name}' not found in: " + ", ".join(str(d) for d in search_dirs))
    m = yaml.safe_load(manifest_path.read_text())
    if not isinstance(m, dict):
        raise TemplateError(f"template '{name}': manifest {manifest_path} is not a mapping")
    if "kind" not in m:
        raise TemplateError(f"template '{name}': manifest {manifest_path} is missing 'kind'")
    if "workflow" not in m:
        raise TemplateError(f"template '{name}': manifest {manifest_path} is missing 'workflow'")
    workflow_path = manifest_path.parent / m["workflow"]
    if not workflow_path.exists():
        raise TemplateError(f"template '{name}': workflow file '{workflow_path}' does not exist")
    workflow = json.loads(workflow_path.read_text())
    requires = m.get("requires") or {}
    t = Template(name=name, kind=m["kind"], title=str(m.get("title") or name), workflow=workflow, slots=m.get("slots") or {},
                 ref_nodes=[str(n) for n in m.get("ref_nodes") or []],
                 requires_nodes=requires.get("nodes") or [], requires_models=requires.get("models") or [],
                 frames=m.get("frames") or {})
    for slot, targets in t.slots.items():
        for node, inp in targets:
            if node not in workflow:
                raise TemplateError(f"template '{name}': slot '{slot}' points at missing node '{node}'")
    for node in t.ref_nodes:
        if node not in workflow:
            raise TemplateError(f"template '{name}': ref node '{node}' is missing")
    return t
