#!/usr/bin/env python3
"""Phase A proof: required checks are readable without Administration permission.

Writes raw JSON and a summary under docs/evidence/required_checks/ (gitignored).
"""

from __future__ import annotations

import json
import os
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

ORG = "home-assistant"
OUT = Path("docs/evidence/required_checks")
PASSING_CONCLUSIONS = frozenset({"success", "skipped", "neutral", "SUCCESS", "SKIPPED", "NEUTRAL"})
API_VERSION = "2026-03-10"

# Repos covering ruleset-only, classic-only, and both.
FOCUS_REPOS = (
    ("core", "dev"),
    ("frontend", "dev"),
    ("supervisor", "main"),
    ("brands", "master"),  # classic-only
    ("home-assistant.io", "current"),
)


def _client(token: str) -> httpx.Client:
    return httpx.Client(
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": API_VERSION,
            "User-Agent": "probe-required-checks",
        },
        timeout=60.0,
        follow_redirects=True,
    )


def _save(name: str, payload: Any) -> None:
    path = OUT / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, default=str) + "\n", encoding="utf-8")


def _classic_contexts(branch_body: dict[str, Any]) -> list[str]:
    protection = branch_body.get("protection") or {}
    rsc = protection.get("required_status_checks") or {}
    names: set[str] = set()
    for ctx in rsc.get("contexts") or []:
        if isinstance(ctx, str) and ctx:
            names.add(ctx)
    for check in rsc.get("checks") or []:
        if isinstance(check, dict):
            ctx = check.get("context")
            if isinstance(ctx, str) and ctx:
                names.add(ctx)
    return sorted(names)


def _ruleset_contexts(rules: list[dict[str, Any]]) -> list[str]:
    names: set[str] = set()
    for rule in rules:
        if rule.get("type") != "required_status_checks":
            continue
        params = rule.get("parameters") or {}
        for item in params.get("required_status_checks") or []:
            if isinstance(item, dict):
                ctx = item.get("context")
                if isinstance(ctx, str) and ctx:
                    names.add(ctx)
    return sorted(names)


def _source_label(ruleset: list[str], classic: list[str]) -> str:
    if ruleset and classic:
        return "both"
    if ruleset:
        return "ruleset"
    if classic:
        return "classic"
    return "none"


def _old_rule_passed(check_runs: list[dict[str, Any]], statuses: list[dict[str, Any]]) -> bool:
    if not check_runs and not statuses:
        return False
    latest: dict[str, dict[str, Any]] = {}
    for run in sorted(check_runs, key=lambda item: int(item.get("id") or 0)):
        name = run.get("name")
        if isinstance(name, str) and name:
            latest[name] = run
    for run in latest.values():
        if run.get("status") != "completed":
            return False
        if run.get("conclusion") not in {"success", "skipped", "neutral"}:
            return False
    return all(status.get("state") == "success" for status in statuses)


def _new_rule_passed(
    *,
    required: set[str],
    check_runs: list[dict[str, Any]],
    statuses: list[dict[str, Any]],
) -> bool:
    if not required:
        return True
    latest: dict[str, dict[str, Any]] = {}
    for run in sorted(check_runs, key=lambda item: int(item.get("id") or 0)):
        name = run.get("name")
        if isinstance(name, str) and name:
            latest[name] = run
    status_by_ctx: dict[str, dict[str, Any]] = {}
    for status in statuses:
        ctx = status.get("context")
        if isinstance(ctx, str) and ctx:
            status_by_ctx[ctx] = status
    for name in required:
        run = latest.get(name)
        status = status_by_ctx.get(name)
        if run is not None:
            if run.get("status") != "completed":
                return False
            if run.get("conclusion") not in {"success", "skipped", "neutral"}:
                return False
            continue
        if status is not None:
            if status.get("state") != "success":
                return False
            continue
        return False  # required check missing
    return True


def prove_admin_403(client: httpx.Client) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for repo, branch in FOCUS_REPOS[:3]:
        for label, path in (
            ("protection", f"/repos/{ORG}/{repo}/branches/{branch}/protection"),
            (
                "required_status_checks",
                f"/repos/{ORG}/{repo}/branches/{branch}/protection/required_status_checks",
            ),
        ):
            response = client.get(f"https://api.github.com{path}")
            body: Any
            try:
                body = response.json()
            except Exception:
                body = response.text
            row = {
                "repo": repo,
                "branch": branch,
                "endpoint": label,
                "status_code": response.status_code,
                "body": body,
            }
            rows.append(row)
            _save(f"admin_403/{repo}_{branch}_{label}.json", row)
    return rows


def collect_branch_required(
    client: httpx.Client,
    *,
    repo: str,
    branch: str,
) -> dict[str, Any]:
    rules_resp = client.get(f"https://api.github.com/repos/{ORG}/{repo}/rules/branches/{branch}")
    branch_resp = client.get(f"https://api.github.com/repos/{ORG}/{repo}/branches/{branch}")
    rules = rules_resp.json() if rules_resp.status_code == 200 else []
    branch_body = branch_resp.json() if branch_resp.status_code == 200 else {}
    if not isinstance(rules, list):
        rules = []
    if not isinstance(branch_body, dict):
        branch_body = {}
    ruleset = _ruleset_contexts(rules)
    classic = _classic_contexts(branch_body)
    union = sorted(set(ruleset) | set(classic))
    row = {
        "organization": ORG,
        "repository": repo,
        "base_ref": branch,
        "rules_http": rules_resp.status_code,
        "branch_http": branch_resp.status_code,
        "ruleset_contexts": ruleset,
        "classic_contexts": classic,
        "required_contexts": union,
        "source": _source_label(ruleset, classic),
        "rules_payload": rules,
        "branch_protection": branch_body.get("protection"),
    }
    _save(f"branches/{repo}__{branch}.json", row)
    return row


def list_recent_merged_prs(
    client: httpx.Client,
    *,
    repo: str,
    base: str,
    limit: int,
) -> list[dict[str, Any]]:
    response = client.get(
        f"https://api.github.com/repos/{ORG}/{repo}/pulls",
        params={
            "state": "closed",
            "base": base,
            "sort": "updated",
            "direction": "desc",
            "per_page": 50,
        },
    )
    response.raise_for_status()
    body = response.json()
    assert isinstance(body, list)
    selected: list[dict[str, Any]] = []
    for item in body:
        if item.get("merged_at") in (None, ""):
            continue
        selected.append(item)
        if len(selected) >= limit:
            break
    return selected


def fetch_head_checks(
    client: httpx.Client,
    *,
    repo: str,
    head_sha: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    checks: list[dict[str, Any]] = []
    page = 1
    while True:
        response = client.get(
            f"https://api.github.com/repos/{ORG}/{repo}/commits/{head_sha}/check-runs",
            params={"filter": "latest", "per_page": 100, "page": page},
        )
        response.raise_for_status()
        body = response.json()
        batch = body.get("check_runs") if isinstance(body, dict) else None
        if not isinstance(batch, list) or not batch:
            break
        checks.extend(batch)
        if len(batch) < 100:
            break
        page += 1

    statuses: list[dict[str, Any]] = []
    page = 1
    while True:
        response = client.get(
            f"https://api.github.com/repos/{ORG}/{repo}/commits/{head_sha}/status",
            params={"per_page": 100, "page": page},
        )
        response.raise_for_status()
        body = response.json()
        batch = body.get("statuses") if isinstance(body, dict) else None
        if not isinstance(batch, list) or not batch:
            break
        statuses.extend(batch)
        if len(batch) < 100:
            break
        page += 1
    return checks, statuses


def graphql_required(
    gql: httpx.Client,
    *,
    node_id: str,
) -> tuple[list[str], int | None, str | None]:
    query = """
    query($id: ID!, $pid: ID!) {
      node(id: $id) {
        ... on PullRequest {
          number
          commits(last: 1) {
            nodes {
              commit {
                statusCheckRollup {
                  state
                  contexts(first: 100) {
                    totalCount
                    nodes {
                      __typename
                      ... on CheckRun {
                        name
                        conclusion
                        isRequired(pullRequestId: $pid)
                      }
                      ... on StatusContext {
                        context
                        state
                        isRequired(pullRequestId: $pid)
                      }
                    }
                  }
                }
              }
            }
          }
        }
      }
    }
    """
    response = gql.post(
        "https://api.github.com/graphql",
        json={"query": query, "variables": {"id": node_id, "pid": node_id}},
    )
    payload = response.json()
    if payload.get("errors"):
        return [], None, json.dumps(payload["errors"])[:400]
    node = ((payload.get("data") or {}).get("node")) or {}
    commits = (((node.get("commits") or {}).get("nodes")) or [])
    if not commits:
        return [], None, "no commits"
    rollup = ((commits[0].get("commit") or {}).get("statusCheckRollup"))
    if rollup is None:
        return [], None, "null_rollup"
    contexts = (rollup.get("contexts") or {}).get("nodes") or []
    total = (rollup.get("contexts") or {}).get("totalCount")
    required = [
        item.get("name") or item.get("context")
        for item in contexts
        if item.get("isRequired")
    ]
    return [name for name in required if isinstance(name, str)], total, None


def discover_base_refs(client: httpx.Client) -> list[tuple[str, str]]:
    pairs: set[tuple[str, str]] = set(FOCUS_REPOS)
    for repo, default in FOCUS_REPOS:
        response = client.get(
            f"https://api.github.com/repos/{ORG}/{repo}/pulls",
            params={
                "state": "closed",
                "sort": "updated",
                "direction": "desc",
                "per_page": 30,
            },
        )
        if response.status_code != 200:
            pairs.add((repo, default))
            continue
        for item in response.json():
            if item.get("merged_at") in (None, ""):
                continue
            base = ((item.get("base") or {}) or {}).get("ref")
            if isinstance(base, str) and base:
                pairs.add((repo, base))
    return sorted(pairs)


def main() -> None:
    token = os.environ["GITHUB_TOKEN"]
    OUT.mkdir(parents=True, exist_ok=True)
    started = datetime.now(tz=UTC).isoformat()
    rest_calls = 0

    with _client(token) as client, httpx.Client(
        headers={"Authorization": f"Bearer {token}", "User-Agent": "probe-required-checks"},
        timeout=60.0,
    ) as gql:
        me = client.get("https://api.github.com/user")
        rest_calls += 1
        me_body = me.json()
        core = client.get(f"https://api.github.com/repos/{ORG}/core")
        rest_calls += 1
        core_body = core.json()
        identity = {
            "login": me_body.get("login"),
            "core_permissions": core_body.get("permissions"),
            "started_at": started,
        }
        _save("identity.json", identity)

        admin_rows = prove_admin_403(client)
        rest_calls += len(admin_rows)

        branch_pairs = discover_base_refs(client)
        rest_calls += len(FOCUS_REPOS)  # discovery pulls
        branch_rows = []
        for repo, branch in branch_pairs:
            row = collect_branch_required(client, repo=repo, branch=branch)
            rest_calls += 2
            branch_rows.append(
                {
                    "repository": repo,
                    "base_ref": branch,
                    "source": row["source"],
                    "n_required": len(row["required_contexts"]),
                    "required_contexts": row["required_contexts"],
                    "ruleset_only": sorted(
                        set(row["ruleset_contexts"]) - set(row["classic_contexts"])
                    ),
                    "classic_only": sorted(
                        set(row["classic_contexts"]) - set(row["ruleset_contexts"])
                    ),
                }
            )
        _save("branch_summary.json", branch_rows)

        # Sample ~20 recent merged PRs across focus repos.
        quotas = {
            "core": 8,
            "frontend": 5,
            "supervisor": 4,
            "brands": 3,
        }
        comparisons: list[dict[str, Any]] = []
        disagreements = 0
        graphql_mismatches = 0
        edge_cases: dict[str, Any] = {
            "missing_required": [],
            "name_overlap_check_and_status": [],
            "integration_or_app_ids": [],
        }

        required_by_key = {
            (row["repository"], row["base_ref"]): set(row["required_contexts"])
            for row in branch_rows
        }

        for repo, base in FOCUS_REPOS:
            limit = quotas.get(repo, 0)
            if limit == 0:
                continue
            prs = list_recent_merged_prs(client, repo=repo, base=base, limit=limit)
            rest_calls += 1
            for pr in prs:
                number = pr["number"]
                head_sha = pr["head"]["sha"]
                node_id = pr["node_id"]
                base_ref = pr["base"]["ref"]
                checks, statuses = fetch_head_checks(client, repo=repo, head_sha=head_sha)
                # rough: check-runs pages + status pages
                check_pages = max(1, (len(checks) + 99) // 100)
                status_pages = max(1, (len(statuses) + 99) // 100)
                rest_calls += check_pages + status_pages

                required = required_by_key.get((repo, base_ref), set())
                # Ensure we have the branch if discovery missed it.
                if (repo, base_ref) not in required_by_key:
                    branch_row = collect_branch_required(client, repo=repo, branch=base_ref)
                    rest_calls += 2
                    required = set(branch_row["required_contexts"])
                    required_by_key[(repo, base_ref)] = required

                old_ok = _old_rule_passed(checks, statuses)
                new_ok = _new_rule_passed(
                    required=required,
                    check_runs=checks,
                    statuses=statuses,
                )
                if old_ok != new_ok:
                    disagreements += 1

                gql_required, gql_total, gql_err = graphql_required(gql, node_id=node_id)
                rest_set = set(required)
                gql_set = set(gql_required)
                mismatch = None
                if gql_err is None and gql_set != rest_set:
                    # GraphQL only sees checks present on the SHA; missing required
                    # checks won't appear. Compare intersection of REST required that
                    # exist on the SHA.
                    present_names = {
                        *(run.get("name") for run in checks if isinstance(run.get("name"), str)),
                        *(
                            status.get("context")
                            for status in statuses
                            if isinstance(status.get("context"), str)
                        ),
                    }
                    expected_on_sha = rest_set & present_names
                    if gql_set != expected_on_sha:
                        mismatch = {
                            "rest_required": sorted(rest_set),
                            "graphql_required": sorted(gql_set),
                            "expected_on_sha": sorted(expected_on_sha),
                        }
                        graphql_mismatches += 1

                missing = sorted(
                    name
                    for name in required
                    if name
                    not in {
                        *(run.get("name") for run in checks if isinstance(run.get("name"), str)),
                        *(
                            status.get("context")
                            for status in statuses
                            if isinstance(status.get("context"), str)
                        ),
                    }
                )
                if missing:
                    edge_cases["missing_required"].append(
                        {"repo": repo, "pr": number, "missing": missing}
                    )

                check_names = {
                    run.get("name") for run in checks if isinstance(run.get("name"), str)
                }
                status_names = {
                    status.get("context")
                    for status in statuses
                    if isinstance(status.get("context"), str)
                }
                overlap = sorted(check_names & status_names)
                if overlap:
                    edge_cases["name_overlap_check_and_status"].append(
                        {"repo": repo, "pr": number, "overlap": overlap}
                    )

                comparisons.append(
                    {
                        "repository": repo,
                        "pr_number": number,
                        "base_ref": base_ref,
                        "merged_at": pr.get("merged_at"),
                        "head_sha": head_sha,
                        "n_check_runs": len(checks),
                        "n_statuses": len(statuses),
                        "n_required": len(required),
                        "required": sorted(required),
                        "old_rule_passed": old_ok,
                        "new_rule_passed": new_ok,
                        "disagree": old_ok != new_ok,
                        "graphql_required": gql_required,
                        "graphql_total_contexts": gql_total,
                        "graphql_error": gql_err,
                        "graphql_mismatch": mismatch,
                        "missing_required_on_sha": missing,
                    }
                )

        # Capture integration_id / app_id samples from branch payloads.
        for repo, branch in FOCUS_REPOS:
            path = OUT / f"branches/{repo}__{branch}.json"
            if not path.is_file():
                continue
            payload = json.loads(path.read_text(encoding="utf-8"))
            ids: list[dict[str, Any]] = []
            for rule in payload.get("rules_payload") or []:
                if rule.get("type") != "required_status_checks":
                    continue
                for item in (rule.get("parameters") or {}).get("required_status_checks") or []:
                    ids.append(
                        {
                            "source": "ruleset",
                            "context": item.get("context"),
                            "integration_id": item.get("integration_id"),
                        }
                    )
            protection = payload.get("branch_protection") or {}
            for item in (protection.get("required_status_checks") or {}).get("checks") or []:
                ids.append(
                    {
                        "source": "classic",
                        "context": item.get("context"),
                        "app_id": item.get("app_id"),
                    }
                )
            if ids:
                edge_cases["integration_or_app_ids"].append(
                    {"repository": repo, "base_ref": branch, "ids": ids}
                )

        _save("pr_comparisons.json", comparisons)
        _save("edge_cases.json", edge_cases)

        summary = {
            "started_at": started,
            "finished_at": datetime.now(tz=UTC).isoformat(),
            "identity": identity,
            "admin_403_count": sum(1 for row in admin_rows if row["status_code"] == 403),
            "admin_rows": [
                {
                    "repo": row["repo"],
                    "branch": row["branch"],
                    "endpoint": row["endpoint"],
                    "status_code": row["status_code"],
                    "message": (row["body"] or {}).get("message")
                    if isinstance(row["body"], dict)
                    else None,
                }
                for row in admin_rows
            ],
            "branch_pairs_probed": len(branch_rows),
            "branches_with_required": sum(1 for row in branch_rows if row["n_required"] > 0),
            "prs_compared": len(comparisons),
            "old_vs_new_disagreements": disagreements,
            "graphql_mismatches_vs_rest": graphql_mismatches,
            "vacuous_pass_policy": "empty required set => status_checks_passed=True",
            "approx_rest_calls": rest_calls,
            "extra_calls_per_repo_branch": 2,
            "decision": (
                "Use REST rulesets + classic branch protection union; "
                "GraphQL is proof-only"
            ),
            "notes": [
                "Admin protection endpoints return 403 without Administration permission.",
                "Rulesets and classic protection are readable with pull-only access.",
                "frontend@dev needs the union: classic has checks rulesets omit.",
                (
                    "GraphQL isRequired only sees checks present on the head SHA "
                    "and may be null for older PRs."
                ),
                "Required lists are today's snapshot applied to historically merged PRs.",
            ],
        }
        # Disagreement breakdown
        by_repo: dict[str, dict[str, int]] = defaultdict(lambda: {"n": 0, "disagree": 0})
        for row in comparisons:
            by_repo[row["repository"]]["n"] += 1
            if row["disagree"]:
                by_repo[row["repository"]]["disagree"] += 1
        summary["disagreement_by_repo"] = dict(by_repo)
        _save("SUMMARY.json", summary)

        # Human-readable log
        lines = [
            f"# Required checks Phase A evidence ({started})",
            "",
            f"- Token user: `{identity['login']}`",
            f"- core permissions: `{identity['core_permissions']}`",
            f"- Admin endpoint 403s: {summary['admin_403_count']}/{len(admin_rows)}",
            f"- Branch pairs probed: {summary['branch_pairs_probed']} "
            f"({summary['branches_with_required']} with required checks)",
            f"- PRs compared: {summary['prs_compared']}",
            f"- Old vs new rule disagreements: {summary['old_vs_new_disagreements']}",
            f"- GraphQL vs REST mismatches: {summary['graphql_mismatches_vs_rest']}",
            f"- Approx REST calls: {rest_calls}",
            "",
            "## Branch required-check sources",
        ]
        for row in branch_rows:
            lines.append(
                f"- `{row['repository']}@{row['base_ref']}` source={row['source']} "
                f"n={row['n_required']} classic_only={row['classic_only']} "
                f"ruleset_only={row['ruleset_only']}"
            )
        lines.extend(["", "## PR disagreements (old all-checks vs required-only)"])
        for row in comparisons:
            if not row["disagree"]:
                continue
            lines.append(
                f"- `{row['repository']}#{row['pr_number']}` old={row['old_rule_passed']} "
                f"new={row['new_rule_passed']} checks={row['n_check_runs']} "
                f"required={row['n_required']}"
            )
        lines.append("")
        (OUT / "SUMMARY.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        print((OUT / "SUMMARY.md").read_text(encoding="utf-8"))
        print("Wrote evidence under", OUT.resolve())


if __name__ == "__main__":
    main()
