"""Files a report takes (docs/specs/32 §11): documents and pictures, by name and by content."""

import io
import zipfile

import pytest

from app.feedback import files

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
PDF = b"%PDF-1.7\n%%EOF\n"
OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 64
DOC = OLE + "WordDocument".encode("utf-16-le")
XLS = OLE + "Workbook".encode("utf-16-le")
MACROS = "_VBA_PROJECT".encode("utf-16-le")


def office(part: str, *extra: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr(part, "<x/>")
        for name in extra:
            archive.writestr(name, "x")
    return buffer.getvalue()


@pytest.mark.parametrize(
    ("name", "data", "content_type"),
    [
        ("ảnh lỗi.PNG", PNG, "image/png"),
        ("a.jpg", b"\xff\xd8\xff\xe0" + b"\x00" * 8, "image/jpeg"),
        ("a.gif", b"GIF89a" + b"\x00" * 8, "image/gif"),
        ("a.webp", b"RIFF\x10\x00\x00\x00WEBPVP8 ", "image/webp"),
        ("a.bmp", b"BM" + b"\x00" * 16, "image/bmp"),
        ("yêu cầu.pdf", PDF, "application/pdf"),
        ("cũ.doc", DOC, "application/msword"),
        ("cũ.xls", XLS, "application/vnd.ms-excel"),
        ("ghi chú.txt", "Bước 1: mở board".encode(), "text/plain"),
        ("data.csv", "\ufeffa;b\n1;2\n".encode("utf-16"), "text/csv"),
    ],
)
def test_documents_and_pictures_are_taken(name: str, data: bytes, content_type: str) -> None:
    assert files.check(name, data) == (name, content_type)


def test_office_files_are_taken_by_what_is_inside() -> None:
    assert files.check("a.docx", office("word/document.xml"))[1].endswith("document")
    assert files.check("a.xlsx", office("xl/workbook.xml"))[1].endswith("sheet")
    with pytest.raises(files.Refused):  # a workbook named .docx
        files.check("a.docx", office("xl/workbook.xml"))
    with pytest.raises(files.Refused):  # a macro project inside
        files.check("a.docx", office("word/document.xml", "word/vbaProject.bin"))
    with pytest.raises(files.Refused):  # any other zip
        files.check("a.xlsx", office("payload/run.exe"))
    with pytest.raises(files.Refused):  # a document used as a wrapper for something else
        files.check("a.xlsx", office("xl/workbook.xml", "payload/run.exe"))
    with pytest.raises(files.Refused):  # an embedded object
        files.check("a.docx", office("word/document.xml", "word/embeddings/oleObject1.bin"))
    with pytest.raises(files.Refused):  # the main part is missing
        files.check("a.docx", office("word/x"))
    # Printer settings and pictures are ordinary parts.
    files.check("a.xlsx", office("xl/workbook.xml", "xl/printerSettings/printerSettings1.bin"))


def relations(tag: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", "<x/>")
        archive.writestr("word/_rels/settings.xml.rels", f"<Relationships>{tag}</Relationships>")
    return buffer.getvalue()


def test_a_document_that_pulls_a_template_from_outside_is_refused() -> None:
    link = (
        '<Relationship Id="r1" Type="http://x/hyperlink" Target="https://a" TargetMode="External"/>'
    )
    files.check("a.docx", relations(link))
    template = link.replace("hyperlink", "attachedTemplate")
    with pytest.raises(files.Refused):
        files.check("a.docx", relations(template))


def test_a_macro_project_declared_under_another_name_is_refused() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "[Content_Types].xml",
            '<Types><Override PartName="/word/x.dat" '
            'ContentType="application/vnd.ms-office.vbaProject"/></Types>',
        )
        archive.writestr("word/document.xml", "<x/>")
        archive.writestr("word/x.dat", "x")
    with pytest.raises(files.Refused):
        files.check("a.docx", buffer.getvalue())


def test_old_office_files_with_macros_or_of_another_kind_are_refused() -> None:
    with pytest.raises(files.Refused):
        files.check("a.doc", DOC + MACROS)
    with pytest.raises(files.Refused):
        files.check("a.xls", XLS + MACROS)
    with pytest.raises(files.Refused):  # another OLE file (an installer, a mail) renamed
        files.check("a.doc", OLE)
    with pytest.raises(files.Refused):
        files.check("a.xls", DOC)


@pytest.mark.parametrize(
    "name",
    [
        "run.exe",
        "a.html",
        "a.svg",
        "a.js",
        "a.docm",
        "a.xlsm",
        "a.zip",
        "a.bat",
        "noext",
        "a.pdf.sh",
    ],
)
def test_other_kinds_are_refused_by_name(name: str) -> None:
    with pytest.raises(files.Refused):
        files.check(name, PDF)


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("a.pdf", b"MZ\x90\x00" + b"\x00" * 32),  # a program renamed
        ("a.png", b"<svg onload=alert(1)>"),
        ("a.txt", b"MZ\x90\x00\x03\x00\x00\x00"),  # binary, not text
        ("a.csv", PNG),
        ("a.doc", PDF),
        ("a.txt", b""),
    ],
)
def test_content_that_is_not_what_the_name_says_is_refused(name: str, data: bytes) -> None:
    with pytest.raises(files.Refused):
        files.check(name, data)


def test_the_name_kept_is_the_file_name_only() -> None:
    assert files.check("..\\..\\etc/passwd/../báo cáo.pdf", PDF)[0] == "báo cáo.pdf"
    assert files.check("a\r\nb.pdf", PDF)[0] == "ab.pdf"
    with pytest.raises(files.Refused):
        files.check("a.pdf", b"%PDF-" + b"0" * files.MAX_FILE_BYTES)


def test_a_crafted_relationship_part_is_refused_at_once() -> None:
    import time

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", "<x/>")
        archive.writestr("word/_rels/a.rels", "<Relationship " * 140_000)
    began = time.monotonic()
    with pytest.raises(files.Refused):
        files.check("a.docx", buffer.getvalue())
    assert time.monotonic() - began < 5
