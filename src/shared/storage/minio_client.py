"""MinIO / S3 client factory for bronze and silver."""

from __future__ import annotations

from urllib.parse import urlparse

from minio import Minio

from shared.config import StorageConfig


def build_minio_client(config: StorageConfig) -> Minio:
    """Create a MinIO client from storage config.

    Args:
        config: Validated storage settings (endpoint, credentials).

    Returns:
        A configured :class:`minio.Minio` client.
    """
    parsed = urlparse(config.endpoint_url)
    if not parsed.hostname:
        raise ValueError(f"Invalid storage endpoint_url: {config.endpoint_url}")
    port = parsed.port
    host = parsed.hostname if port is None else f"{parsed.hostname}:{port}"
    secure = parsed.scheme == "https"
    return Minio(
        host,
        access_key=config.access_key,
        secret_key=config.secret_key,
        secure=secure,
        region=config.region,
    )
