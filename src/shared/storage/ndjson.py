"""NDJSON bronze writer that streams lines to a temp file, then uploads to MinIO."""

from __future__ import annotations

import contextlib
import json
import tempfile
import threading
from collections.abc import Mapping
from datetime import date, datetime
from pathlib import Path
from typing import IO, Any

from minio import Minio

from shared.storage.paths import bronze_object_key


class NdjsonBronzeWriter:
    """Write one bronze NDJSON object per dataset/run/partition.

    Lines are appended to a local temp file as records arrive (flat memory), then
    uploaded to MinIO on :meth:`finalize`. A re-run of the same ``run_id``
    overwrites the same object key.
    """

    def __init__(
        self,
        client: Minio,
        *,
        bucket: str,
        dataset: str,
        partition_date: date | datetime,
        run_id: str,
    ) -> None:
        self._client = client
        self._bucket = bucket
        self._dataset = dataset
        self._object_key = bronze_object_key(
            dataset=dataset,
            partition_date=partition_date,
            run_id=run_id,
        )
        # NamedTemporaryFile is closed explicitly in finalize/abort.
        self._tmp: IO[str] = tempfile.NamedTemporaryFile(  # noqa: SIM115
            mode="w",
            encoding="utf-8",
            suffix=".ndjson",
            delete=False,
        )
        self._path = Path(self._tmp.name)
        self._line_count = 0
        self._finalized = False
        self._write_lock = threading.Lock()

    @property
    def object_key(self) -> str:
        """Object key within the bronze bucket."""
        return self._object_key

    @property
    def s3_uri(self) -> str:
        """``s3://<bucket>/<object_key>`` URI for the bronze file."""
        return f"s3://{self._bucket}/{self._object_key}"

    @property
    def line_count(self) -> int:
        """Number of NDJSON lines written so far."""
        return self._line_count

    def write_envelope(self, envelope: Mapping[str, Any]) -> None:
        """Append one envelope object as a single NDJSON line (thread-safe)."""
        with self._write_lock:
            if self._finalized:
                raise RuntimeError(f"Writer for {self._object_key} is already finalized")
            self._tmp.write(json.dumps(envelope, ensure_ascii=False, default=str))
            self._tmp.write("\n")
            self._line_count += 1

    def finalize(self) -> str:
        """Flush, upload to MinIO (overwrite), and return the s3 URI."""
        if self._finalized:
            return self.s3_uri
        self._tmp.flush()
        self._tmp.close()
        self._client.fput_object(
            self._bucket,
            self._object_key,
            str(self._path),
            content_type="application/x-ndjson",
        )
        self._path.unlink(missing_ok=True)
        self._finalized = True
        return self.s3_uri

    def abort(self) -> None:
        """Discard the temp file without uploading."""
        if self._finalized:
            return
        with contextlib.suppress(Exception):
            self._tmp.close()
        self._path.unlink(missing_ok=True)
        self._finalized = True
