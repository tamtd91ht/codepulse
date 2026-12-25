"""A dự án's declared system facts (docs/specs/37 §6): one source of truth for the numbers the
review and the analyses of its findings otherwise each infer for themselves (a token's TTL,
which environment fails fast on a missing secret). Written by the dự án's lead / manager or an
admin (`business_projects.review_facts`); quoted to the model as data.
"""

import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.review.prepare import redact

MAX_FACTS = 30
_SPACE = re.compile(r"\s+")
_TAG = re.compile(r"<\s*(/?)\s*(project_facts|tham_so|ngu_canh_du_an)\b", re.IGNORECASE)


class Fact(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(min_length=2, max_length=80)
    value: str = Field(min_length=1, max_length=300)
    source: str | None = Field(default=None, max_length=200)  # an ADR, a file, a ticket


def stored(raw: Any) -> list[Fact]:
    """A dự án's stored facts; one that no longer validates is skipped, never fatal."""
    out: list[Fact] = []
    for item in raw if isinstance(raw, list) else []:
        try:
            out.append(Fact.model_validate(item))
        except ValueError:
            continue
    return out[:MAX_FACTS]


def render(raw: Any) -> str:
    """One line a fact, redacted, unable to close a tag of a prompt; "" when there is none."""
    lines = [
        _SPACE.sub(
            " ", f"{f.key} = {f.value}" + (f" (nguồn: {f.source})" if f.source else "")
        ).strip()
        for f in stored(raw)
    ]
    return _TAG.sub(r"&lt;\1\2", redact("\n".join(lines))) if lines else ""
