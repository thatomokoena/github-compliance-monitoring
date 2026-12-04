#!/usr/bin/env python3
"""Throwaway Phase 0 sample pull against home-assistant/core.

Captures unmodified GitHub API responses (plus headers) for every extract
endpoint, writes draft NDJSON bronze envelopes, and records selection notes.

This script is intentionally not part of the production pipeline. Delete or
ignore it after Phase 0 review locks the bronze format and contracts.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from github_compliance.api import GitHubClient, GitHubResponse  # noqa: E402
from github_compliance.config import load_pipeline_config  # noqa: E402
from shared.logging import configure_logging  # noqa: E402

OWNER = "home-assistant"
REPO = "core"
EVIDENCE_DIR = ROOT / "docs" / "evidence" / "sample_pull"
RUN_ID = "sample_pull__phase0"
BOT_LOGINS = {"dependabot[bot]", "dependabot-preview[bot]", "renovate[bot]", "github-actions[bot]"}


@dataclass
class SelectedPR:
    """A merged PR chosen for the sample pull."""

    number: int
    title: str
    author_login: str | None
    head_sha: str
    head_repo_full_name: str | None
    is_fork_head: bool
    is_bot_author: bool
    reasons: list[str] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)


def load_dotenv(path: Path) -> None:
    """Load KEY=VALUE pairs from ``path`` into ``os.environ`` if unset."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, _, value = stripped.partition("=")
        key = key.strip()
        value = value.strip().strip("'").strip('"')
        if key and key not in os.environ:
            os.environ[key] = value


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def interesting_headers(headers: dict[str, str]) -> dict[str, str]:
    keep: dict[str, str] = {}
    for key, value in headers.items():
        lower = key.lower()
        if lower == "link" or lower.startswith("x-ratelimit-") or lower == "retry-after":
            keep[key] = value
    return keep


def save_response(
    dataset: str,
    name: str,
    response: GitHubResponse,
) -> None:
    dataset_dir = EVIDENCE_DIR / dataset
    write_json(dataset_dir / f"{name}.json", response.body)
    write_json(dataset_dir / f"{name}.headers.json", interesting_headers(dict(response.headers)))


def append_ndjson(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def envelope(
    *,
    extracted_at: str,
    payload: Any,
    owner: str | None = None,
    repo: str | None = None,
    pr_number: int | None = None,
    head_sha: str | None = None,
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "run_id": RUN_ID,
        "extracted_at": extracted_at,
        "payload": payload,
    }
    if owner is not None:
        row["owner"] = owner
    if repo is not None:
        row["repo"] = repo
    if pr_number is not None:
        row["pr_number"] = pr_number
    if head_sha is not None:
        row["head_sha"] = head_sha
    return row


def is_bot_login(login: str | None) -> bool:
    if login is None:
        return False
    return login in BOT_LOGINS or login.endswith("[bot]")


def select_prs(
    client: GitHubClient,
    per_page: int,
) -> tuple[list[SelectedPR], list[GitHubResponse]]:
    """Scan recent closed PRs and pick fork-head, bot-author and high-check samples."""
    pages: list[GitHubResponse] = []
    fork_candidate: SelectedPR | None = None
    bot_candidate: SelectedPR | None = None
    high_checks_candidate: SelectedPR | None = None
    scanned = 0

    path = f"/repos/{OWNER}/{REPO}/pulls"
    params: dict[str, str | int] = {
        "state": "closed",
        "sort": "updated",
        "direction": "desc",
        "per_page": per_page,
    }
    for page in client.get_paginated_pages(path, params=params):
        pages.append(page)
        if not isinstance(page.body, list):
            break
        for raw in page.body:
            scanned += 1
            if not isinstance(raw, dict):
                continue
            if raw.get("merged_at") is None:
                continue
            user = raw.get("user") or {}
            login = user.get("login") if isinstance(user, dict) else None
            head = raw.get("head") or {}
            head_sha = head.get("sha") if isinstance(head, dict) else None
            head_repo = head.get("repo") if isinstance(head, dict) else None
            if not isinstance(head_sha, str):
                continue
            head_full_name = None
            if isinstance(head_repo, dict):
                head_full_name = head_repo.get("full_name")
            is_fork = bool(
                head_full_name is not None and head_full_name != f"{OWNER}/{REPO}"
            )
            bot = is_bot_login(login if isinstance(login, str) else None)
            selected = SelectedPR(
                number=int(raw["number"]),
                title=str(raw.get("title") or ""),
                author_login=login if isinstance(login, str) else None,
                head_sha=head_sha,
                head_repo_full_name=head_full_name if isinstance(head_full_name, str) else None,
                is_fork_head=is_fork,
                is_bot_author=bot,
                raw=raw,
            )
            if is_fork and fork_candidate is None:
                selected.reasons.append("fork head (head.repo.full_name differs from base)")
                fork_candidate = selected
            if bot and bot_candidate is None:
                selected.reasons.append(f"bot author ({login})")
                bot_candidate = selected
            if high_checks_candidate is None:
                # Probe every Nth merged PR (and all bots) so we stay inside budget
                # while still finding a PR with >30 check runs.
                should_probe = bot or scanned % 5 == 0
                if should_probe:
                    check_page = client.get(
                        f"/repos/{OWNER}/{REPO}/commits/{head_sha}/check-runs",
                        params={"filter": "latest", "per_page": per_page},
                    )
                    total = 0
                    if isinstance(check_page.body, dict):
                        total_raw = check_page.body.get("total_count")
                        if isinstance(total_raw, int):
                            total = total_raw
                    if total > 30:
                        selected.reasons.append(f"check_runs total_count={total} (>30)")
                        high_checks_candidate = selected
                        save_response(
                            "check_runs",
                            f"pr_{selected.number}_probe_page1",
                            check_page,
                        )

            chosen = [c for c in (fork_candidate, bot_candidate, high_checks_candidate) if c]
            unique: dict[int, SelectedPR] = {}
            for item in chosen:
                if item.number not in unique:
                    unique[item.number] = item
                else:
                    unique[item.number].reasons.extend(
                        r for r in item.reasons if r not in unique[item.number].reasons
                    )
                    unique[item.number].is_fork_head = (
                        unique[item.number].is_fork_head or item.is_fork_head
                    )
                    unique[item.number].is_bot_author = (
                        unique[item.number].is_bot_author or item.is_bot_author
                    )
            if (
                fork_candidate is not None
                and bot_candidate is not None
                and high_checks_candidate is not None
            ):
                return list(unique.values()), pages
            if scanned >= 200:
                break
        if scanned >= 200:
            break

    chosen_map: dict[int, SelectedPR] = {}
    for item in (fork_candidate, bot_candidate, high_checks_candidate):
        if item is None:
            continue
        if item.number not in chosen_map:
            chosen_map[item.number] = item
        else:
            chosen_map[item.number].reasons.extend(
                r for r in item.reasons if r not in chosen_map[item.number].reasons
            )
    if not chosen_map:
        raise RuntimeError("Could not find any merged PRs for the sample pull")
    return list(chosen_map.values()), pages


def pull_child_endpoints(
    client: GitHubClient,
    selected: list[SelectedPR],
    per_page: int,
    extracted_at: str,
) -> dict[str, list[dict[str, Any]]]:
    """Fetch reviews, commits, statuses and check runs for each selected PR."""
    envelopes: dict[str, list[dict[str, Any]]] = {
        "reviews": [],
        "pull_request_commits": [],
        "commit_statuses": [],
        "check_runs": [],
    }

    for pr in selected:
        # reviews (array pages)
        review_pages = list(
            client.get_paginated_pages(
                f"/repos/{OWNER}/{REPO}/pulls/{pr.number}/reviews",
                params={"per_page": per_page},
            )
        )
        for index, page in enumerate(review_pages, start=1):
            save_response("reviews", f"pr_{pr.number}_page{index}", page)
            if isinstance(page.body, list):
                for item in page.body:
                    envelopes["reviews"].append(
                        envelope(
                            extracted_at=extracted_at,
                            owner=OWNER,
                            repo=REPO,
                            pr_number=pr.number,
                            payload=item,
                        )
                    )

        # commits (array pages)
        commit_pages = list(
            client.get_paginated_pages(
                f"/repos/{OWNER}/{REPO}/pulls/{pr.number}/commits",
                params={"per_page": per_page},
            )
        )
        for index, page in enumerate(commit_pages, start=1):
            save_response("pull_request_commits", f"pr_{pr.number}_page{index}", page)
            if isinstance(page.body, list):
                for item in page.body:
                    envelopes["pull_request_commits"].append(
                        envelope(
                            extracted_at=extracted_at,
                            owner=OWNER,
                            repo=REPO,
                            pr_number=pr.number,
                            payload=item,
                        )
                    )

        # combined status (wrapper pages)
        status_pages = list(
            client.get_paginated_pages(
                f"/repos/{OWNER}/{REPO}/commits/{pr.head_sha}/status",
                params={"per_page": per_page},
            )
        )
        for index, page in enumerate(status_pages, start=1):
            save_response("commit_statuses", f"pr_{pr.number}_page{index}", page)
            envelopes["commit_statuses"].append(
                envelope(
                    extracted_at=extracted_at,
                    owner=OWNER,
                    repo=REPO,
                    pr_number=pr.number,
                    head_sha=pr.head_sha,
                    payload=page.body,
                )
            )

        # check runs (wrapper pages)
        check_pages = list(
            client.get_paginated_pages(
                f"/repos/{OWNER}/{REPO}/commits/{pr.head_sha}/check-runs",
                params={"filter": "latest", "per_page": per_page},
            )
        )
        for index, page in enumerate(check_pages, start=1):
            save_response("check_runs", f"pr_{pr.number}_page{index}", page)
            envelopes["check_runs"].append(
                envelope(
                    extracted_at=extracted_at,
                    owner=OWNER,
                    repo=REPO,
                    pr_number=pr.number,
                    head_sha=pr.head_sha,
                    payload=page.body,
                )
            )

    return envelopes


def main() -> int:
    configure_logging()
    load_dotenv(ROOT / ".env")
    config = load_pipeline_config(
        ROOT / "src" / "github_compliance" / "config" / "pipeline.yaml"
    )
    extracted_at = datetime.now(tz=UTC).isoformat()
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)

    with GitHubClient(config.github) as client:
        # repositories
        repo_pages = list(
            client.get_paginated_pages(
                f"/orgs/{OWNER}/repos",
                params={"type": "sources", "per_page": config.github.per_page},
            )
        )
        # Keep the first page fully; also keep page count metadata
        for index, page in enumerate(repo_pages[:2], start=1):
            save_response("repositories", f"page{index}", page)
        repo_envelopes = []
        for page in repo_pages:
            if isinstance(page.body, list):
                for item in page.body:
                    repo_envelopes.append(
                        envelope(extracted_at=extracted_at, owner=OWNER, payload=item)
                    )
        append_ndjson(EVIDENCE_DIR / "repositories" / "draft.ndjson", repo_envelopes)

        selected, pr_pages = select_prs(client, config.github.per_page)
        for index, page in enumerate(pr_pages[:2], start=1):
            save_response("pull_requests", f"page{index}", page)

        pr_envelopes = [
            envelope(
                extracted_at=extracted_at,
                owner=OWNER,
                repo=REPO,
                pr_number=pr.number,
                head_sha=pr.head_sha,
                payload=pr.raw,
            )
            for pr in selected
        ]
        append_ndjson(EVIDENCE_DIR / "pull_requests" / "draft.ndjson", pr_envelopes)

        child_envelopes = pull_child_endpoints(
            client, selected, config.github.per_page, extracted_at
        )
        for dataset, rows in child_envelopes.items():
            append_ndjson(EVIDENCE_DIR / dataset / "draft.ndjson", rows)

        selection_notes = {
            "run_id": RUN_ID,
            "extracted_at": extracted_at,
            "owner": OWNER,
            "repo": REPO,
            "api_calls": client.request_count,
            "selected_prs": [
                {
                    "number": pr.number,
                    "title": pr.title,
                    "author_login": pr.author_login,
                    "head_sha": pr.head_sha,
                    "head_repo_full_name": pr.head_repo_full_name,
                    "is_fork_head": pr.is_fork_head,
                    "is_bot_author": pr.is_bot_author,
                    "reasons": pr.reasons,
                    "html_url": f"https://github.com/{OWNER}/{REPO}/pull/{pr.number}",
                }
                for pr in selected
            ],
        }
        write_json(EVIDENCE_DIR / "SELECTION.md.json", selection_notes)
        # Human-readable selection notes
        lines = [
            "# Sample pull selection",
            "",
            f"- run_id: `{RUN_ID}`",
            f"- extracted_at: `{extracted_at}`",
            f"- api_calls: `{client.request_count}`",
            "",
            "## Selected PRs",
            "",
        ]
        for pr in selected:
            lines.append(f"### #{pr.number} — {pr.title}")
            lines.append("")
            lines.append(f"- author: `{pr.author_login}`")
            lines.append(f"- head_sha: `{pr.head_sha}`")
            lines.append(f"- head_repo: `{pr.head_repo_full_name}`")
            lines.append(f"- fork_head: `{pr.is_fork_head}`")
            lines.append(f"- bot_author: `{pr.is_bot_author}`")
            lines.append(f"- reasons: {', '.join(pr.reasons)}")
            lines.append(f"- url: https://github.com/{OWNER}/{REPO}/pull/{pr.number}")
            lines.append("")
        (EVIDENCE_DIR / "SELECTION.md").write_text("\n".join(lines), encoding="utf-8")

        rate = None
        if pr_pages:
            rate = pr_pages[-1].rate_limit
        summary = {
            "api_calls": client.request_count,
            "selected_pr_numbers": [pr.number for pr in selected],
            "rate_limit_remaining": rate.remaining if rate else None,
            "rate_limit_limit": rate.limit if rate else None,
            "rate_limit_resource": rate.resource if rate else None,
        }
        write_json(EVIDENCE_DIR / "RUN_SUMMARY.json", summary)
        print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
