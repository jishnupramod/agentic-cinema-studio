"""Plain wording for config problems: one line per error, no pydantic internals."""

from __future__ import annotations

import re
from pathlib import Path

from pydantic import ValidationError


def _message(err: dict) -> str:
    if err.get("type") == "literal_error":
        expected = str((err.get("ctx") or {}).get("expected", ""))
        options = [o for o in re.split(r"\s+or\s+|,\s*", expected) if o]
        options = [o.strip("'\"") for o in options]
        if options:
            return "must be one of: " + ", ".join(options)
    msg = str(err.get("msg", "is not valid"))
    return re.sub(r"\s*\[?input_value=.*$", "", msg).strip() or "is not valid"


def plain_validation(e: ValidationError, path: Path, label: str | None = None) -> str:
    """`<file name>: <dotted field>: <message>`, one line per error."""
    name = label or Path(path).name
    lines = []
    for err in e.errors():
        field = ".".join(str(p) for p in err.get("loc", ()))
        lines.append(f"{name}: {field}: {_message(err)}" if field else f"{name}: {_message(err)}")
    return "\n".join(lines)
