"""Finding the right piece of text before answering. This is called RAG.

1. Cut each document into short pieces.
2. When a question comes in, search for the pieces that match it.
3. Give only those pieces to the AI, so it answers from facts and not from guesses.
"""

import io
import re

from pypdf import PdfReader

from . import db

PIECE = 900
MAX_TEXT = 2_000_000
COMMON = set("a an and are as at be but by can do does for from have how i if in is it me my of on "
             "or our so that the their there they this to was we what when where which who will "
             "with you your".split())


def read_file(name: str, data: bytes) -> str:
    if name.lower().endswith(".pdf"):
        try:
            text = "\n\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages)
        except Exception:
            raise ValueError("That PDF could not be read.") from None
        if not text.strip():
            raise ValueError("That PDF has no text in it. It may be a scan.")
        return text
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError("Use a PDF or a plain text file.") from None


def pieces(text: str) -> list[str]:
    """Join short paragraphs and split long ones, so each piece is about one idea."""
    result, current = [], ""
    for part in re.split(r"\n\s*\n", text.replace("\r", "")):
        part = part.strip()
        while len(part) > PIECE:
            cut = part.rfind(". ", 0, PIECE) + 1 or part.rfind(" ", 0, PIECE)
            cut = cut if cut > 0 else PIECE
            if current:
                result.append(current)
                current = ""
            result.append(part[:cut].strip())
            part = part[cut:].strip()
        if current and len(current) + len(part) > PIECE:
            result.append(current)
            current = part
        elif part:
            current = f"{current}\n\n{part}" if current else part
    return result + [current] if current else result


def add(business_id: int, name: str, text: str) -> int:
    if len(text) > MAX_TEXT:
        raise ValueError("That file is too long.")
    parts = pieces(text)
    if not parts:
        raise ValueError("That file is empty.")
    with db.transaction() as con:
        cur = con.execute("INSERT INTO documents (business_id, name, created_at) VALUES (?, ?, ?)",
                          (business_id, name[:200], db.now()))
        con.executemany("INSERT INTO chunks (text, document_id, business_id) VALUES (?, ?, ?)",
                        [(part, cur.lastrowid, business_id) for part in parts])
    return len(parts)


def remove(business_id: int, document_id: int) -> None:
    with db.transaction() as con:
        if con.execute("DELETE FROM documents WHERE id = ? AND business_id = ?",
                       (document_id, business_id)).rowcount:
            con.execute("DELETE FROM chunks WHERE document_id = ?", (document_id,))


def search(business_id: int, question: str, limit: int = 4) -> list[dict[str, str]]:
    words = [w for w in re.findall(r"\w+", question.lower()) if w not in COMMON][:20]
    if not words:
        return []
    query = " OR ".join(f'"{w}"' for w in words)
    return db.all_rows(
        "SELECT chunks.text, documents.name AS source FROM chunks "
        "JOIN documents ON documents.id = chunks.document_id "
        "WHERE chunks MATCH ? AND chunks.business_id = ? ORDER BY bm25(chunks) LIMIT ?",
        query, business_id, limit)
