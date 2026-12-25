"""Severity rules enforced in code (docs/specs/36 §4, task 11.7; user 2026-12-24: the first set
goes by path, and only lowers).

The review knowledge already carries severity rules, but only as text in the prompt: the model
may or may not follow them, and nothing says which one it applied. The rules here are applied
by code to what the model returned, and each one applied is written on the finding and in the
review's basis.

A rule: `paths` (globs on the finding's file), optional `categories`, `lower_to`, `reason`.
Rules only lower, and no lower than `medium` (lower than that is a decision about one finding:
a dispute or a close request, with their own limits). `lower_to: keep` lowers nothing: it takes
the paths out of the rules after it, for a production package that happens to be called
`sample` or `docs`. The first rule that matches wins. Two sources, in this order:
- the dự án's own (`business_projects.severity_rules`), written by its lead / manager;
- BUILT_IN: code that does not run in production (tests, mocks, examples, documentation,
  dev-only configuration) is at most `medium`.

Never lowered by the built-in rule: a finding about a secret in the code. A token committed in a
test file or a `.env.dev` is as leaked as one anywhere else (`due.needs_rotation`). A dự án's own
rule may still cover it, by naming the category `security` explicitly.
"""

from dataclasses import dataclass, field, replace
from fnmatch import fnmatchcase
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.review.due import own_words, secret_in_code
from app.review.postprocess import SEVERITY_RANK, Finding

MAX_RULES = 50
NOTE = "Quy tắc mức độ «"
ROOTS = frozenset(
    [
        "src",
        "app",
        "apps",
        "lib",
        "libs",
        "main",
        "java",
        "kotlin",
        "python",
        "pkg",
        "internal",
        "cmd",
        "packages",
        "services",
        "modules",
        "components",
        "source",
        "code",
        "server",
        "client",
        "backend",
        "frontend",
        "web",
        "api",
        "core",
        "common",
    ]
)
Category = Literal["security", "bug", "performance", "maintainability", "testing", "style", "docs"]
Glob = Annotated[str, Field(min_length=2, max_length=200)]


def too_broad(pattern: str) -> bool:
    """A glob with no whole name in it (`*`, `*.py`, `?*`, `*/*`, `[a-z]*`) covers a repository,
    not a place in it: one folder or file name written out in full is asked for, and the
    folders every repository has (`src/*`, `*/app/*`) do not count as one."""
    parts = [s for s in pattern.strip().strip("/").lower().split("/") if s]
    return not any(len(s) >= 2 and s not in ROOTS and not any(c in s for c in "*?[") for s in parts)


def checked_paths(paths: list[str]) -> list[str]:
    out = [p.strip() for p in paths if p.strip()]
    wide = [p for p in out if too_broad(p)]
    if not out or wide:
        raise ValueError(
            "mẫu đường dẫn quá rộng"
            + (f" ({', '.join(wide[:3])})" if wide else "")
            + ": nêu tên thư mục con hoặc tên file cụ thể"
        )
    return out


class PathRule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=60, pattern=r"^[A-Za-z0-9._-]+$")
    paths: list[Glob] = Field(min_length=1, max_length=30)
    categories: list[Category] | None = Field(default=None, max_length=10)
    lower_to: Literal["high", "medium", "keep"]
    reason: str = Field(min_length=3, max_length=300)

    @field_validator("paths")
    @classmethod
    def _narrow(cls, value: list[str]) -> list[str]:
        return checked_paths(value)


# model_construct: its globs go by name and extension on purpose, past the breadth check.
BUILT_IN = PathRule.model_construct(
    categories=None,
    id="non-production-code",
    paths=[
        "*/test/*",
        "*/tests/*",
        "*/__tests__/*",
        "*/testdata/*",
        "*/fixtures/*",
        "*/mock/*",
        "*/mocks/*",
        "*/__mocks__/*",
        "*/example/*",
        "*/examples/*",
        "*/sample/*",
        "*/samples/*",
        "*/docs/*",
        "*_test.*",
        "*.test.*",
        "*.spec.*",
        "*.md",
        "*/.env.dev*",
        "*/.env.local*",
        "*/.env.example",
        "*/application-dev.*",
        "*/application-local.*",
        "*/docker-compose.dev*",
        "*/docker-compose.local*",
    ],
    lower_to="medium",
    reason="code không chạy ở production (test, mock, ví dụ, tài liệu, cấu hình chỉ dùng cho dev)",
)


@dataclass
class Enforced:
    findings: list[Finding]
    applied: list[dict[str, Any]] = field(default_factory=list)


def matches(path: str, patterns: list[str]) -> bool:
    """A glob on the whole path, case-insensitive; `*` crosses folders, and a pattern starting
    with `*/` also matches at the repository root."""
    low = "/" + path.strip("/").lower()
    return any(fnmatchcase(low, p.lower()) or fnmatchcase(low[1:], p.lower()) for p in patterns)


def project_rules(raw: Any) -> list[PathRule]:
    """A dự án's stored rules; one that no longer validates is skipped, never fatal."""
    out: list[PathRule] = []
    for item in raw if isinstance(raw, list) else []:
        try:
            out.append(PathRule.model_validate(item))
        except ValueError:
            continue
    return out[:MAX_RULES]


def about_secret(finding: Finding) -> bool:
    return secret_in_code(
        finding.category, f"{finding.title} {own_words(finding.message)}", finding.exposure
    )


def enforce(findings: list[Finding], own: list[PathRule]) -> Enforced:
    """Apply the rules to a review's findings; says which rule changed which finding."""
    out = Enforced([])
    for f in findings:
        rule = next((r for r in [*own, BUILT_IN] if _applies(r, f, built_in=r is BUILT_IN)), None)
        if rule is None or rule.lower_to == "keep":
            out.findings.append(f)
            continue
        note = f"{NOTE}{rule.id}»: {rule.reason} — hạ từ {f.severity} xuống {rule.lower_to}."
        out.applied.append(
            {
                "rule": rule.id,
                "file_path": f.file_path,
                "line_start": f.line_start,
                "title": f.title,
                "from": f.severity,
                "to": rule.lower_to,
            }
        )
        out.findings.append(replace(f, severity=rule.lower_to, message=f"{f.message}\n{note}"))
    return out


def _applies(rule: PathRule, finding: Finding, *, built_in: bool) -> bool:
    if finding.status != "open":
        return False
    keep = rule.lower_to == "keep"
    if not keep and SEVERITY_RANK[rule.lower_to] >= SEVERITY_RANK.get(finding.severity, 0):
        return False  # rules only lower
    if rule.categories and finding.category not in rule.categories:
        return False
    if not keep and about_secret(finding) and (built_in or not rule.categories):
        return False
    return matches(finding.file_path, rule.paths)
