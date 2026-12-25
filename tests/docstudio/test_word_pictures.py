"""The pictures of a Word file, each where it stands in its text (docs/specs/35 §12.12)."""

import io
import zipfile

import pytest

from app.assistant import importers

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
NS = (
    'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
    'xmlns:v="urn:schemas-microsoft-com:vml" '
    'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
)


def p(inner: str) -> str:
    return f"<w:p><w:r>{inner}</w:r></w:p>"


def t(text: str) -> str:
    return p(f"<w:t>{text}</w:t>")


def pic(rel: str) -> str:
    return f'<w:drawing><a:blip r:embed="{rel}"/></w:drawing>'


def word(body: str, files: dict[str, bytes], links: dict[str, str] | None = None) -> bytes:
    rels = {f"r{n}": f"media/{name}" for n, name in enumerate(files, start=1)} | (links or {})
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("word/document.xml", f"<w:document {NS}><w:body>{body}</w:body></w:document>")
        z.writestr(
            "word/_rels/document.xml.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + "".join(f'<Relationship Id="{k}" Target="{v}"/>' for k, v in rels.items())
            + "</Relationships>",
        )
        for name, data in files.items():
            z.writestr(f"word/media/{name}", data)
    return out.getvalue()


def test_a_picture_stays_where_it_stands() -> None:
    data = word(t("Trước") + p(pic("r1")) + t("Sau") + p(pic("r1")), {"a.png": PNG})
    text, pictures = importers.word_with_pictures(data)
    assert text == "Trước\n\n![Ảnh 1](asset:1)\n\nSau\n\n![Ảnh 1](asset:1)"
    assert [(x.n, x.mime, x.data) for x in pictures.kept] == [(1, "image/png", PNG)]
    assert pictures.missed == 0
    assert importers.from_file("a.docx", data) == "Trước\n\nSau"  # the other readers: as before


def test_pictures_of_a_table_follow_it() -> None:
    cells = f"<w:tc>{t('Màn hình')}</w:tc><w:tc>{p(pic('r1'))}</w:tc>"
    text, _ = importers.word_with_pictures(
        word(f"<w:tbl><w:tr>{cells}</w:tr></w:tbl>", {"a.png": PNG})
    )
    assert text == "| Màn hình | [Ảnh 1] |\n|---|---|\n\n![Ảnh 1](asset:1)"


def test_a_drawing_with_an_older_copy_is_one_picture() -> None:
    both = (
        f"<mc:AlternateContent><mc:Choice>{pic('r1')}</mc:Choice>"
        '<mc:Fallback><v:imagedata r:id="r2"/></mc:Fallback></mc:AlternateContent>'
    )
    text, pictures = importers.word_with_pictures(
        word(t("x") + p(both), {"a.png": PNG, "b.png": PNG})
    )
    assert len(pictures.kept) == 1 and text.count("asset:") == 1


def test_what_cannot_be_shown_is_said() -> None:
    chart = '<w:drawing><a:graphicData uri="http://x/chart"/></w:drawing>'
    body = t("x") + p(pic("r1")) + p(chart) + p(pic("out"))
    data = word(body, {"a.emf": b"EMF"}, {"out": "https://a.vn/x.png"})
    text, pictures = importers.word_with_pictures(data)
    assert pictures.kept == [] and pictures.missed == 3
    assert "định dạng EMF" in text and "biểu đồ" in text and "liên kết ngoài" in text


def test_content_controls_equations_and_notes() -> None:
    note = '<w:p><w:r><w:t>Có chú thích</w:t><w:footnoteReference w:id="1"/></w:r></w:p>'
    row = f"<w:tr><w:tc>{t('Ô trong khung')}</w:tc></w:tr>"
    body = (
        f"<w:sdt><w:sdtContent>{t('Trong khung')}{p(pic('r1'))}</w:sdtContent></w:sdt>"
        f"<w:tbl><w:sdt><w:sdtContent>{row}</w:sdtContent></w:sdt></w:tbl>"
        '<w:p xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math">'
        "<m:oMath><m:r><m:t>a+b</m:t></m:r></m:oMath></w:p>" + note
    )
    text, pictures = importers.word_with_pictures(word(body, {"a.png": PNG}))
    assert text.startswith("Trong khung\n\n![Ảnh 1](asset:1)") and "Ô trong khung" in text
    assert "a+b" in text and pictures.notes == 1


def test_a_damaged_picture_does_not_cost_the_text() -> None:
    data = bytearray(word(t("Còn chữ") + p(pic("r1")), {"a.png": PNG}))
    at = bytes(data).index(PNG)
    data[at + 20] ^= 0xFF  # its checksum no longer fits
    text, pictures = importers.word_with_pictures(bytes(data))
    assert text.startswith("Còn chữ") and "ảnh hỏng" in text and pictures.missed == 1


def test_a_broken_file_is_the_uploader_s() -> None:
    with pytest.raises(importers.ImportError_):
        importers.word_with_pictures(b"not a zip")
