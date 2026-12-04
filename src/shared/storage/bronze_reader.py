"""Read bronze NDJSON from MinIO and attach ``file_location``."""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import urlparse

from minio import Minio


class BronzeReader:
    """The only supported way to read bronze NDJSON envelopes.

    Adds ``file_location`` (``s3://<bucket>/<key>``) to every record because
    Pandas has no Spark-style ``input_file_name()``.
    """

    def __init__(self, client: Minio, *, bucket: str) -> None:
        self._client = client
        self._bucket = bucket

    def read_uri(self, s3_uri: str) -> list[dict[str, Any]]:
        """Read one bronze object and return envelope dicts with ``file_location``."""
        bucket, key = _parse_s3_uri(s3_uri)
        if bucket != self._bucket:
            raise ValueError(
                f"BronzeReader bucket is '{self._bucket}' but URI bucket is '{bucket}'"
            )
        return self._read_object(key, file_location=s3_uri)

    def read_object_key(self, object_key: str) -> list[dict[str, Any]]:
        """Read ``object_key`` from the configured bronze bucket."""
        location = f"s3://{self._bucket}/{object_key}"
        return self._read_object(object_key, file_location=location)

    def _read_object(self, object_key: str, *, file_location: str) -> list[dict[str, Any]]:
        response = self._client.get_object(self._bucket, object_key)
        try:
            body = response.read().decode("utf-8")
        finally:
            response.close()
            response.release_conn()

        records: list[dict[str, Any]] = []
        for line in body.splitlines():
            text = line.strip()
            if not text:
                continue
            record = json.loads(text)
            if not isinstance(record, dict):
                raise TypeError(f"Bronze line in {file_location} is not a JSON object")
            enriched = dict(record)
            enriched["file_location"] = file_location
            records.append(enriched)
        return records


def _parse_s3_uri(uri: str) -> tuple[str, str]:
    parsed = urlparse(uri)
    if parsed.scheme != "s3" or not parsed.netloc or not parsed.path:
        raise ValueError(f"Expected s3://bucket/key URI, got: {uri}")
    key = parsed.path.lstrip("/")
    if not key:
        raise ValueError(f"Expected s3://bucket/key URI, got: {uri}")
    return parsed.netloc, key
