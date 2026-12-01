"""Read a bounded PDF or DOCX from stdin and write its searchable text to stdout."""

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


def main() -> int:
    resource.setrlimit(resource.RLIMIT_CPU, (4, 5))
    if sys.platform.startswith("linux"):
        memory_limit = 256 * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (memory_limit, memory_limit))
    try:
        payload = sys.stdin.buffer.read(MAX_BINARY_BYTES + 1)
        if len(payload) > MAX_BINARY_BYTES:
            return 1
        extract = {"application/pdf": extract_pdf, DOCX_MEDIA: extract_docx}[
            sys.argv[1]
        ]
        extracted = extract(payload)
    except Exception:
        # Parser errors can include data from the upload.
        return 1
    sys.stdout.buffer.write(extracted)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
