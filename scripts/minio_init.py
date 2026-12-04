#!/usr/bin/env python3
"""Create bronze and silver buckets in MinIO. Fail if MinIO is unreachable."""

from __future__ import annotations

import os
import sys
import time

from minio import Minio
from minio.error import S3Error


def require_env(name: str) -> str:
    value = os.environ.get(name)
    if value is None or not value.strip():
        raise SystemExit(f"{name} is required")
    return value.strip()


def main() -> int:
    endpoint = os.environ.get("MINIO_ENDPOINT", "minio:9000")
    access_key = require_env("MINIO_ROOT_USER")
    secret_key = require_env("MINIO_ROOT_PASSWORD")
    buckets = ("bronze", "silver")

    client = Minio(
        endpoint,
        access_key=access_key,
        secret_key=secret_key,
        secure=False,
    )

    for attempt in range(1, 61):
        try:
            client.list_buckets()
            break
        except Exception as exc:  # noqa: BLE001 - retry until ready
            if attempt == 60:
                print(f"MinIO did not become ready: {exc}", file=sys.stderr)
                return 1
            time.sleep(1)

    for bucket in buckets:
        try:
            if not client.bucket_exists(bucket):
                client.make_bucket(bucket)
                print(f"created bucket={bucket}")
            else:
                print(f"bucket exists={bucket}")
        except S3Error as exc:
            print(f"failed to ensure bucket={bucket}: {exc}", file=sys.stderr)
            return 1

    print("MinIO buckets bronze and silver are ready.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
