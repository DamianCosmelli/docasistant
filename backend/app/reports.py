"""Generación de documentos descargables (informes, resúmenes) a partir de la biblioteca.

El LLM produce Markdown estructurado y Pandoc lo convierte al formato final,
opcionalmente con una plantilla .docx corporativa (REPORT_TEMPLATE).
"""
import re
import subprocess
from pathlib import Path
from uuid import UUID

from . import chat, db, retrieval
from .config import settings
from . import llm

REPORT_TASK = """Redactá un documento profesional en formato Markdown según el pedido del usuario.
Requisitos de formato:
- La primera línea es el título con un solo '#'.
- Usá secciones con '##', listas y tablas Markdown cuando aporten claridad.
- Incluí al final una sección '## Fuentes' con los documentos utilizados.
- No uses bloques de código ni texto fuera del documento.
- Basate solo en el contenido provisto; si falta información, indicalo explícitamente.
Pedido del usuario: {instruction}"""

FORMATS = {"docx", "md", "html", "odt"}


def _clean_markdown(text: str) -> str:
    text = text.strip()
    fence = re.match(r"^```(?:markdown|md)?\s*\n(.*)\n```$", text, re.DOTALL)
    return fence.group(1).strip() if fence else text


def _title(markdown: str, fallback: str) -> str:
    m = re.search(r"^#\s+(.+)$", markdown, re.MULTILINE)
    return (m.group(1) if m else fallback).strip()[:200]


def _slug(text: str) -> str:
    s = re.sub(r"[^\w\s-]", "", text, flags=re.UNICODE).strip().lower()
    return re.sub(r"[\s_-]+", "_", s)[:60] or "informe"


def _content_from_library(instruction: str, doc_ids: list[UUID] | None, model: str) -> tuple[str, list[UUID]]:
    task = REPORT_TASK.format(instruction=instruction)
    try:
        docs = chat.resolve_scope(doc_ids)
        sections = chat._document_texts(docs)
        return chat.summarize_text(sections, model, task), [d["id"] for d in docs]
    except chat.ScopeError:
        if doc_ids:
            raise
    # Biblioteca grande sin selección: informe basado en los fragmentos más relevantes.
    hits = retrieval.search(instruction, None, k=settings.top_k * 3)
    if not hits:
        raise chat.ScopeError("No encontré contenido relacionado con el pedido en la biblioteca.")
    context = "\n\n".join(
        f"[{h['filename']} {retrieval.page_label(h)}]\n{h['text']}" for h in hits
    )
    text = llm.chat([{"role": "system", "content": task}, {"role": "user", "content": context}], model=model)
    return text, sorted({h["document_id"] for h in hits}, key=str)


def render(markdown: str, out_path: Path, fmt: str) -> None:
    if fmt == "md":
        out_path.write_text(markdown, encoding="utf-8")
        return
    cmd = ["pandoc", "--from", "markdown", "--to", fmt, "--standalone", "-o", str(out_path)]
    if fmt == "docx" and settings.report_template and Path(settings.report_template).exists():
        cmd += ["--reference-doc", settings.report_template]
    subprocess.run(cmd, input=markdown.encode("utf-8"), check=True, capture_output=True, timeout=120)


def generate(instruction: str, doc_ids: list[UUID] | None, model: str, fmt: str = "docx") -> dict:
    if fmt not in FORMATS:
        raise ValueError(f"Formato no soportado: {fmt}. Opciones: {sorted(FORMATS)}")
    raw, used_ids = _content_from_library(instruction, doc_ids, model)
    markdown = _clean_markdown(raw)
    title = _title(markdown, instruction)

    out_dir = Path(settings.data_dir) / "reports"
    out_dir.mkdir(parents=True, exist_ok=True)
    with db.pool().connection() as conn:
        row = conn.execute(
            """INSERT INTO reports (title, instruction, document_ids, model, format, storage_path)
               VALUES (%s, %s, %s, %s, %s, '') RETURNING id""",
            (title, instruction, list(used_ids), model, fmt),
        ).fetchone()
        out_path = out_dir / f"{_slug(title)}_{str(row['id'])[:8]}.{fmt}"
        render(markdown, out_path, fmt)
        conn.execute("UPDATE reports SET storage_path = %s WHERE id = %s", (str(out_path), row["id"]))
    return {"id": str(row["id"]), "title": title, "format": fmt, "filename": out_path.name,
            "markdown": markdown}
