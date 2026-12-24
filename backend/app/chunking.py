"""Split text into overlapping chunks that begin and end at sentence boundaries."""

import re

CHUNK_SIZE = 800
OVERLAP = 130
BOUNDARY = re.compile(r"(?<=[.!?])\s+|\n+")


def split_text(text, size=CHUNK_SIZE, overlap=OVERLAP):
    """Return (start, chunk) pairs. Every chunk is an exact slice of the text."""
    cuts = [m.end() for m in BOUNDARY.finditer(text)] + [len(text)]
    chunks = []
    start = 0
    while start < len(text):
        limit = start + size
        fitting = [c for c in cuts if start < c <= limit]
        if fitting:
            end = fitting[-1]
        else:
            # One sentence is longer than a chunk: cut at a space if there is one.
            space = text.rfind(" ", start + 1, limit)
            end = space + 1 if space > start else limit
        if text[start:end].strip():
            chunks.append((start, text[start:end]))
        if end >= len(text):
            break
        # Repeat the last whole sentences that fit inside the overlap, but only if
        # the next sentence still fits too; otherwise the repeat adds nothing new.
        following = next(c for c in cuts if c > end)
        earliest = max(start + 1, end - overlap, following - size)
        start = next((c for c in cuts if earliest <= c < end), end)
    return chunks
