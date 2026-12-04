"""Load committed JSON Schema contracts and validate records."""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError


@dataclass(frozen=True)
class ContractViolation:
    """One failed validation against a contract."""

    dataset: str
    reason: str
    record: dict[str, Any]


class ContractValidator:
    """Validate dict records against committed JSON Schema files."""

    def __init__(self, schema_dir: Path) -> None:
        if not schema_dir.is_dir():
            raise FileNotFoundError(f"Contract schema directory not found: {schema_dir}")
        format_checker = Draft202012Validator.FORMAT_CHECKER
        if "date-time" not in format_checker.checkers:
            raise RuntimeError(
                "jsonschema date-time format checker is unavailable; "
                "install rfc3339-validator so ISO 8601 timestamps with offsets are enforced"
            )
        self._schema_dir = schema_dir
        self._format_checker = format_checker
        self._validators: dict[str, Draft202012Validator] = {}
        self._schemas: dict[str, dict[str, Any]] = {}

    def schema_path(self, dataset: str) -> Path:
        """Return the JSON Schema path for ``dataset``."""
        return self._schema_dir / f"{dataset}.json"

    def _schema(self, dataset: str) -> dict[str, Any]:
        if dataset not in self._schemas:
            path = self.schema_path(dataset)
            if not path.is_file():
                raise FileNotFoundError(f"Missing JSON Schema for dataset '{dataset}': {path}")
            with path.open(encoding="utf-8") as handle:
                schema = json.load(handle)
            if not isinstance(schema, dict):
                raise TypeError(f"JSON Schema for '{dataset}' must be an object")
            self._schemas[dataset] = schema
        return self._schemas[dataset]

    def _validator(self, dataset: str) -> Draft202012Validator:
        if dataset not in self._validators:
            schema = self._schema(dataset)
            self._validators[dataset] = Draft202012Validator(
                schema,
                format_checker=self._format_checker,
            )
        return self._validators[dataset]

    def validate_record(
        self,
        dataset: str,
        record: dict[str, Any],
    ) -> ContractViolation | None:
        """Return a violation when ``record`` fails the dataset contract."""
        validator = self._validator(dataset)
        errors = sorted(validator.iter_errors(record), key=lambda exc: list(exc.path))
        if not errors:
            return None
        first: ValidationError = errors[0]
        path = ".".join(str(part) for part in first.absolute_path) or "<root>"
        return ContractViolation(
            dataset=dataset,
            reason=f"{path}: {first.message}",
            record=record,
        )

    def partition(
        self,
        dataset: str,
        records: list[dict[str, Any]],
    ) -> tuple[list[dict[str, Any]], list[ContractViolation]]:
        """Split ``records`` into (valid, violations)."""
        valid: list[dict[str, Any]] = []
        violations: list[ContractViolation] = []
        for record in records:
            violation = self.validate_record(dataset, record)
            if violation is None:
                valid.append(record)
            else:
                violations.append(violation)
        return valid, violations

    def primary_key_paths(self, dataset: str) -> list[tuple[str, ...]]:
        """Return property paths marked ``primaryKey: true`` in the schema."""
        schema = self._schema(dataset)
        paths: list[tuple[str, ...]] = []
        self._collect_primary_keys(schema, (), paths)
        return paths

    def find_duplicates(
        self,
        dataset: str,
        records: list[dict[str, Any]],
    ) -> list[ContractViolation]:
        """Return a violation for every record whose primary key repeats in ``records``."""
        key_paths = self.primary_key_paths(dataset)
        if not key_paths:
            return []

        buckets: dict[tuple[Any, ...], list[int]] = defaultdict(list)
        for index, record in enumerate(records):
            key = tuple(_value_at_path(record, path) for path in key_paths)
            buckets[key].append(index)

        violations: list[ContractViolation] = []
        for key, indexes in buckets.items():
            if len(indexes) < 2:
                continue
            reason = f"duplicate primary key {list(key_paths)}={list(key)}"
            for index in indexes:
                violations.append(
                    ContractViolation(
                        dataset=dataset,
                        reason=reason,
                        record=records[index],
                    )
                )
        return violations

    def _collect_primary_keys(
        self,
        schema: dict[str, Any],
        prefix: tuple[str, ...],
        out: list[tuple[str, ...]],
    ) -> None:
        properties = schema.get("properties")
        if not isinstance(properties, dict):
            return
        for name, child in properties.items():
            if not isinstance(child, dict):
                continue
            path = (*prefix, str(name))
            if child.get("primaryKey") is True:
                out.append(path)
            self._collect_primary_keys(child, path, out)


def _value_at_path(record: dict[str, Any], path: tuple[str, ...]) -> Any:
    current: Any = record
    for part in path:
        if not isinstance(current, dict):
            return None
        current = current.get(part)
    return current
