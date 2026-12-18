"""Web links to a repo's MRs, commits and files, GitLab or GitHub style (docs/specs/34 §4).

A repo's web URL travels as `WebUrl`, a str that remembers its source, so the code that
appends a path to it can stay unaware of which source it is."""

from typing import Literal

Target = Literal["mr", "commit", "tree", "blob", "issue"]
GITLAB_PATHS: dict[str, str] = {
    "mr": "-/merge_requests",
    "commit": "-/commit",
    "tree": "-/tree",
    "blob": "-/blob",
    "issue": "-/issues",
}
GITHUB_PATHS: dict[str, str] = {
    "mr": "pull",
    "commit": "commit",
    "tree": "tree",
    "blob": "blob",
    "issue": "issues",
}


class WebUrl(str):
    """A web URL and the kind of its connection (`gitlab` | `github`)."""

    kind: str = "gitlab"


def tagged(url: str, kind: str | None) -> WebUrl:
    out = WebUrl(url)
    out.kind = kind or "gitlab"
    return out


def repo_url(base_url: str, path_with_namespace: str, kind: str | None) -> WebUrl:
    return tagged(f"{base_url.rstrip('/')}/{path_with_namespace}", kind)


def kind_of(url: str | None) -> str:
    return getattr(url, "kind", "gitlab")


def web_link(
    repo: str | None, target: Target, ref: str | int, kind: str | None = None
) -> str | None:
    """`repo`'s page of an MR (`ref` = iid), commit, tree / blob (`ref` = sha or `ref/path`),
    or issue; None without a repo URL."""
    if not repo:
        return None
    paths = GITHUB_PATHS if (kind or kind_of(repo)) == "github" else GITLAB_PATHS
    return f"{repo.rstrip('/')}/{paths[target]}/{ref}"
