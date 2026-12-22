"""The migrations form one line from the first to one head, with no id used twice. Needs no
database: a clash would otherwise only show where the integration tests run."""

import re
from collections import Counter
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory

ROOT = Path(__file__).resolve().parents[1]


def test_revision_ids_are_unique() -> None:
    ids = [
        m.group(1)
        for f in (ROOT / "migrations" / "versions").glob("*.py")
        if (m := re.search(r'^revision\b[^=]*=\s*"([^"]+)"', f.read_text("utf-8"), re.M))
    ]
    assert ids and [i for i, n in Counter(ids).items() if n > 1] == []


def test_one_head_and_every_migration_on_its_line() -> None:
    config = Config()
    config.set_main_option("script_location", str(ROOT / "migrations"))
    script = ScriptDirectory.from_config(config)
    assert len(script.get_heads()) == 1
    files = list((ROOT / "migrations" / "versions").glob("*.py"))
    assert len(list(script.walk_revisions())) == len(files)
