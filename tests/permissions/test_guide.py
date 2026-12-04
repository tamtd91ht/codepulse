"""The Guide's permission reference (docs/specs/21 §15) is the catalog, not a copy that drifts."""

import json
from pathlib import Path

from app.api.routers.permissions import SCOPE_LABELS
from app.permissions import guide
from app.permissions.catalog import BUILTIN_SETS, CATALOG

FILE = Path(__file__).parents[2] / "dashboards" / "web" / "lib" / "permission-catalog.json"


def test_the_guide_file_is_the_catalog() -> None:
    # Regenerate: python -m app.permissions.guide dashboards/web/lib/permission-catalog.json
    assert json.loads(FILE.read_text(encoding="utf-8")) == guide.guide_data()


def test_every_permission_and_default_is_listed() -> None:
    data = guide.guide_data()
    listed = {p["key"]: p for g in data["groups"] for p in g["permissions"]}
    assert set(listed) == {p.key for p in CATALOG}
    for s in BUILTIN_SETS:
        role = s.auto_role
        held = {k: p["defaults"][role] for k, p in listed.items() if role in p["defaults"]}
        assert held == s.items
    assert listed["review.view"]["sensitive_from"] == "team"
    assert listed["tasks.edit"]["project_set"] and not listed["docs.view"]["project_set"]


def test_scope_labels_match_the_admin_screen() -> None:
    assert guide.SCOPE_LABELS == SCOPE_LABELS
