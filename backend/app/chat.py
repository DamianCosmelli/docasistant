"""Lógica de conversación: modo consulta (RAG con citas) y modo resumen (map-reduce)."""
import re
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID

from . import db, llm, retrieval
from .config import context_budget, settings

QA_SYSTEM = """Sos un asistente que responde preguntas sobre documentos de una biblioteca.
Reglas:
- Usá EXCLUSIVAMENTE la información de los fragmentos provistos.
- Citá cada afirmación con el número del fragmento entre corchetes, por ejemplo [2].
- Si los fragmentos no alcanzan para responder, decilo claramente y no inventes.
- Respondé en el mismo idioma que la pregunta, de forma clara y concisa."""

MAP_SYSTEM = """Resumí el siguiente fragmento de un documento. Conservá cifras, fechas, nombres,
obligaciones y conclusiones relevantes. No agregues información que no esté en el texto."""

REDUCE_SYSTEM = """Vas a recibir resúmenes parciales de uno o más documentos, en orden.
Integralos en un único resultado coherente, sin repetir información y sin inventar datos."""

SUMMARY_KEYWORDS = re.compile(r"\b(resum\w*|sintetiz\w*|s[ií]ntesis|summar\w*|overview)\b", re.IGNORECASE)


class ScopeError(ValueError):
    """El alcance pedido no es válido para la operación."""


def detect_mode(question: str) -> str:
    return "summary" if SUMMARY_KEYWORDS.search(question) else "qa"


# ---------------------------------------------------------------- consulta (RAG)

def answer(question: str, doc_ids: list[UUID] | None, model: str, history: list[dict] | None = None) -> dict:
    hits = retrieval.search(question, doc_ids)
    if not hits:
        return {
            "mode": "qa",
            "answer": "No encontré información relacionada en los documentos seleccionados.",
            "sources": [],
        }

    blocks, sources = [], []
    for i, h in enumerate(hits, start=1):
        loc = " · ".join(x for x in (h["filename"], retrieval.page_label(h), h["headings"]) if x)
        blocks.append(f"[{i}] ({loc})\n{h['text']}")
        sources.append({
            "n": i,
            "document_id": str(h["document_id"]),
            "filename": h["filename"],
            "pages": retrieval.page_label(h),
            "headings": h["headings"],
            "excerpt": h["text"][:300],
        })

    messages = [{"role": "system", "content": QA_SYSTEM}]
    messages += [m for m in (history or [])[-6:] if m.get("role") in ("user", "assistant")]
    messages.append({
        "role": "user",
        "content": "Fragmentos:\n\n" + "\n\n".join(blocks) + f"\n\nPregunta: {question}",
    })
    return {"mode": "qa", "answer": llm.chat(messages, model=model), "sources": sources}


# ---------------------------------------------------------------- resumen (documento completo)

def resolve_scope(doc_ids: list[UUID] | None) -> list[dict]:
    """Documentos listos a resumir. Sin selección, solo se admite si la biblioteca es chica."""
    with db.pool().connection() as conn:
        if doc_ids:
            docs = conn.execute(
                "SELECT id, filename FROM documents WHERE status = 'ready' AND id = ANY(%s) ORDER BY created_at",
                (list(doc_ids),),
            ).fetchall()
        else:
            docs = conn.execute(
                "SELECT id, filename FROM documents WHERE status = 'ready' ORDER BY created_at"
            ).fetchall()
    if not docs:
        raise ScopeError("No hay documentos listos en el alcance seleccionado.")
    if len(docs) > settings.max_summary_docs:
        raise ScopeError(
            f"El alcance tiene {len(docs)} documentos; para un resumen completo elegí hasta "
            f"{settings.max_summary_docs}. Para preguntas sobre toda la biblioteca usá el modo consulta."
        )
    return docs


def _document_texts(docs: list[dict]) -> list[str]:
    """Una sección de texto por chunk, en orden, encabezada por el nombre del documento."""
    sections: list[str] = []
    with db.pool().connection() as conn:
        for d in docs:
            rows = conn.execute(
                "SELECT text, headings FROM chunks WHERE document_id = %s ORDER BY chunk_index", (d["id"],)
            ).fetchall()
            for j, r in enumerate(rows):
                prefix = f"### Documento: {d['filename']}\n" if j == 0 else ""
                head = f"[{r['headings']}]\n" if r["headings"] else ""
                sections.append(f"{prefix}{head}{r['text']}")
    return sections


def _batches(sections: list[str], limit: int) -> list[str]:
    out, cur, size = [], [], 0
    for s in sections:
        if cur and size + len(s) > limit:
            out.append("\n\n".join(cur))
            cur, size = [], 0
        cur.append(s[:limit])
        size += len(s)
    if cur:
        out.append("\n\n".join(cur))
    return out


def summarize_text(sections: list[str], model: str, task: str) -> str:
    """Una pasada si entra en el contexto del modelo; si no, map-reduce recursivo."""
    budget = context_budget(model)
    full = "\n\n".join(sections)
    if len(full) <= budget:
        return llm.chat(
            [{"role": "system", "content": task}, {"role": "user", "content": full}], model=model
        )

    batches = _batches(sections, int(budget * 0.8))
    with ThreadPoolExecutor(max_workers=settings.map_workers) as pool:
        partials = list(pool.map(
            lambda b: llm.chat([{"role": "system", "content": MAP_SYSTEM}, {"role": "user", "content": b}],
                               model=model),
            batches,
        ))

    # Reducción por niveles mientras los parciales no entren juntos.
    while len("\n\n".join(partials)) > budget and len(partials) > 1:
        groups = _batches(partials, int(budget * 0.8))
        partials = [
            llm.chat([{"role": "system", "content": REDUCE_SYSTEM}, {"role": "user", "content": g}], model=model)
            for g in groups
        ]

    return llm.chat(
        [
            {"role": "system", "content": f"{REDUCE_SYSTEM}\n\nTarea final:\n{task}"},
            {"role": "user", "content": "\n\n---\n\n".join(partials)},
        ],
        model=model,
    )


def summarize(question: str, doc_ids: list[UUID] | None, model: str) -> dict:
    docs = resolve_scope(doc_ids)
    task = (
        "Generá un resumen ejecutivo del contenido, en el idioma del pedido del usuario, con: "
        "propósito del documento, puntos clave, cifras/fechas relevantes y conclusiones. "
        f"Pedido del usuario: {question}"
    )
    text = summarize_text(_document_texts(docs), model, task)
    sources = [{"n": i, "document_id": str(d["id"]), "filename": d["filename"], "pages": "", "headings": "",
                "excerpt": ""} for i, d in enumerate(docs, start=1)]
    return {"mode": "summary", "answer": text, "sources": sources}
