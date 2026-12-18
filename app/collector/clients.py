"""The one place a source client is made (docs/specs/34 §2): GitLab or GitHub by the
connection's kind. Both answer with GitLab's shapes, so callers need not tell them apart."""

from typing import Any

from app.collector.github.client import GitHubClient
from app.collector.gitlab.client import GitLabClient

KINDS = ("gitlab", "github")


def make_client(kind: str | None, base_url: str, token: str, **kwargs: Any) -> GitLabClient:
    if (kind or "gitlab") == "github":
        return GitHubClient(base_url, token, **kwargs)
    return GitLabClient(base_url, token, **kwargs)
