"""docs/specs/32 §12: what the analysis reads of the attachments, and which links are taken."""

import pytest

from app.feedback import links, reading


def test_text_is_read_and_capped_and_pictures_are_few() -> None:
    files = [("a.txt", "text/plain", "xin chào".encode()), ("b.csv", "text/csv", b"a,b\n1,2")]
    files += [("dai.txt", "text/plain", b"x" * 20_000)] * 3
    files += [(f"{n}.png", "image/png", b"p") for n in range(4)]
    files += [("c.bmp", "image/bmp", b"p"), ("d.xls", "application/vnd.ms-excel", b"p")]
    docs, pictures = reading.read(files)
    assert docs[0].text == "xin chào" and docs[1].text == "a,b\n1,2"
    assert len(docs[2].text) == reading.TEXT_EACH and docs[2].note == "đã cắt bớt"
    assert sum(len(d.text) for d in docs) <= reading.TEXT_ALL
    assert [p.file for p in pictures] == ["anh-1.png", "anh-2.png", "anh-3.png"]
    unread = {d.name: d.note for d in docs if not d.text}
    assert {"3.png", "c.bmp", "d.xls"} <= set(unread) and all(unread.values())


def test_links() -> None:
    assert links.check_all(["https://a.vn/x ", "", "https://a.vn/x", "http://10.0.0.1:80/"]) == [
        "https://a.vn/x",
        "http://10.0.0.1:80/",
    ]
    for bad in ("ftp://a.vn", "https://", "https://a b.vn", "https://u:p@a.vn", "https://a.vn:x/"):
        with pytest.raises(links.BadLink):
            links.check(bad)


def test_csv_encodings() -> None:
    vi = "mã;tên lỗi\n1;Không lưu"
    for data in (vi.encode(), vi.encode("utf-16"), vi.encode("utf-8-sig")):
        assert reading.read([("a.csv", "text/csv", data)])[0][0].text == vi
    old = reading.read([("a.csv", "text/csv", "a;caf\xe9;b1".encode("cp1258"))])[0][0]
    assert old.text == "a;caf\xe9;b1"
