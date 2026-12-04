"""Bot-author detection for compliance scoring."""

from __future__ import annotations

_KNOWN_BOT_LOGINS = frozenset(
    {
        "dependabot[bot]",
        "dependabot-preview[bot]",
        "renovate[bot]",
        "github-actions[bot]",
    }
)


def is_bot_author(login: str | None) -> bool:
    """Return True when ``login`` looks like a GitHub App / bot account."""
    if login is None or login == "":
        return False
    if login in _KNOWN_BOT_LOGINS:
        return True
    return login.endswith("[bot]")
