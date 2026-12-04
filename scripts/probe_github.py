#!/usr/bin/env python3
"""Quick GitHub + MinIO probe from inside an Airflow container."""

from __future__ import annotations

import os
import time
from pathlib import Path

import httpx
from minio import Minio


def main() -> None:
    token = os.environ["GITHUB_TOKEN"]
    print("token_len", len(token))
    t0 = time.time()
    with httpx.Client(timeout=30.0, follow_redirects=True) as client:
        response = client.get(
            "https://api.github.com/orgs/home-assistant/repos",
            params={"type": "sources", "per_page": 5},
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2026-03-10",
                "User-Agent": "probe",
            },
        )
        print(
            "github",
            response.status_code,
            "n",
            len(response.json()),
            "remaining",
            response.headers.get("x-ratelimit-remaining"),
            "secs",
            round(time.time() - t0, 2),
        )

    endpoint = os.environ.get("MINIO_ENDPOINT", "minio:9000")
    client_m = Minio(
        endpoint,
        access_key=os.environ["MINIO_ROOT_USER"],
        secret_key=os.environ["MINIO_ROOT_PASSWORD"],
        secure=False,
    )
    print("buckets", [b.name for b in client_m.list_buckets()])
    print("config", Path(os.environ["PIPELINE_CONFIG_PATH"]).is_file())


if __name__ == "__main__":
    main()
