"""Extract searchable text from a bounded document supplied on stdin."""

import resource
import sys
from io import BytesIO
from typing import Final
from xml.etree.ElementTree import Element
from zipfile import ZipFile

from defusedxml.ElementTree import fromstring  # type: ignore[import-untyped]
from pypdf import PdfReader

MAX_BINARY_BYTES = 2 * 1024 * 1024
MAX_TEXT_BYTES = 256 * 1024
MAX_PAGES = 100


def extract_pdf(payload: bytes) -> bytes:
    if not payload.startswith(b"%PDF-"):
        raise ValueError("Missing PDF signature")
    with PdfReader(BytesIO(payload), strict=True) as reader:
        if reader.is_encrypted or not 1 <= len(reader.pages) <= MAX_PAGES:
            raise ValueError("Encrypted PDF or unsupported page count")
        extracted = bytearray()
        for page in reader.pages:
            page_text = page.extract_text().replace("\x00", "").encode("utf-8")
            if len(extracted) + len(page_text) + 1 > MAX_TEXT_BYTES:
                raise ValueError("Extracted text exceeds the index limit")
            extracted.extend(page_text)
            extracted.append(10)
    if not extracted.decode("utf-8").strip():
        raise ValueError("No searchable text")
    return bytes(extracted)


DOCX_MEDIA: Final = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
)
CONTENT_TYPES = "{http://schemas.openxmlformats.org/package/2006/content-types}"
MAIN_PART_TYPE = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
)
WORD_NAMESPACES = (
    "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}",
    "{http://purl.oclc.org/ooxml/wordprocessingml/main}",
)
MAX_XML_BYTES = 4 * 1024 * 1024


def read_xml(archive: ZipFile, name: str) -> Element:
    with archive.open(name) as member:
        data = member.read(MAX_XML_BYTES + 1)
    if len(data) > MAX_XML_BYTES:
        raise ValueError("Word XML exceeds the extraction limit")
    root: Element = fromstring(data, forbid_dtd=True)
    return root


def extract_docx(payload: bytes) -> bytes:
    with ZipFile(BytesIO(payload)) as archive:
        if len(archive.namelist()) != len(set(archive.namelist())):
            raise ValueError("Duplicate Word package entries")
        declarations = read_xml(archive, "[Content_Types].xml")
        if declarations.tag != f"{CONTENT_TYPES}Types" or not any(
            part.get("PartName") == "/word/document.xml"
            and part.get("ContentType") == MAIN_PART_TYPE
            for part in declarations.findall(f"{CONTENT_TYPES}Override")
        ):
            raise ValueError("Missing supported Word document part")
        main = read_xml(archive, "word/document.xml")

    namespace = next(
        (ns for ns in WORD_NAMESPACES if main.tag == f"{ns}document"), None
    )
    body = main.find(f"{namespace}body") if namespace else None
    if body is None:
        raise ValueError("Missing Word document body")

    output = bytearray()
    for paragraph in body.iter(f"{namespace}p"):
        parts = []
        for node in paragraph.iter():
            if node.tag == f"{namespace}t":
                parts.append(node.text or "")
            elif node.tag in (f"{namespace}tab", f"{namespace}br", f"{namespace}cr"):
                parts.append(" ")
        line = "".join(parts).encode("utf-8")
        if len(output) + len(line) + 1 > MAX_TEXT_BYTES:
            raise ValueError("Extracted text exceeds the index limit")
        output.extend(line)
        output.append(10)
    if not output.decode("utf-8").strip():
        raise ValueError("No searchable text")
    return bytes(output)


XLSX_MEDIA: Final = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
XLSX_MAIN_TYPE = (
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"
)
MAX_WORKBOOK_EXPANDED_BYTES = 16 * 1024 * 1024
MAX_WORKSHEETS = 32
MAX_WORKBOOK_CELLS = 50_000
MAX_WORKBOOK_ROWS = 10_000
MAX_WORKSHEET_COLUMNS = 256


def validate_workbook_package(payload: bytes) -> None:
    with ZipFile(BytesIO(payload)) as archive:
        members = archive.infolist()
        if len(members) != len({member.filename for member in members}):
            raise ValueError("Duplicate Excel package entries")
        if sum(member.file_size for member in members) > MAX_WORKBOOK_EXPANDED_BYTES:
            raise ValueError("Expanded workbook exceeds the extraction limit")
        declarations = read_xml(archive, "[Content_Types].xml")
        if declarations.tag != f"{CONTENT_TYPES}Types" or not any(
            part.get("ContentType") == XLSX_MAIN_TYPE
            for part in declarations.findall(f"{CONTENT_TYPES}Override")
        ):
            raise ValueError("Missing supported Excel workbook part")


def append_workbook_text(output: bytearray, value: str) -> None:
    encoded = value.replace("\x00", "").encode("utf-8")
    if len(output) + len(encoded) + 1 > MAX_TEXT_BYTES:
        raise ValueError("Extracted text exceeds the index limit")
    output.extend(encoded)
    output.append(10)


def extract_xlsx(payload: bytes) -> bytes:
    from openpyxl import load_workbook  # type: ignore[import-untyped]

    validate_workbook_package(payload)
    workbook = load_workbook(
        BytesIO(payload),
        read_only=True,
        data_only=True,
        keep_links=False,
    )
    try:
        if len(workbook.sheetnames) > MAX_WORKSHEETS:
            raise ValueError("Workbook contains too many sheets")
        output = bytearray()
        row_count = 0
        cell_count = 0
        has_values = False
        for sheet in workbook.worksheets:
            if sheet.sheet_state != "visible":
                continue
            append_workbook_text(output, sheet.title)
            sheet.reset_dimensions()
            for row in sheet.iter_rows(values_only=True):
                row_count += 1
                cell_count += len(row)
                if (
                    row_count > MAX_WORKBOOK_ROWS
                    or cell_count > MAX_WORKBOOK_CELLS
                    or len(row) > MAX_WORKSHEET_COLUMNS
                ):
                    raise ValueError("Workbook exceeds row or cell limits")
                line = " ".join(str(cell) for cell in row if cell is not None)
                if line.strip():
                    append_workbook_text(output, line)
                    has_values = True
        if not has_values:
            raise ValueError("No searchable values in visible worksheets")
        return bytes(output)
    finally:
        workbook.close()


def main() -> int:
    resource.setrlimit(resource.RLIMIT_CPU, (4, 5))
    if sys.platform.startswith("linux"):
        memory_limit = 256 * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (memory_limit, memory_limit))
    try:
        payload = sys.stdin.buffer.read(MAX_BINARY_BYTES + 1)
        if len(payload) > MAX_BINARY_BYTES:
            return 1
        extract = {
            "application/pdf": extract_pdf,
            DOCX_MEDIA: extract_docx,
            XLSX_MEDIA: extract_xlsx,
        }[sys.argv[1]]
        extracted = extract(payload)
    except Exception:
        # Parser errors can include data from the upload.
        return 1
    sys.stdout.buffer.write(extracted)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
