#!/usr/bin/env python3
"""Post-process exported JSON Schema with rules datacontract export cannot emit.

datacontract export covers types/required/primaryKey metadata. Business
consistency for silver_pr_compliance (is_compliant iff both flags, count floors)
is layered here so ``make contracts`` / ``make contracts-check`` stay aligned.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

SILVER_PR_COMPLIANCE_ALLOF: list[dict[str, Any]] = [
    {
        "if": {"properties": {"is_compliant": {"const": True}}, "required": ["is_compliant"]},
        "then": {
            "properties": {
                "code_review_passed": {"const": True},
                "status_checks_passed": {"const": True},
            },
            "required": ["code_review_passed", "status_checks_passed"],
        },
    },
    {
        "if": {"properties": {"is_compliant": {"const": False}}, "required": ["is_compliant"]},
        "then": {
            "anyOf": [
                {"properties": {"code_review_passed": {"const": False}}},
                {"properties": {"status_checks_passed": {"const": False}}},
            ]
        },
    },
    {
        "if": {
            "properties": {"code_review_passed": {"const": True}},
            "required": ["code_review_passed"],
        },
        "then": {
            "properties": {"approved_review_count": {"type": "integer", "minimum": 1}},
            "required": ["approved_review_count"],
        },
    },
]


def patch_silver_pr_compliance(schema: dict[str, Any]) -> dict[str, Any]:
    """Return schema with count floors and compliance consistency rules."""
    properties = schema.setdefault("properties", {})
    for name in ("approved_review_count", "commit_count"):
        prop = properties.setdefault(name, {"type": "integer"})
        if isinstance(prop, dict):
            prop["type"] = "integer"
            prop["minimum"] = 0

    required = list(schema.get("required") or [])
    for name in ("pr_title", "author"):
        if name not in required:
            required.append(name)
        prop = properties.setdefault(name, {"type": "string"})
        if isinstance(prop, dict):
            # Gold NOT NULL: empty string allowed, null not.
            prop["type"] = "string"
            prop.pop("enum", None)
            if prop.get("type") == ["string", "null"]:
                prop["type"] = "string"
    schema["required"] = required

    # Replace prior business-rule allOf entries while keeping any unrelated allOf.
    existing = schema.get("allOf")
    kept: list[Any] = []
    if isinstance(existing, list):
        for item in existing:
            if not isinstance(item, dict):
                kept.append(item)
                continue
            # Drop previous consistency patches (identified by is_compliant if/then).
            if_block = item.get("if")
            if isinstance(if_block, dict):
                props = if_block.get("properties")
                if isinstance(props, dict) and (
                    "is_compliant" in props or "code_review_passed" in props
                ):
                    continue
            kept.append(item)
    schema["allOf"] = kept + SILVER_PR_COMPLIANCE_ALLOF
    return schema


PATCHERS = {
    "silver_pr_compliance": patch_silver_pr_compliance,
}


def patch_directory(schema_dir: Path) -> None:
    for name, patcher in PATCHERS.items():
        path = schema_dir / f"{name}.json"
        if not path.is_file():
            raise FileNotFoundError(f"Missing schema to patch: {path}")
        schema = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(schema, dict):
            raise TypeError(f"Schema root must be an object: {path}")
        patched = patcher(schema)
        path.write_text(json.dumps(patched, indent=2) + "\n", encoding="utf-8")
        print(f"Patched {path}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "schema_dir",
        type=Path,
        nargs="?",
        default=Path("src/github_compliance/contracts/jsonschema"),
    )
    args = parser.parse_args()
    patch_directory(args.schema_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
