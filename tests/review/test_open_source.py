"""The read-only copy the dispute analysis and the close check open (docs/specs/36 §3)."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from app.collector.gitlab.client import GitLabError
from app.review.open_source import (
    OTHER_REPOS,
    InRepo,
    Sibling,
    Workspace,
    mask_configs,
    opened,
)
from app.review.providers.base import LLMError, ReviewPrompt, ReviewResult
from app.review.providers.fake import FakeLLMProvider
from tests.review.test_checkout import make_archive


def reads(root: Path, *paths: str) -> list[dict[str, Any]]:
    """The stream events of a model opening these files with Read."""
    return [
        {
            "type": "assistant",
            "message": {
                "content": [
                    {"type": "tool_use", "name": "Read", "input": {"file_path": str(root / p)}}
                ]
            },
        }
        for p in paths
    ]


PROMPT = ReviewPrompt(system="Chỉ dựa vào dữ liệu được đưa.", user="finding", json_schema={})


class Archives:
    """A GitLab client that serves one archive per project id."""

    def __init__(self, repos: dict[int, dict[str, bytes | None]]) -> None:
        self.repos = repos
        self.asked: list[tuple[int, str]] = []

    def archive(
        self, project_id: int, sha: str, dest: Path, max_bytes: int, path: str | None = None
    ) -> int:
        self.asked.append((project_id, sha))
        if project_id not in self.repos:
            raise GitLabError("404", status_code=404)
        data = make_archive(self.repos[project_id])
        dest.write_bytes(data)
        return len(data)


def factory(client: Any) -> Any:
    @contextmanager
    def make(connection: Any) -> Iterator[Any]:
        yield client

    return make


def open_copy(
    provider: Any, client: Any, others: list[Sibling] | None = None, own: bool = True
) -> Any:
    return opened(
        provider,
        factory(client),
        object(),
        1,
        "abc123",
        "commit abc123",
        others or [],
        enabled=True,
        max_archive_mb=10,
        sensitive_paths=[".env*", "*.pem"],
        own=own,
    )


def test_the_copy_holds_the_code_masks_configuration_and_is_removed() -> None:
    client = Archives(
        {
            1: {
                "src/Order.java": b"class Order {\n  int total;\n}\n",
                "config/app.yml": b"db:\n  password: hunter2-very-secret\n  host: db.internal\n",
                ".env.prod": b"TOKEN=abc\n",
            }
        }
    )
    provider = FakeLLMProvider(lambda p: {"ok": True})
    with open_copy(provider, client) as asker:
        assert isinstance(asker, InRepo)
        root = asker.space.root
        assert (root / "src/Order.java").read_text().startswith("class Order")
        config = (root / "config/app.yml").read_text(encoding="utf-8")
        assert "hunter2" not in config and "password" in config
        assert len(config.split("\n")) == 4  # the line numbers of the real file
        assert not (root / ".env.prod").exists()  # a sensitive file is never in the copy
        result = asker.review(PROMPT)
        assert result.output == {"ok": True} and asker.used
        call = provider.repo_calls[0]
        assert call["tools"] == ["Read", "Grep", "Glob"] and call["workdir"] == str(root)
        assert "BẢN SAO CHỈ-ĐỌC" in call["prompt"].system
        assert call["prompt"].system.startswith(PROMPT.system)
        # A file is evidence only once the model opened it in this run.
        assert not asker.space.has_lines("src/Order.java", "2-3")
        for event in reads(root, "src/Order.java"):
            asker.space.saw(event)
        assert asker.space.has_lines("src/Order.java", "2-3")
        assert asker.has_lines("src/Order.java", "2-3", True)
        assert not asker.space.has_lines("src/Order.java", "40")
        assert not asker.space.has_lines("bad\x00name", "1")
        assert not asker.space.has_lines("src/Gone.java", "1")
        assert not asker.space.has_lines("../outside.txt", "1")
    assert not root.exists()


def test_another_repo_of_the_du_an_sits_beside_and_proves_no_fix() -> None:
    client = Archives({1: {"a.py": b"x = 1\n"}, 2: {"docs/adr/0007.md": b"# ADR 7\nchap nhan\n"}})
    gone = Sibling("billing", "grp/billing", 3, "main")
    there = Sibling("gateway", "grp/gateway", 2, "main")
    with open_copy(FakeLLMProvider(), client, [there, gone]) as asker:
        space = asker.space
        assert (space.root / OTHER_REPOS / "gateway/docs/adr/0007.md").is_file()
        assert space.others == {"gateway": "grp/gateway @ main"}
        assert "grp/billing" in space.missing
        guide = space.guide()
        assert f"{OTHER_REPOS}/gateway/" in guide and "grp/billing" in guide
        adr = f"{OTHER_REPOS}/gateway/docs/adr/0007.md"
        assert not space.has_lines(adr, "1-2")  # not opened yet
        for event in reads(space.root, adr):
            space.saw(event)
        assert space.has_lines(adr, "1-2")
        # Another repository's file is no proof that this one was fixed.
        assert not space.has_lines(adr, "1-2", own_only=True)
    assert client.asked == [(1, "abc123"), (2, "main"), (3, "main")]


def test_no_copy_or_no_tools_is_the_plain_check() -> None:
    provider = FakeLLMProvider(lambda p: {"ok": True})
    with open_copy(provider, Archives({})) as asker:  # GitLab has no archive
        assert asker is provider
    with open_copy(provider, object()) as asker:  # a client that cannot download at all
        assert asker is provider

    class Plain:
        name = "plain"

        def review(self, prompt: ReviewPrompt) -> ReviewResult:
            return ReviewResult(output={}, model="m")

    plain = Plain()
    client = Archives({1: {"a.py": b"x"}})
    with open_copy(plain, client) as asker:
        assert asker is plain and client.asked == []  # no tools: nothing is downloaded
    with opened(
        provider, factory(client), object(), 1, "abc", "x", [],
        enabled=False, max_archive_mb=10, sensitive_paths=[],
    ) as asker:  # fmt: skip
        assert asker is provider


def test_a_failed_agentic_call_falls_back_to_the_plain_one(tmp_path: Path) -> None:
    class Broken(FakeLLMProvider):
        def review_in_repo(self, *args: Any, **kwargs: Any) -> ReviewResult:
            raise LLMError("timeout")

    provider = Broken(lambda p: {"ok": 1})
    asker = InRepo(provider, Workspace(tmp_path, "commit abc"))
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    assert asker.review(PROMPT).output == {"ok": 1}
    assert not asker.used and provider.prompts == [PROMPT]
    # The plain call opened nothing: a path it names is no evidence, whatever is in the copy.
    asker.space.read.add(str((tmp_path / "a.py").resolve()))
    assert not asker.has_lines("a.py", "1", True)


def test_a_failed_pass_in_the_copy_is_still_counted() -> None:
    class Spent(FakeLLMProvider):
        def review_in_repo(self, *args: Any, **kwargs: Any) -> ReviewResult:
            error = LLMError("error_max_turns")
            error.cost_usd = 0.42
            raise error

    asker = InRepo(Spent(), Workspace(Path("."), "commit abc"))
    asker.review(PROMPT)
    assert asker.wasted_usd == 0.42


def test_source_files_lose_what_looks_like_a_secret_and_keep_their_lines(tmp_path: Path) -> None:
    key = "AKIA" + "IOSFODNN7EXAMPLE"
    (tmp_path / "Config.java").write_text(
        f'class Config {{\n  String aws = "{key}";\n  int n = 1;\n}}\n', encoding="utf-8"
    )
    (tmp_path / "logo.png").write_bytes(b"\x89PNG\x00\x01")
    mask_configs(tmp_path, [])
    text = (tmp_path / "Config.java").read_text(encoding="utf-8")
    assert key not in text and text.split("\n")[2] == "  int n = 1;"
    assert (tmp_path / "logo.png").exists()


def test_a_configuration_too_large_or_not_text_is_removed(tmp_path: Path) -> None:
    (tmp_path / "big.yml").write_text("a: 1\n" * 60_000, encoding="utf-8")
    (tmp_path / "bin.json").write_bytes(b"\xff\xfe\x00\x01")
    (tmp_path / "ok.json").write_text('{"apiKey": "sk-live-123456"}', encoding="utf-8")
    (tmp_path / "code.py").write_text("KEY = 1\n", encoding="utf-8")
    assert mask_configs(tmp_path, []) == 1
    assert not (tmp_path / "big.yml").exists() and not (tmp_path / "bin.json").exists()
    assert "sk-live" not in (tmp_path / "ok.json").read_text(encoding="utf-8")
    assert (tmp_path / "code.py").read_text(encoding="utf-8") == "KEY = 1\n"


def test_the_du_ans_documents_repo_is_pointed_out_in_the_guide() -> None:
    """docs/specs/37 §5: the ADR repo is opened whoever names it, and the model is told where."""
    client = Archives({1: {"a.py": b"x = 1\n"}, 2: {"adr/0049.md": b"# ADR 49\n"}})
    docs = Sibling("platform-docs", "grp/platform-docs", 2, "main", docs=True)
    with open_copy(FakeLLMProvider(), client, [docs]) as asker:
        space = asker.space
        assert space.docs == "platform-docs"
        assert (space.root / OTHER_REPOS / "platform-docs/adr/0049.md").is_file()
        assert f"Tài liệu và ADR của dự án nằm ở {OTHER_REPOS}/platform-docs/" in space.guide()


def test_a_repo_closed_to_deep_reading_still_has_the_documents_opened() -> None:
    """docs/specs/37 §5: the finding's code is not copied, the dự án's documents are."""
    client = Archives({1: {"a.py": b"x = 1\n"}, 2: {"adr/0049.md": b"# ADR 49\n"}})
    docs = Sibling("platform-docs", "grp/platform-docs", 2, "main", docs=True)
    with open_copy(FakeLLMProvider(), client, [docs], own=False) as asker:
        space = asker.space
        assert not (space.root / "a.py").exists()
        assert (space.root / OTHER_REPOS / "platform-docs/adr/0049.md").is_file()
        guide = space.guide()
        assert "KHÔNG có trong bản sao" in guide and "Tài liệu và ADR của dự án" in guide
    assert client.asked == [(2, "main")]
    # No documents came: there is nothing to open, the check is the plain one.
    gone = Sibling("platform-docs", "grp/platform-docs", 3, "main", docs=True)
    with open_copy(FakeLLMProvider(), client, [gone], own=False) as asker:
        assert not hasattr(asker, "space")
