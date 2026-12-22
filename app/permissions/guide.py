"""The permission catalog as the Guide's reference table reads it (docs/specs/21 §15).

`dashboards/web/lib/permission-catalog.json` is this module's output, checked in so the guide
page needs no admin right and no request. A test compares the file with the catalog; after a
catalog change:

    python -m app.permissions.guide dashboards/web/lib/permission-catalog.json
"""

import json
import sys
from pathlib import Path
from typing import Any

from app.permissions.catalog import BUILTIN_SETS, CATALOG, PROJECT_ASSIGNABLE

SCOPE_LABELS: dict[str, str] = {
    "own": "Của mình",
    "team": "Team",
    "project": "Dự án mình quản lý",
    "all": "Tất cả",
}


def guide_data() -> dict[str, Any]:
    """Every permission by feature group, with what each built-in set holds by default."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for perm in CATALOG:
        groups.setdefault(perm.group, []).append(
            {
                "key": perm.key,
                "label": perm.label,
                "scopes": list(perm.scopes),
                "sensitive": perm.sensitive,
                "sensitive_from": perm.sensitive_from,
                "managed_team": perm.managed_team,
                "project_set": perm.key in PROJECT_ASSIGNABLE,
                "defaults": {
                    s.auto_role: s.items[perm.key] for s in BUILTIN_SETS if perm.key in s.items
                },
            }
        )
    return {
        "scopes": [{"key": k, "label": v} for k, v in SCOPE_LABELS.items()],
        "sets": [
            {
                "role": s.auto_role,
                "name": s.name,
                "description": s.description,
                "count": len(s.items),
            }
            for s in BUILTIN_SETS
        ],
        "groups": [{"name": name, "permissions": perms} for name, perms in groups.items()],
    }


def dumps() -> str:
    return json.dumps(guide_data(), ensure_ascii=False, indent=2) + "\n"


if __name__ == "__main__":
    Path(sys.argv[1]).write_text(dumps(), encoding="utf-8", newline="\n")
