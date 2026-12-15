"""
Utilities for compressing uploaded images (Pillow) and transparently gzipping
stored media/text payloads when smaller.
"""

from __future__ import annotations

import gzip
import io
from typing import Optional, Tuple

from PIL import Image, ImageOps

GZIP_MAGIC = b"\x1f\x8b"


def is_gzipped(data: bytes | bytearray | memoryview | None) -> bool:
    if not data:
        return False
    head = bytes(data[:2]) if isinstance(data, memoryview) else data[:2]
    return head == GZIP_MAGIC


def optimize_image_bytes(
    raw_bytes: bytes,
    content_type: Optional[str] = None,
    max_dimension: int = 1280,
    quality: int = 78,
) -> Tuple[bytes, str]:
    """
    Downscale oversized images and re-encode with compression while preserving
    orientation and transparency. Returns (best_bytes, effective_content_type).
    Falls back to (raw_bytes, content_type) if input is not an image or if the
    compressed result isn't smaller.
    """
    if not raw_bytes:
        return raw_bytes, content_type or "application/octet-stream"

    ct = (content_type or "").lower()
    if ct == "image/svg+xml" or (ct and not ct.startswith("image/")):
        return raw_bytes, content_type or "application/octet-stream"

    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            img_format = (img.format or "").upper()
            img = ImageOps.exif_transpose(img)

            # Skip animated GIFs/WebPs to avoid dropping frames
            if getattr(img, "is_animated", False):
                return raw_bytes, content_type or f"image/{img_format.lower() or 'gif'}"

            if max(img.size) > max_dimension:
                img.thumbnail((max_dimension, max_dimension), Image.Resampling.LANCZOS)

            has_alpha = img.mode in ("RGBA", "LA") or (
                img.mode == "P" and "transparency" in img.info
            )

            out = io.BytesIO()
            if has_alpha:
                if img.mode not in ("RGBA", "LA"):
                    img = img.convert("RGBA")
                img.save(out, format="WEBP", quality=quality, method=4)
                new_ct = "image/webp"
            else:
                if img.mode != "RGB":
                    img = img.convert("RGB")
                img.save(out, format="JPEG", quality=quality, optimize=True, progressive=True)
                new_ct = "image/jpeg"

            compressed = out.getvalue()
            if compressed and len(compressed) < len(raw_bytes):
                return compressed, new_ct
    except Exception:
        pass

    return raw_bytes, content_type or "application/octet-stream"


def compress_for_storage(
    raw_bytes: bytes,
    content_type: Optional[str] = None,
    max_dimension: int = 1280,
    quality: int = 78,
) -> Tuple[bytes, str]:
    """
    Optimize images via Pillow, and gzip the resulting payload if gzip makes it
    smaller (e.g. SVGs, BMPs, PDFs, or uncompressed images).
    """
    if not raw_bytes:
        return raw_bytes, content_type or "application/octet-stream"

    if is_gzipped(raw_bytes):
        return raw_bytes, content_type or "application/octet-stream"

    optimized, eff_ct = optimize_image_bytes(
        raw_bytes,
        content_type=content_type,
        max_dimension=max_dimension,
        quality=quality,
    )

    try:
        gz = gzip.compress(optimized, compresslevel=6)
        if len(gz) < len(optimized):
            return gz, eff_ct
    except Exception:
        pass

    return optimized, eff_ct


def gunzip_bytes(data: bytes) -> bytes:
    """Decompress gzipped payload if it starts with the gzip magic header."""
    if is_gzipped(data):
        return gzip.decompress(data)
    return data
