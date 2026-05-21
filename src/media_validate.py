"""Validation and sanitization for media uploads.

Why this exists: client-asserted Content-Type and filenames are forgeable.
An attacker can claim image/png on a file whose bytes are HTML or an SVG
with embedded <script>, then host a link to /media/{id}. Top-level
navigation to the resulting URL executes the payload on Conjure's main
origin — bypassing the iframe CSP entirely.

The structural defense is to verify the bytes actually match an allowlisted
binary format, and to re-encode rasters through Pillow so any embedded
payloads (EXIF JS, polyglot HTML appended after image data) are dropped.

SVG is rejected outright. It's a markup language pretending to be an image
and the only safe way to host it is aggressive XML sanitization, which we
don't currently want to take on.
"""

import io
import warnings
from pathlib import PurePosixPath

from fastapi import HTTPException
from PIL import Image, UnidentifiedImageError

# Cap decoded image area at 25 MP to bound memory on decompression bombs.
# Pillow's default is ~89 MP which is more permissive than we need.
Image.MAX_IMAGE_PIXELS = 25_000_000
warnings.filterwarnings("error", category=Image.DecompressionBombWarning)

_RASTER_FORMATS = {
    "image/png":  ("PNG",  ".png"),
    "image/jpeg": ("JPEG", ".jpg"),
    "image/gif":  ("GIF",  ".gif"),
    "image/webp": ("WEBP", ".webp"),
}

_PDF_MAGIC = b"%PDF-"

_REJECTED_EXPLICIT = {
    "image/svg+xml", "image/svg",
    "text/html", "application/xhtml+xml",
    "application/javascript", "text/javascript",
    "application/xml", "text/xml",
}


def _sanitize_filename(name: str, canonical_ext: str) -> str:
    """Drop directory components, restrict characters, force canonical extension."""
    base = PurePosixPath(name or "upload").name
    stem = PurePosixPath(base).stem
    safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in stem)
    safe = safe.strip("._") or "upload"
    return safe + canonical_ext


def _reencode_raster(content: bytes, pillow_fmt: str) -> bytes:
    """Re-encode via Pillow to strip metadata and embedded payloads."""
    img = Image.open(io.BytesIO(content))
    out = io.BytesIO()
    if pillow_fmt == "JPEG":
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        img.save(out, format="JPEG", quality=90, optimize=True)
    elif pillow_fmt == "PNG":
        img.save(out, format="PNG", optimize=True)
    elif pillow_fmt == "GIF":
        animated = getattr(img, "is_animated", False)
        img.save(out, format="GIF", save_all=animated, optimize=True)
    elif pillow_fmt == "WEBP":
        animated = getattr(img, "is_animated", False)
        img.save(out, format="WEBP", quality=90, save_all=animated)
    return out.getvalue()


def validate_and_sanitize(content: bytes, claimed_mime: str,
                          filename: str) -> tuple[bytes, str, str]:
    """Validate uploaded bytes against the allowlist; re-encode rasters.

    Returns (sanitized_bytes, true_mime, safe_filename).
    Raises HTTPException(400) on rejection — caller can let it propagate.
    """
    if not content:
        raise HTTPException(status_code=400, detail="Empty file")

    claimed = (claimed_mime or "").lower().strip().split(";", 1)[0].strip()

    if claimed in _REJECTED_EXPLICIT:
        raise HTTPException(
            status_code=400,
            detail=f"File type {claimed!r} is not allowed. "
                   f"Use PNG, JPEG, GIF, WEBP, or PDF."
        )

    if claimed == "application/pdf":
        if not content.startswith(_PDF_MAGIC):
            raise HTTPException(status_code=400,
                                detail="File does not match PDF format")
        return content, "application/pdf", _sanitize_filename(filename, ".pdf")

    if claimed in _RASTER_FORMATS:
        pillow_fmt, ext = _RASTER_FORMATS[claimed]
        try:
            probe = Image.open(io.BytesIO(content))
            probe.verify()
        except (UnidentifiedImageError, OSError, Image.DecompressionBombWarning):
            raise HTTPException(status_code=400,
                                detail="File is not a valid image")

        # verify() leaves the image unusable; reopen for format inspection
        try:
            inspect = Image.open(io.BytesIO(content))
        except (UnidentifiedImageError, OSError):
            raise HTTPException(status_code=400,
                                detail="File is not a valid image")

        if inspect.format != pillow_fmt:
            raise HTTPException(
                status_code=400,
                detail=f"File content is {inspect.format}, does not match "
                       f"claimed type {claimed}"
            )

        try:
            sanitized = _reencode_raster(content, pillow_fmt)
        except (OSError, ValueError):
            raise HTTPException(status_code=400,
                                detail="Failed to process image")

        return sanitized, claimed, _sanitize_filename(filename, ext)

    raise HTTPException(
        status_code=400,
        detail=f"Unsupported file type: {claimed or 'unknown'}. "
               f"Use PNG, JPEG, GIF, WEBP, or PDF."
    )
