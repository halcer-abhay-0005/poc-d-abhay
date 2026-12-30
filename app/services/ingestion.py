import asyncio
import bisect
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from langchain_community.document_loaders import Docx2txtLoader, PyMuPDFLoader
from langchain_text_splitters import RecursiveCharacterTextSplitter
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db.models import Clause, ClauseChunk, Contract
from app.providers.base import EmbeddingProvider, EmbeddingProviderError
from app.services.storage import FileStorage

HEADING_RE = re.compile(
    r"^(?:(?P<label>\d+(?:\.\d+)+)\b[^\n]*"
    r"|(?P<label2>Article\s+\d+[A-Za-z]?|Exhibit\s+[A-Z]|SCHEDULE\s+[A-Z0-9]+)"
    r"[.:\s\u2014\u2013-]*(?:\n|$))",
    re.MULTILINE,
)


class IngestionError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class PageRange:
    start: int
    end: int
    page: int


@dataclass
class ClauseDraft:
    clause_index: int
    section_label: str | None
    text: str
    page_start: int
    page_end: int
    char_start: int
    char_end: int


@dataclass
class ChunkDraft:
    clause_index: int
    chunk_index: int
    text: str
    page_start: int
    page_end: int
    char_start: int
    char_end: int
    token_count: int
    embed_text: str


@dataclass
class IngestionResult:
    clauses: int
    chunks: int
    page_count: int
    cached: bool


@lru_cache(maxsize=1)
def _encoder():
    import tiktoken

    return tiktoken.get_encoding("cl100k_base")


def normalize_page_text(raw: str) -> str:
    raw = raw.replace("\r\n", "\n").replace("\r", "\n")
    raw = re.sub(r"-\n(?=[a-z])", "", raw)
    lines: list[str] = []
    for line in raw.split("\n"):
        cleaned = re.sub(r"[ \t]+", " ", line).strip()
        if cleaned:
            lines.append(cleaned)
    return "\n".join(lines)


def build_canonical_text(pages: list[str]) -> tuple[str, list[PageRange]]:
    parts: list[str] = []
    ranges: list[PageRange] = []
    pos = 0
    for page_number, raw in enumerate(pages, start=1):
        normalized = normalize_page_text(raw)
        if not normalized:
            continue
        if parts:
            parts.append("\n")
            pos += 1
        start = pos
        parts.append(normalized)
        pos += len(normalized)
        ranges.append(PageRange(start=start, end=pos, page=page_number))
    return "".join(parts), ranges


def page_for_offset(ranges: list[PageRange], offset: int) -> int:
    if not ranges:
        return 1
    starts = [r.start for r in ranges]
    index = bisect.bisect_right(starts, offset) - 1
    if index < 0:
        return ranges[0].page
    current = ranges[index]
    if offset < current.end:
        return current.page
    if index + 1 < len(ranges):
        return ranges[index + 1].page
    return current.page


def split_clauses(
    canonical_text: str,
    ranges: list[PageRange],
    chunk_size: int = 400,
    chunk_overlap: int = 60,
) -> list[ClauseDraft]:
    matches = list(HEADING_RE.finditer(canonical_text))
    spans: list[tuple[int, int, str | None]] = []
    if matches:
        first_start = matches[0].start()
        if canonical_text[:first_start].strip():
            spans.append((0, first_start, None))
        for index, match in enumerate(matches):
            end = matches[index + 1].start() if index + 1 < len(matches) else len(canonical_text)
            spans.append((match.start(), end, match.group("label") or match.group("label2")))
    else:
        splitter = RecursiveCharacterTextSplitter.from_tiktoken_encoder(
            encoding_name="cl100k_base",
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
            separators=["\n\n", "\n", ". ", " ", ""],
        )
        cursor = 0
        for piece in splitter.split_text(canonical_text):
            start = canonical_text.find(piece, cursor)
            if start < 0:
                start = cursor
            end = start + len(piece)
            spans.append((start, end, None))
            cursor = max(start + 1, end - 60)

    drafts: list[ClauseDraft] = []
    for index, (raw_start, raw_end, label) in enumerate(spans):
        segment = canonical_text[raw_start:raw_end]
        stripped_leading = len(segment) - len(segment.lstrip())
        segment_clean = segment.strip()
        if not segment_clean:
            continue
        char_start = raw_start + stripped_leading
        char_end = char_start + len(segment_clean)
        drafts.append(
            ClauseDraft(
                clause_index=len(drafts),
                section_label=label,
                text=segment_clean,
                page_start=page_for_offset(ranges, char_start),
                page_end=page_for_offset(ranges, char_end - 1),
                char_start=char_start,
                char_end=char_end,
            )
        )
    return drafts


def chunk_clauses(
    drafts: list[ClauseDraft],
    ranges: list[PageRange],
    chunk_size: int = 400,
    chunk_overlap: int = 60,
) -> list[ChunkDraft]:
    splitter = RecursiveCharacterTextSplitter.from_tiktoken_encoder(
        encoding_name="cl100k_base",
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        separators=["\n\n", "\n", ". ", " ", ""],
    )
    encoder = _encoder()
    chunks: list[ChunkDraft] = []
    for draft in drafts:
        pieces = splitter.split_text(draft.text) or [draft.text]
        search_cursor = 0
        for chunk_index, piece in enumerate(pieces):
            local_start = draft.text.find(piece, search_cursor)
            if local_start < 0:
                local_start = search_cursor
            search_cursor = max(local_start + 1, local_start + len(piece) - 120)
            char_start = draft.char_start + local_start
            char_end = min(draft.char_start + len(draft.text), char_start + len(piece))
            if char_end <= char_start:
                char_end = char_start + 1
            token_count = max(1, len(encoder.encode(piece)))
            embed_text = f"{draft.section_label}\n{piece}" if draft.section_label else piece
            chunks.append(
                ChunkDraft(
                    clause_index=draft.clause_index,
                    chunk_index=chunk_index,
                    text=piece,
                    page_start=page_for_offset(ranges, char_start),
                    page_end=page_for_offset(ranges, max(char_start, char_end - 1)),
                    char_start=char_start,
                    char_end=char_end,
                    token_count=token_count,
                    embed_text=embed_text,
                )
            )
    return chunks


def convert_docx_to_canonical_pdf(original: Path, target: Path) -> Path:
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if soffice is None:
        raise IngestionError(
            "docx_conversion_unavailable",
            "LibreOffice is required to convert DOCX contracts to canonical PDF.",
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as profile, tempfile.TemporaryDirectory() as outdir:
        result = subprocess.run(
            [
                soffice,
                f"-env:UserInstallation=file://{profile}",
                "--headless",
                "--convert-to",
                "pdf",
                "--outdir",
                outdir,
                str(original),
            ],
            capture_output=True,
            text=True,
            timeout=180,
        )
        if result.returncode != 0:
            raise IngestionError("docx_conversion_failed", "DOCX to PDF conversion failed.")
        produced = Path(outdir) / (original.stem + ".pdf")
        if not produced.exists():
            raise IngestionError("docx_conversion_failed", "DOCX to PDF conversion produced no file.")
        shutil.move(str(produced), str(target))
    return target


def _load_pages(canonical_path: Path) -> list[str]:
    loader = PyMuPDFLoader(str(canonical_path))
    documents = loader.load()
    documents.sort(key=lambda d: int(d.metadata.get("page", 0)))
    return [doc.page_content or "" for doc in documents]


def _sanity_check_docx(original_path: Path) -> None:
    try:
        documents = Docx2txtLoader(str(original_path)).load()
    except Exception as exc:
        raise IngestionError("invalid_docx", "Could not read DOCX document.") from exc
    if not any((doc.page_content or "").strip() for doc in documents):
        raise IngestionError("no_extractable_text", "DOCX document contains no extractable text.")


def extract_canonical_document(canonical_path: Path) -> tuple[str, list[PageRange]]:
    pages = _load_pages(canonical_path)
    return build_canonical_text(pages)


async def ingest_contract(
    session: AsyncSession,
    contract: Contract,
    storage: FileStorage,
    settings: Settings,
    provider: EmbeddingProvider,
    *,
    force: bool = False,
) -> IngestionResult:
    from sqlalchemy import func

    if not force:
        existing = await session.scalar(
            select(func.count())
            .select_from(ClauseChunk)
            .where(
                ClauseChunk.contract_id == contract.id,
                ClauseChunk.embedding_model == provider.model_name,
            )
        )
        if existing and existing > 0:
            page_count = contract.page_count or 0
            return IngestionResult(clauses=0, chunks=int(existing), page_count=page_count, cached=True)

    if force:
        await session.execute(delete(ClauseChunk).where(ClauseChunk.contract_id == contract.id))
        await session.execute(delete(Clause).where(Clause.contract_id == contract.id))

    is_docx = contract.mime_type.endswith("wordprocessingml.document")
    if is_docx:
        original_path = storage.path_for(contract.storage_key)
        if not original_path.exists():
            raise IngestionError("file_missing", "Original upload is missing.")
        await asyncio.to_thread(_sanity_check_docx, original_path)
        canonical_key = contract.canonical_key or f"canonical/{contract.id}.pdf"
        canonical_path = storage.path_for(canonical_key)
        if not canonical_path.exists() or force:
            await asyncio.to_thread(convert_docx_to_canonical_pdf, original_path, canonical_path)
        contract.canonical_key = canonical_key
    else:
        canonical_path = storage.path_for(contract.canonical_key) if contract.canonical_key else storage.path_for(contract.storage_key)
        if not canonical_path.exists():
            raise IngestionError("file_missing", "Contract file is missing.")

    try:
        pages = await asyncio.to_thread(_load_pages, canonical_path)
    except Exception as exc:
        raise IngestionError("extraction_failed", "Could not extract text from PDF.") from exc
    if not pages:
        raise IngestionError("no_extractable_text", "Document has no pages.")

    canonical_text, ranges = build_canonical_text(pages)
    if not canonical_text.strip():
        raise IngestionError("no_extractable_text", "Document contains no extractable text.")

    drafts = split_clauses(
        canonical_text,
        ranges,
        chunk_size=settings.chunk_size_tokens,
        chunk_overlap=settings.chunk_overlap_tokens,
    )
    if not drafts:
        raise IngestionError("no_clauses", "Could not split the contract into clauses.")

    chunk_drafts = chunk_clauses(
        drafts,
        ranges,
        chunk_size=settings.chunk_size_tokens,
        chunk_overlap=settings.chunk_overlap_tokens,
    )
    vectors: list[list[float]] = []
    batch_size = 32
    try:
        for start in range(0, len(chunk_drafts), batch_size):
            batch = chunk_drafts[start : start + batch_size]
            vectors.extend(await provider.embed([c.embed_text for c in batch]))
    except EmbeddingProviderError as exc:
        raise IngestionError("embedding_failed", str(exc)) from exc
    if len(vectors) != len(chunk_drafts):
        raise IngestionError("embedding_failed", "Embedding provider returned incomplete results.")

    clause_rows: dict[int, Clause] = {}
    for draft in drafts:
        row = Clause(
            contract_id=contract.id,
            clause_index=draft.clause_index,
            section_label=draft.section_label,
            text=draft.text,
            page_start=draft.page_start,
            page_end=draft.page_end,
            char_start=draft.char_start,
            char_end=draft.char_end,
        )
        session.add(row)
        clause_rows[draft.clause_index] = row
    await session.flush()

    for draft, vector in zip(chunk_drafts, vectors, strict=True):
        session.add(
            ClauseChunk(
                clause_id=clause_rows[draft.clause_index].id,
                contract_id=contract.id,
                chunk_index=draft.chunk_index,
                text=draft.text,
                page_start=draft.page_start,
                page_end=draft.page_end,
                char_start=draft.char_start,
                char_end=draft.char_end,
                token_count=draft.token_count,
                embedding=vector,
                embedding_model=provider.model_name,
            )
        )
    contract.page_count = len(pages)
    await session.flush()
    return IngestionResult(clauses=len(drafts), chunks=len(chunk_drafts), page_count=len(pages), cached=False)
