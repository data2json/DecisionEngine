"""Content-addressed image ingestion and disk cache (no local paths allowed)."""

from __future__ import annotations

import base64
import hashlib
import io
import os
from dataclasses import dataclass
from pathlib import Path

import httpx
from PIL import Image, UnidentifiedImageError
from sqlmodel import Session

from decision_engine.db.models import MediaAsset
from decision_engine.errors import MediaError

DEFAULT_MAX_IMAGE_BYTES = 10 * 1024 * 1024  # 10 MiB
DEFAULT_FETCH_TIMEOUT_S = 15.0


@dataclass(frozen=True)
class StoredImage:
    sha256: str
    content_type: str
    byte_size: int
    width: int
    height: int
    cache_path: Path
    source_uri: str | None = None

    def open_rgb(self) -> Image.Image:
        with Image.open(self.cache_path) as img:
            return img.convert("RGB")


class ContentAddressedMediaStore:
    """Fetches/decodes remote or base64/uploaded images, keyed by SHA-256."""

    def __init__(
        self,
        cache_dir: str | Path | None = None,
        *,
        max_bytes: int = DEFAULT_MAX_IMAGE_BYTES,
        timeout_seconds: float = DEFAULT_FETCH_TIMEOUT_S,
        http_client: httpx.Client | None = None,
    ) -> None:
        resolved = cache_dir or os.environ.get("MEDIA_CACHE_DIR", ".media_cache")
        self.cache_dir = Path(resolved).resolve()
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.max_bytes = max_bytes
        self.timeout_seconds = timeout_seconds
        self._client = http_client

    def _cache_path_for(self, digest: str) -> Path:
        subdir = self.cache_dir / digest[:2]
        subdir.mkdir(parents=True, exist_ok=True)
        return subdir / digest

    def store_bytes(
        self,
        raw: bytes,
        *,
        source_uri: str | None = None,
        session: Session | None = None,
    ) -> StoredImage:
        if not raw:
            raise MediaError("Image payload is empty")
        if len(raw) > self.max_bytes:
            raise MediaError(f"Image exceeds max size of {self.max_bytes} bytes")

        try:
            with Image.open(io.BytesIO(raw)) as img:
                img.verify()
            with Image.open(io.BytesIO(raw)) as img:
                width, height = img.size
                fmt = (img.format or "PNG").lower()
        except (UnidentifiedImageError, OSError, ValueError) as exc:
            raise MediaError(f"Invalid or unsupported image bytes: {exc}") from exc

        content_type = f"image/{fmt}"
        digest = hashlib.sha256(raw).hexdigest()
        cache_path = self._cache_path_for(digest)
        if not cache_path.exists():
            tmp_path = cache_path.with_suffix(".tmp")
            tmp_path.write_bytes(raw)
            tmp_path.replace(cache_path)

        stored = StoredImage(
            sha256=digest,
            content_type=content_type,
            byte_size=len(raw),
            width=width,
            height=height,
            cache_path=cache_path,
            source_uri=source_uri,
        )

        if session is not None and session.get(MediaAsset, digest) is None:
            asset = MediaAsset(
                sha256=digest,
                source_uri=source_uri,
                content_type=content_type,
                byte_size=len(raw),
                width=width,
                height=height,
                cache_path=str(cache_path),
            )
            session.add(asset)
            session.commit()

        return stored

    def ingest_uri(self, uri: str, *, session: Session | None = None) -> StoredImage:
        """Ingest an http(s):// URL or data:image/...;base64,... URI. Rejects local paths."""
        if not isinstance(uri, str) or not uri.strip():
            raise MediaError("Image URI must be a non-empty string")
        if uri.startswith("data:image/"):
            return self._ingest_data_uri(uri, session=session)
        if uri.startswith(("http://", "https://")):
            return self._ingest_http_uri(uri, session=session)
        raise MediaError(
            "Only http(s):// URLs and data:image/ URIs are allowed; local paths are forbidden"
        )

    def _ingest_data_uri(self, uri: str, *, session: Session | None = None) -> StoredImage:
        header, sep, payload = uri.partition(",")
        if not sep or ";base64" not in header.lower():
            raise MediaError("data:image/ URI must be base64-encoded")
        try:
            raw = base64.b64decode(payload, validate=True)
        except Exception as exc:
            raise MediaError(f"Invalid base64 image payload: {exc}") from exc
        return self.store_bytes(raw, source_uri=None, session=session)

    def _ingest_http_uri(self, url: str, *, session: Session | None = None) -> StoredImage:
        client = self._client or httpx.Client(
            timeout=self.timeout_seconds,
            follow_redirects=False,
        )
        owns_client = self._client is None
        try:
            chunks: list[bytes] = []
            total = 0
            with client.stream("GET", url) as resp:
                if resp.status_code != 200:
                    raise MediaError(f"Failed to fetch image URI (HTTP {resp.status_code})")
                for chunk in resp.iter_bytes():
                    total += len(chunk)
                    if total > self.max_bytes:
                        raise MediaError(f"Remote image exceeds max size of {self.max_bytes} bytes")
                    chunks.append(chunk)
            return self.store_bytes(b"".join(chunks), source_uri=url, session=session)
        except MediaError:
            raise
        except httpx.HTTPError as exc:
            raise MediaError(f"Failed to fetch remote image: {exc}") from exc
        finally:
            if owns_client:
                client.close()
