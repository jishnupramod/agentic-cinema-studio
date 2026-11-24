"""Serve project files (images, video, audio, sidecars) with Range support, from inside a project only."""
from __future__ import annotations

import mimetypes
import re
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, Response, StreamingResponse

from .projects import NotFound, ProjectRef, find

ALLOWED = {".png", ".jpg", ".jpeg", ".webp", ".mp4", ".mov", ".wav", ".mp3", ".m4a", ".json", ".yaml"}
CHUNK = 1 << 16
router = APIRouter()


def media_url(ref: ProjectRef, path: Path) -> str | None:
    """The URL for a file inside the project; None when the path resolves outside it (a bad record or a symlink)."""
    try:
        rel = Path(path).resolve().relative_to(ref.path.resolve()).as_posix()
    except ValueError:
        return None
    return f"/media/{ref.kind}/{quote(ref.name)}/{quote(rel)}"


def resolve_media(ref: ProjectRef, rel: str) -> Path:
    if rel.startswith("/") or "\x00" in rel:
        raise NotFound()
    path = (ref.path / rel).resolve()
    root = ref.path.resolve()
    if root not in path.parents or path.suffix.lower() not in ALLOWED or not path.is_file():
        raise NotFound()
    return path


@router.get("/media/{kind}/{name}/{rel:path}")
def media(kind: str, name: str, rel: str, request: Request):
    ref = find(request.app.state.root, kind, name)
    path = resolve_media(ref, rel)
    st = path.stat()
    etag = f'"{st.st_size:x}-{int(st.st_mtime_ns):x}"'
    headers = {"ETag": etag, "Cache-Control": "no-cache", "Accept-Ranges": "bytes"}
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)
    ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    rng = request.headers.get("range")
    if not rng:
        return FileResponse(path, media_type=ctype, headers=headers)
    m = re.match(r"bytes=(\d*)-(\d*)$", rng.strip())
    if not m or not (m.group(1) or m.group(2)):
        return Response(status_code=416, headers={"Content-Range": f"bytes */{st.st_size}"})
    start = int(m.group(1)) if m.group(1) else max(0, st.st_size - int(m.group(2) or 0))
    end = int(m.group(2)) if m.group(1) and m.group(2) else st.st_size - 1
    end = min(end, st.st_size - 1)
    if start > end:
        return Response(status_code=416, headers={"Content-Range": f"bytes */{st.st_size}"})

    def body():
        with open(path, "rb") as f:
            f.seek(start)
            left = end - start + 1
            while left > 0:
                data = f.read(min(CHUNK, left))
                if not data:
                    break
                left -= len(data)
                yield data
    headers |= {"Content-Range": f"bytes {start}-{end}/{st.st_size}", "Content-Length": str(end - start + 1)}
    return StreamingResponse(body(), status_code=206, media_type=ctype, headers=headers)
