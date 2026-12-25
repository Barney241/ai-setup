import mimetypes
from pathlib import Path

from shop.db import HttpError

MEDIA_ROOT = Path(__file__).resolve().parent.parent / "media"


def fetch(request):
    name = request.query.get("name", "")
    if not name:
        raise HttpError(400, "name is required")
    path = MEDIA_ROOT / name
    if not path.is_file():
        raise HttpError(404, "no such file")
    kind, _ = mimetypes.guess_type(path.name)
    return {"type": kind or "application/octet-stream", "data": path.read_bytes()}
