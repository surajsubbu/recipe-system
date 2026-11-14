"""
Local copies of recipe images.

Instagram/Facebook CDN links are signed and expire after a few days, and any
source site can delete or move its photos. At save time we download the
image into MEDIA_ROOT and store a relative "/media/recipes/<uuid>.<ext>" path,
served by FastAPI's StaticFiles mount in app/main.py.
"""
import logging
import os
import uuid
from pathlib import Path
from typing import Optional

import httpx

from app.utils.net import UnsafeURLError, assert_public_url

logger = logging.getLogger(__name__)

MEDIA_ROOT = Path(os.getenv("MEDIA_ROOT", "/app/media"))
RECIPE_DIR = MEDIA_ROOT / "recipes"
MEDIA_PREFIX = "/media/"
_MAX_BYTES = 10 * 1024 * 1024
_EXTENSIONS = {
    "image/jpeg": "jpg", "image/jpg": "jpg", "image/png": "png",
    "image/webp": "webp", "image/gif": "gif", "image/avif": "avif",
}
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept": "image/avif,image/webp,image/*,*/*;q=0.8",
}


def is_local_media(url: Optional[str]) -> bool:
    return bool(url) and url.startswith(MEDIA_PREFIX)


def save_image(url: Optional[str]) -> Optional[str]:
    """
    Download `url` and return its local "/media/recipes/…" path, or None if it
    can't be fetched safely. Already-local paths are returned unchanged.
    """
    if not url:
        return None
    if is_local_media(url):
        return url
    try:
        assert_public_url(url)
        with httpx.Client(timeout=20, follow_redirects=True, headers=_HEADERS) as client:
            with client.stream("GET", url) as resp:
                resp.raise_for_status()
                # Redirects must not lead somewhere internal either
                assert_public_url(str(resp.url))
                ctype = resp.headers.get("content-type", "").split(";")[0].strip().lower()
                ext = _EXTENSIONS.get(ctype)
                if not ext:
                    logger.warning("[media] %s is not an image (%s)", url[:120], ctype)
                    return None
                data = bytearray()
                for chunk in resp.iter_bytes():
                    data.extend(chunk)
                    if len(data) > _MAX_BYTES:
                        logger.warning("[media] %s is larger than 10 MB — skipped", url[:120])
                        return None
    except (UnsafeURLError, httpx.HTTPError) as exc:
        logger.warning("[media] could not download %s: %s", url[:120], exc)
        return None

    RECIPE_DIR.mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4().hex}.{ext}"
    (RECIPE_DIR / name).write_bytes(bytes(data))
    return f"{MEDIA_PREFIX}recipes/{name}"


def delete_image(path: Optional[str]) -> None:
    """Remove a local image file (used when a recipe is deleted or its image replaced)."""
    if not is_local_media(path):
        return
    target = (MEDIA_ROOT / path[len(MEDIA_PREFIX):]).resolve()
    if MEDIA_ROOT.resolve() in target.parents and target.exists():
        target.unlink()
