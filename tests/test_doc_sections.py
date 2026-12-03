"""docs/specs/29 §20: the sections of a Markdown document."""

import pytest

from app.docs import sections

BODY = """Mở đầu không có heading.

# Hệ thống

## Cài đặt
Bước 1.

```bash
# không phải heading
make up
```

### Ghi chú
Dùng Docker.

## Triển khai
### Ghi chú
Chỉ deploy giờ thấp điểm.
"""


def test_outline_skips_fences_and_builds_paths() -> None:
    out = sections.outline(BODY)
    assert [s.path for s in out] == [
        "Hệ thống",
        "Hệ thống > Cài đặt",
        "Hệ thống > Cài đặt > Ghi chú",
        "Hệ thống > Triển khai",
        "Hệ thống > Triển khai > Ghi chú",
    ]
    setup = out[1]
    text = sections.text_of(BODY, setup)
    assert text.startswith("## Cài đặt") and "Dùng Docker." in text and "Triển khai" not in text


def test_find_by_name_without_accents_and_by_path() -> None:
    assert sections.find(BODY, "cai dat").title == "Cài đặt"
    assert sections.find(BODY, "Triển khai > Ghi chú").path.endswith("Triển khai > Ghi chú")
    assert sections.find(BODY, f"Cài đặt {sections.ARROW} Ghi chú").level == 3
    with pytest.raises(sections.SectionError) as twice:
        sections.find(BODY, "Ghi chú")
    assert twice.value.code == "ambiguous" and len(twice.value.choices) == 2
    with pytest.raises(sections.SectionError) as none:
        sections.find(BODY, "Không có")
    assert none.value.code == "not_found" and "Hệ thống" in none.value.choices


def test_replace_keeps_the_heading_and_the_rest() -> None:
    new = sections.replace(BODY, "Cài đặt", "## Cài đặt\n\nChạy `make up`.\n")
    assert new.count("## Cài đặt") == 1
    assert "Chạy `make up`." in new and "Bước 1." not in new and "Dùng Docker." not in new
    assert new.startswith("Mở đầu không có heading.") and "Chỉ deploy giờ thấp điểm." in new
    assert "Chạy `make up`.\n\n## Triển khai" in new
    # The last section: nothing after it is lost or doubled.
    last = sections.replace(BODY, "Triển khai > Ghi chú", "Deploy thứ Ba.")
    # The spacing under the heading stays as the document had it (none here).
    assert last.rstrip().endswith("### Ghi chú\nDeploy thứ Ba.")


def test_append_to_a_section_and_to_the_document() -> None:
    new = sections.append(BODY, "Cài đặt", "### Windows\nDùng WSL.")
    assert new.index("Dùng Docker.") < new.index("### Windows") < new.index("## Triển khai")
    end = sections.append(BODY, None, "## Liên hệ\n#ops")
    assert end.endswith("Chỉ deploy giờ thấp điểm.\n\n## Liên hệ\n#ops\n")
    assert sections.outline(end)[-1].title == "Liên hệ"


FENCES = """# Cài đặt

~~~bash
# cài docker
apt install docker
~~~

````md
```bash
# ví dụ lồng
```
## vẫn trong khối
````

```make up``` rồi chờ.

## Client -> Server
Gọi HTTP.

## Sau cùng
Hết.
"""


def test_fences_of_every_kind_hide_their_headings() -> None:
    assert [s.path for s in sections.outline(FENCES)] == [
        "Cài đặt",
        "Cài đặt > Client -> Server",
        "Cài đặt > Sau cùng",
    ]
    # A heading with ">" in it is found by its own name.
    assert sections.find(FENCES, "client -> server").title == "Client -> Server"
    new = sections.replace(FENCES, "Client -> Server", "Gọi gRPC.")
    assert (
        "Gọi gRPC.\n\n## Sau cùng" in new and "apt install docker" in new and "Gọi HTTP" not in new
    )


def test_content_cannot_break_the_outline() -> None:
    # The section's own heading written at another level is still only its heading.
    new = sections.replace(BODY, "Triển khai > Ghi chú", "## Ghi chú\nDeploy thứ Ba.")
    assert new.count("Ghi chú") == 2 and "## Ghi chú\n" not in new.replace("### Ghi chú", "")
    added = sections.append(BODY, "Cài đặt", "## Cài đặt\n\n### Windows\nDùng WSL.")
    assert added.count("## Cài đặt") == 1 and "### Windows" in added
    for bad in ("## Mục ngang cấp\nx", "Mở đầu\n# Cao hơn\nx", "## Cài đặt\n"):
        with pytest.raises(sections.SectionError) as refused:
            sections.replace(BODY, "Cài đặt", bad)
        assert refused.value.code == "invalid"
    # A "#" line inside a fence of the content is code, not a heading.
    ok = sections.replace(BODY, "Cài đặt", "```bash\n# chú thích\nmake up\n```")
    assert "# chú thích" in ok
