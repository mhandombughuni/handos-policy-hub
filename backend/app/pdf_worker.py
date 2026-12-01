"""Read a bounded PDF from stdin and write its searchable text to stdout."""

import resource
import sys
from io import BytesIO

from pypdf import PdfReader

MAX_PDF_BYTES = 2 * 1024 * 1024
MAX_TEXT_BYTES = 256 * 1024
MAX_PAGES = 100


def extract_text(payload: bytes) -> bytes:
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


def main() -> int:
    resource.setrlimit(resource.RLIMIT_CPU, (4, 5))
    if sys.platform.startswith("linux"):
        memory_limit = 256 * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (memory_limit, memory_limit))
    try:
        payload = sys.stdin.buffer.read(MAX_PDF_BYTES + 1)
        if len(payload) > MAX_PDF_BYTES:
            return 1
        extracted = extract_text(payload)
    except Exception:
        # Parser errors can include data from the upload.
        return 1
    sys.stdout.buffer.write(extracted)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
