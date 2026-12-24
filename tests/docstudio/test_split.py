"""A document cut by its own headings (docs/specs/35 §12.6)."""

from app.docstudio import split


def test_markdown_headings_of_the_highest_level_used_twice() -> None:
    text = "# Đặc tả\n\nmở đầu ngắn\n\n## Đăng nhập\nR1 khoá\n### Chi tiết\nx\n\n## Báo cáo\nR2\n"
    got = split.parts(text)
    assert [p.heading for p in got] == ["Đăng nhập", "Báo cáo"]
    assert got[0].text.startswith("# Đặc tả\n\nmở đầu ngắn") and "### Chi tiết" in got[0].text
    assert got[1].text == "## Báo cáo\nR2" and got[1].line == 10


def test_numbered_headings_and_a_long_introduction() -> None:
    intro = "Giới thiệu " * 30
    text = f"{intro}\n1. Đăng nhập\n1. bước một của danh sách.\nnội dung\nChương 2: Báo cáo\nR2\n"
    got = split.parts(text)
    assert [p.heading for p in got] == ["Phần mở đầu", "Đăng nhập", "Báo cáo"]
    assert "bước một" in got[1].text  # a numbered sentence is no heading


def test_nothing_to_cut_by() -> None:
    assert split.parts("một đoạn văn\nkhông có tiêu đề") == []
    assert split.parts("# Chỉ một tiêu đề\nnội dung") == []
    assert split.parts("```\n# a\n# b\n```\n") == []  # inside code, a comment


def test_list_items_and_fenced_lines_are_not_headings() -> None:
    text = "\n".join(
        [
            "I. Đăng nhập",
            "a) nhập email",
            "i. bấm nút",
            "  1. Mở trang",
            "~~~",
            "II. trong khối mã",
            "~~~",
            "II. Quên mật khẩu",
            "c) nhập email",
        ]
    )
    assert [p.heading for p in split.parts(text)] == ["Đăng nhập", "Quên mật khẩu"]
    assert [p.heading for p in split.parts("chương 1: Mở đầu\nx\nCHƯƠNG 2: Kết\ny")] == [
        "Mở đầu",
        "Kết",
    ]
