"""Búsqueda híbrida: vectores (pgvector) + texto completo en español, fusionados con RRF."""
from uuid import UUID

import numpy as np

from . import db, llm
from .config import settings

HYBRID_SQL = """
WITH vec AS (
    SELECT c.id, row_number() OVER (ORDER BY c.embedding <=> %(emb)s) AS r
    FROM chunks c JOIN documents d ON d.id = c.document_id
    WHERE d.status = 'ready'
      AND (%(doc_ids)s::uuid[] IS NULL OR c.document_id = ANY(%(doc_ids)s::uuid[]))
    ORDER BY c.embedding <=> %(emb)s
    LIMIT %(n)s
),
kw AS (
    SELECT c.id, row_number() OVER (ORDER BY ts_rank_cd(c.tsv, q) DESC) AS r
    FROM chunks c
    JOIN documents d ON d.id = c.document_id
    CROSS JOIN websearch_to_tsquery('spanish', %(q)s) AS q
    WHERE d.status = 'ready' AND c.tsv @@ q
      AND (%(doc_ids)s::uuid[] IS NULL OR c.document_id = ANY(%(doc_ids)s::uuid[]))
    ORDER BY ts_rank_cd(c.tsv, q) DESC
    LIMIT %(n)s
),
fused AS (
    SELECT id, sum(1.0 / (60 + r)) AS score
    FROM (SELECT id, r FROM vec UNION ALL SELECT id, r FROM kw) u
    GROUP BY id
)
SELECT c.id, c.document_id, d.filename, c.chunk_index, c.text, c.headings,
       c.page_start, c.page_end, f.score
FROM fused f
JOIN chunks c ON c.id = f.id
JOIN documents d ON d.id = c.document_id
ORDER BY f.score DESC
LIMIT %(k)s
"""


def search(query: str, doc_ids: list[UUID] | None = None, k: int | None = None) -> list[dict]:
    emb = np.asarray(llm.embed([query])[0], dtype=np.float32)
    params = {
        "emb": emb,
        "q": query,
        "doc_ids": doc_ids or None,
        "n": settings.candidates,
        "k": k or settings.top_k,
    }
    with db.pool().connection() as conn:
        return conn.execute(HYBRID_SQL, params).fetchall()


def page_label(hit: dict) -> str:
    ps, pe = hit.get("page_start"), hit.get("page_end")
    if ps is None:
        return ""
    return f"p. {ps}" if ps == pe or pe is None else f"pp. {ps}-{pe}"
