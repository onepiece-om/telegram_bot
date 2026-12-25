"""Bounded PDF text helper for Linux. No files are written."""

if __name__ == "__main__":
    import io
    import resource
    import sys

    resource.setrlimit(resource.RLIMIT_CPU, (4, 5))
    resource.setrlimit(resource.RLIMIT_AS, (384 * 1024 * 1024, 384 * 1024 * 1024))
    from pypdf import PdfReader

    doc = PdfReader(io.BytesIO(sys.stdin.buffer.read(6_000_001)))
    for i, page in enumerate(doc.pages):
        if i >= 8:
            break
        line = " ".join((page.extract_text() or "").split())
        if line:
            print(f"Page {i + 1}\n{line[:3600]}\n")
