"""Conversión (Docling) + chunking + embeddings de un documento."""
import logging
from dataclasses import dataclass
from functools import lru_cache
from io import BytesIO
from pathlib import Path

from .config import settings
from . import llm

log = logging.getLogger(__name__)


@dataclass
class Chunk:
    index: int
    text: str            # texto original del fragmento (lo que se muestra/cita)
    embed_text: str      # texto contextualizado con títulos (lo que se embebe)
    headings: str
    page_start: int | None
    page_end: int | None


@dataclass
class ParsedDocument:
    markdown: str
    num_pages: int
    chunks: list[Chunk]


@lru_cache(maxsize=1)
def _converter():
    # Imports diferidos: Docling es pesado y solo lo necesita el worker.
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions, TesseractCliOcrOptions
    from docling.document_converter import DocumentConverter, PdfFormatOption

    pdf_opts = PdfPipelineOptions(do_ocr=True, do_table_structure=True)
    # Docling detecta qué páginas son imagen y solo esas pasan por OCR.
    pdf_opts.ocr_options = TesseractCliOcrOptions(lang=["spa", "eng"])
    return DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=pdf_opts)})


@lru_cache(maxsize=1)
def _chunker():
    from docling.chunking import HybridChunker
    from docling_core.transforms.chunker.tokenizer.huggingface import HuggingFaceTokenizer
    from transformers import AutoTokenizer

    tokenizer = HuggingFaceTokenizer(
        tokenizer=AutoTokenizer.from_pretrained(settings.tokenizer_model),
        max_tokens=settings.chunk_max_tokens,
    )
    return HybridChunker(tokenizer=tokenizer, merge_peers=True)


def convert(path: Path, filename: str):
    """Devuelve un DoclingDocument. Los .txt se tratan como Markdown."""
    if Path(filename).suffix.lower() == ".txt":
        from docling_core.types.io import DocumentStream

        source = DocumentStream(name=f"{Path(filename).stem}.md", stream=BytesIO(path.read_bytes()))
    else:
        source = path
    return _converter().convert(source).document


def chunk(doc) -> list[Chunk]:
    chunker = _chunker()
    out: list[Chunk] = []
    for i, ch in enumerate(chunker.chunk(dl_doc=doc)):
        text = (ch.text or "").strip()
        if not text:
            continue
        pages = sorted({p.page_no for item in ch.meta.doc_items for p in (item.prov or [])})
        out.append(
            Chunk(
                index=len(out),
                text=text,
                embed_text=chunker.contextualize(chunk=ch),
                headings=" > ".join(ch.meta.headings or []),
                page_start=pages[0] if pages else None,
                page_end=pages[-1] if pages else None,
            )
        )
    return out


def parse(path: Path, filename: str) -> ParsedDocument:
    doc = convert(path, filename)
    chunks = chunk(doc)
    if not chunks:
        raise ValueError("No se pudo extraer texto del documento (¿escaneo ilegible o archivo vacío?)")
    return ParsedDocument(markdown=doc.export_to_markdown(), num_pages=len(doc.pages), chunks=chunks)


def embed_chunks(chunks: list[Chunk]) -> list[list[float]]:
    return llm.embed([c.embed_text for c in chunks])
