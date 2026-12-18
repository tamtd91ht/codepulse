"""Which account kind a source's users are (docs/specs/34 §2.3): GitLab users are
`gitlab_user`, GitHub users `github_user`, both keyed by the platform's numeric user id."""

from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Connection, Project

GITLAB_USER = "gitlab_user"
GITHUB_USER = "github_user"
PLATFORM_KINDS = (GITLAB_USER, GITHUB_USER)


def platform_kind(connection_kind: str | None) -> str:
    return GITHUB_USER if connection_kind == "github" else GITLAB_USER


def project_platform_kind(session: Session, project: Project | None) -> str:
    """The account kind of the users of the project's source (GitLab when not known)."""
    if project is None or project.connection_id is None:
        return GITLAB_USER
    kind = session.scalar(select(Connection.kind).where(Connection.id == project.connection_id))
    return platform_kind(kind)


def other_github_host(session: Session, base_url: str) -> str | None:
    """A GitHub host other than `base_url` already connected, if any.

    GitHub accounts are keyed by the numeric user id alone, which is only unique on one host:
    github.com user 42 and a GitHub Enterprise user 42 would be one account. So CodePulse
    connects one GitHub host (several tokens on it are fine; docs/specs/34 §2.3)."""
    host = _host(base_url)
    for url in session.scalars(select(Connection.base_url).where(Connection.kind == "github")):
        if _host(url) != host:
            return url
    return None


def _host(url: str) -> str:
    return urlsplit(url).netloc.lower().removeprefix("www.")


def logins_are_company_names(connection: Connection | None) -> bool:
    """Whether a login on this source is the person's company name (<login>@<company domain>):
    yes on a company GitLab or GitHub Enterprise, no on github.com, where logins are free for
    anyone to register (docs/specs/34 §2.3)."""
    return not (
        connection is not None
        and connection.kind == "github"
        and _host(connection.base_url) == "github.com"
    )
