import csv
import hashlib
import io
import re
import subprocess
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile
from xml.etree import ElementTree

from .language import normalize

FORMATS = {".pdf", ".docx", ".txt", ".xlsx", ".csv"}
MAX_PAGES = 300
MAX_ROWS = 10_000


class ReviewRequired(ValueError):
    pass


@dataclass(frozen=True)
class Block:
    text: str
    page: int | None = None
    section: str | None = None
    kind: str = "text"


def validate(filename, content):
    suffix = Path(filename).suffix.lower()
    if suffix not in FORMATS or not content:
        raise ValueError("Unsupported or empty file")
    if suffix == ".pdf" and not content.startswith(b"%PDF-"):
        raise ValueError("Invalid PDF signature")
    if suffix in {".docx", ".xlsx"}:
        with ZipFile(io.BytesIO(content)) as archive:
            if sum(item.file_size for item in archive.infolist()) > 80 * 1024**2:
                raise ValueError("Office file exceeds decompression limit")
            member = "word/document.xml" if suffix == ".docx" else "xl/workbook.xml"
            if member not in archive.namelist():
                raise ValueError("Invalid Office file signature")
    return suffix


def ocr_page(page, command):
    if not command:
        raise ReviewRequired("ocr_unconfigured")
    if max(page.get_size()) > 1500:
        raise ReviewRequired("ocr_page_too_large")
    with TemporaryDirectory() as directory:
        image_path = Path(directory) / "page.png"
        bitmap = page.render(scale=2)
        try:
            with bitmap.to_pil() as image:
                image.save(image_path)
        finally:
            bitmap.close()
        result = subprocess.run(
            [command, str(image_path), "stdout", "-l", "hin+eng"],
            capture_output=True, timeout=45, check=True,
        )
        return result.stdout.decode("utf-8")


def readable(text):
    clean = normalize(text)
    return (
        len(clean) >= 12 and any(char.isalpha() for char in clean)
        and not re.search(r"[\uE000-\uF8FF\uFFFD]", clean)
        and len(re.findall(r"\b[a-zA-Z]+[;{}][a-zA-Z]+\b", clean)) < 3
    )


def pdf_blocks(content, command):
    import pypdfium2

    with pypdfium2.PdfDocument(content) as pdf:
        if len(pdf) > MAX_PAGES:
            raise ReviewRequired("pdf_page_limit")
        for index in range(len(pdf)):
            with closing(pdf[index]) as page:
                with closing(page.get_textpage()) as text_page:
                    text = text_page.get_text_bounded().strip()
                if not readable(text):
                    text = ocr_page(page, command).strip()
                    if not readable(text):
                        raise ReviewRequired("unreliable_pdf_page")
                yield Block(text, page=index + 1)


def table_blocks(rows, section):
    rows = iter(rows)
    headers = next(rows, ())
    for index, row in enumerate(rows, 2):
        if index > MAX_ROWS:
            raise ReviewRequired("table_row_limit")
        cells = [
            f"{headers[i] or f'Column {i + 1}'}: {value}"
            if i < len(headers) else f"Column {i + 1}: {value}"
            for i, value in enumerate(row) if value is not None and value != ""
        ]
        if cells:
            yield Block(f"Row {index} | " + " | ".join(cells), section=section, kind="table")


def docx_blocks(content):
    with ZipFile(io.BytesIO(content)) as archive:
        root = ElementTree.fromstring(archive.read("word/document.xml"))
    namespace = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    body = root.find(namespace + "body")
    if body is None:
        raise ReviewRequired("docx_body_missing")

    def node_text(node):
        return " ".join(t.text for t in node.iter(namespace + "t") if t.text)

    heading = "Document"
    for index, node in enumerate(body, 1):
        section = f"{heading} / block {index}"
        if node.tag == namespace + "p":
            text = node_text(node)
            style = node.find(f"{namespace}pPr/{namespace}pStyle")
            if style is not None and style.get(namespace + "val", "").lower().startswith("heading"):
                heading = text
                section = f"{heading} / block {index}"
            if text:
                yield Block(text, section=section)
        elif node.tag == namespace + "tbl":
            rows = ([node_text(cell) for cell in row.findall(namespace + "tc")]
                    for row in node.findall(namespace + "tr"))
            yield from table_blocks(rows, section)


def blocks(filename, content, ocr_command=""):
    suffix = validate(filename, content)
    if suffix == ".pdf":
        yield from pdf_blocks(content, ocr_command)
    elif suffix == ".docx":
        yield from docx_blocks(content)
    elif suffix == ".xlsx":
        from openpyxl import load_workbook

        book = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        try:
            for sheet in book:
                yield from table_blocks(sheet.values, sheet.title)
        finally:
            book.close()
    elif suffix == ".csv":
        yield from table_blocks(csv.reader(io.StringIO(content.decode("utf-8-sig"))), "CSV")
    else:
        for index, paragraph in enumerate(re.split(r"\n\s*\n", content.decode("utf-8-sig")), 1):
            if paragraph.strip():
                yield Block(paragraph.strip(), section=f"Paragraph {index}")


def chunks(source):
    for block in source:
        words = block.text.split()
        if block.kind == "table":
            if len(words) > 500:
                raise ReviewRequired("oversized_table_row")
            yield block
        else:
            for offset in range(0, len(words), 270):
                text = " ".join(words[offset:offset + 300])
                if text:
                    yield Block(text, block.page, block.section)
                if offset + 300 >= len(words):
                    break


def checksum(content):
    return hashlib.sha256(content).hexdigest()
