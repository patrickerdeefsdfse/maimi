"""Read one plain, user-selected local document in the existing desktop sandbox."""
import argparse
import base64
import io
import json
import logging
import re
import sys
import warnings
from xml.etree import ElementTree as ET
from zipfile import ZipFile
from itertools import islice

MAX_FILE = 24 << 20
MAX_XML = 12 << 20
LIMITS = {"start": (1, 1000000), "count": (20, 100), "sheet": (1, 256),
          "columns": (30, 100), "max_chars": (40000, 100000)}
PROTECTED = "PROTECTED_OR_UNRECOGNIZED"
SCHEMA = "maimi-ordinary-read/v1"


class Refused(Exception):
    pass


def require(condition, reason=PROTECTED):
    if not condition:
        raise Refused(reason)


def validate_package(data, part):
    require(data.startswith(b"PK\x03\x04"))
    with ZipFile(io.BytesIO(data)) as archive:
        entries = archive.infolist()
        require(len(entries) <= 4096 and sum(i.file_size for i in entries) <= 64 << 20,
                "PACKAGE_LIMIT")
        names = {i.filename for i in entries}
        require(part in names and "[Content_Types].xml" in names and len(names) == len(entries))
        for entry in entries:
            key = entry.filename.lower()
            require(not entry.flag_bits & 1 and not key.endswith(("vbaproject.bin", "encryptioninfo")))
            if key.endswith((".xml", ".rels")):
                require(entry.file_size <= MAX_XML, "PACKAGE_LIMIT")
                xml = archive.read(entry)
                require(b"\x00" not in xml and not re.search(
                    rb"<!DOCTYPE|<!ENTITY|<(?:[\w.-]+:)?(?:documentProtection|writeProtection|"
                    rb"workbookProtection(?!\s*/>)|sheetProtection|protectedRanges|fileSharing)\b|"
                    rb"MSIP_Label_[\w-]{1,96}_Enabled", xml, re.I))
        return archive.read(part)


def docx_units(data, opts):
    w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    document = ET.fromstring(validate_package(data, "word/document.xml"))
    if document.tag == "{http://purl.oclc.org/ooxml/wordprocessingml/main}document":
        w = "{http://purl.oclc.org/ooxml/wordprocessingml/main}"
    require(document.tag == w + "document")
    body = document.find(w + "body")
    require(body is not None)
    # Walk visible body content once, including table cells. Never fold deleted
    # revisions, hidden runs or nested drawing text into the surrounding line.
    skip = {w + tag for tag in ("del", "moveFrom", "drawing", "object", "pict", "instrText")}

    def descendants(node, tag):
        stack = [node]
        while stack:
            current = stack.pop()
            if current.tag == tag:
                yield current
            elif current.tag not in skip:
                stack.extend(reversed(current))

    paragraphs = descendants(body, w + "p")
    for index, paragraph in enumerate(islice(paragraphs, opts.start - 1, None), opts.start):
        chunks = []
        for run in descendants(paragraph, w + "r"):
            if any(run.find(w + "rPr/" + w + prop) is not None for prop in ("vanish", "webHidden", "specVanish")):
                continue
            for child in run:
                if child.tag == w + "t":
                    chunks.append(child.text or "")
                elif child.tag in (w + "tab", w + "br", w + "cr"):
                    chunks.append(" ")
        yield index, "".join(chunks), False


def xlsx_units(data, opts):
    validate_package(data, "xl/workbook.xml")
    from openpyxl import load_workbook
    book = load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
    try:
        require(opts.sheet <= len(book.worksheets), "SHEET_NOT_FOUND")
        sheet = book.worksheets[opts.sheet - 1]
        require(sheet.sheet_state == "visible", "HIDDEN_SHEET")
        # Some exporters leave an A1:A1 dimension on a populated sheet. Ignore
        # this hint for row bounds and stream only the requested columns.
        clipped = sheet.max_column is None or sheet.max_column > opts.columns
        sheet.reset_dimensions()
        rows = sheet.iter_rows(min_row=opts.start, max_col=opts.columns + 1, values_only=True)
        for index, row in enumerate(rows, opts.start):
            yield index, "\t".join("" if x is None else str(x) for x in row[:opts.columns]).rstrip("\t"), (
                clipped or row[opts.columns] is not None)
    finally:
        book.close()


def pdf_units(data, opts):
    require(data.startswith(b"%PDF-") and b"/Encrypt" not in data)
    from pypdf import PdfReader
    document = PdfReader(io.BytesIO(data))
    try:
        require(not document.is_encrypted)
        for i in range(opts.start - 1, min(len(document.pages), opts.start - 1 + opts.count)):
            page = document.pages[i]
            yield i + 1, page.extract_text() or "", False
    finally:
        document.close()


READERS = {".docx": docx_units, ".xlsx": xlsx_units, ".pdf": pdf_units}


def read_document(ext, data, opts):
    rows, clipped, left = [], False, opts.max_chars
    units = READERS[ext](data, opts)
    try:
        for index, text, partial in islice(units, opts.count):
            clipped |= partial or len(text) > left
            rows.append(text[:left].replace("\x00", " "))
            left -= len(text) + 1
            if left <= 0:
                break
    finally:
        units.close()
    text = "\n".join(rows)
    require(text.strip(), "NO_TEXT_IN_RANGE")
    return dict(status="READ", text=text, start=opts.start, units_read=len(rows),
                truncated=clipped or len(rows) >= opts.count or left <= 0,
                format=ext[1:], sheet=opts.sheet if ext == ".xlsx" else None)


MARKER = "MAIMI-READ-TEST"


def sample_word():
    data = io.BytesIO()
    with ZipFile(data, "w") as package:
        package.writestr("[Content_Types].xml",
                         '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                         '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-'
                         'officedocument.wordprocessingml.document.main+xml"/></Types>')
        package.writestr("word/document.xml",
                         '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                         f'<w:body><w:p><w:r><w:t>{MARKER}</w:t></w:r></w:p></w:body></w:document>')
    return data.getvalue()


def sample_sheet():
    data = io.BytesIO()
    main = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    rels = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    with ZipFile(data, "w") as package:
        package.writestr("[Content_Types].xml",
                         '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                         '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-'
                         'officedocument.spreadsheetml.sheet.main+xml"/></Types>')
        package.writestr("xl/workbook.xml", f'<workbook xmlns="{main}" xmlns:r="{rels}">'
                         '<sheets><sheet name="Test" sheetId="1" r:id="rId1"/></sheets></workbook>')
        package.writestr("xl/_rels/workbook.xml.rels",
                         '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                         f'<Relationship Id="rId1" Type="{rels}/worksheet" Target="worksheets/sheet1.xml"/>'
                         '</Relationships>')
        package.writestr("xl/worksheets/sheet1.xml", f'<worksheet xmlns="{main}"><dimension ref="A1:A1"/>'
                         f'<sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>{MARKER}</t></is></c>'
                         '</row></sheetData></worksheet>')
    return data.getvalue()


def sample_pdf():
    data = io.BytesIO(b"")
    data.write(b"%PDF-1.4\n")
    stream = f"BT /F1 12 Tf 30 30 Td ({MARKER}) Tj ET"
    offsets = []
    for i, value in enumerate([
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 240 100] /Contents 4 0 R "
        "/Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ], 1):
        offsets.append(data.tell())
        data.write(f"{i} 0 obj\n{value}\nendobj\n".encode())
    xref = data.tell()
    data.write(b"xref\n0 6\n0000000000 65535 f \n")
    for offset in offsets:
        data.write(f"{offset:010d} 00000 n \n".encode())
    data.write(f"trailer\n<< /Root 1 0 R /Size 6 >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return data.getvalue()


def quick_check(opts):
    """Use non-user data. No documents or extracted text written to disk."""
    checks = {}
    for ext, create in [(".docx", sample_word), (".xlsx", sample_sheet), (".pdf", sample_pdf)]:
        try:
            result = read_document(ext, create(), opts)
            checks[ext[1:]] = MARKER in result["text"]
        except Exception:
            checks[ext[1:]] = False
    return dict(status="CHECKED", formats=checks)


def main():
    logging.disable(logging.CRITICAL)
    warnings.simplefilter("ignore")
    parser = argparse.ArgumentParser(allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--format", choices=("docx", "xlsx", "pdf"))
    mode.add_argument("--self-check", action="store_true")
    for key, (default, _) in LIMITS.items():
        parser.add_argument("--" + key.replace("_", "-"), type=int, default=default)
    opts = parser.parse_args()
    try:
        require(all(1 <= getattr(opts, name) <= limit for name, (_, limit) in LIMITS.items()),
                "INVALID_RANGE")
        if opts.self_check:
            result = quick_check(opts)
        else:
            limit = (MAX_FILE + 2) // 3 * 4
            encoded = sys.stdin.buffer.read(limit + 1)
            require(len(encoded) <= limit, "FILE_LIMIT")
            data = base64.b64decode(encoded, validate=True)
            require(len(data) <= MAX_FILE, "FILE_LIMIT")
            result = read_document("." + opts.format, data, opts)
    except Refused as error:
        result = dict(status="REFUSED", error=str(error), text="")
    except PermissionError:
        result = dict(status="REFUSED", error="ACCESS_DENIED", text="")
    except FileNotFoundError:
        result = dict(status="FAILED", error="FILE_NOT_FOUND", text="")
    except ImportError:
        result = dict(status="FAILED", error="READER_UNAVAILABLE", text="")
    except Exception:
        result = dict(status="FAILED", error="DOCUMENT_READ_FAILED", text="")
    result.update(schema=SCHEMA, plaintext_files_created=0)
    sys.stdout.buffer.write((json.dumps(result, ensure_ascii=False) + "\n").encode("utf-8"))
    return 0 if result["status"] in ("READ", "CHECKED") else 2


if __name__ == "__main__":
    sys.exit(main())
