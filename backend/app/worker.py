"""Worker de ingesta: toma documentos 'pending' de Postgres y los procesa.

Usa la propia base como cola (FOR UPDATE SKIP LOCKED), así el MVP no necesita
Redis. Se pueden levantar varios workers en paralelo sin pisarse.
"""
import logging
import signal
import time
from pathlib import Path

import numpy as np

from . import db, ingest
from .config import settings

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("worker")

_running = True


def _stop(*_):
    global _running
    _running = False


CLAIM_SQL = """
UPDATE documents SET status = 'processing', error = NULL, updated_at = now()
WHERE id = (
    SELECT id FROM documents
    WHERE status = 'pending'
    ORDER BY created_at
    FOR UPDATE SKIP LOCKED
    LIMIT 1
)
RETURNING id, filename, storage_path
"""

# Si un worker murió a mitad de un documento, se reencola pasado este tiempo.
REQUEUE_SQL = """
UPDATE documents SET status = 'pending', updated_at = now()
WHERE status = 'processing' AND updated_at < now() - interval '30 minutes'
"""


def claim() -> dict | None:
    with db.pool().connection() as conn:
        conn.execute(REQUEUE_SQL)
        return conn.execute(CLAIM_SQL).fetchone()


def process(job: dict) -> None:
    doc_id = job["id"]
    t0 = time.time()
    log.info("Procesando %s (%s)", job["filename"], doc_id)
    parsed = ingest.parse(Path(job["storage_path"]), job["filename"])
    vectors = ingest.embed_chunks(parsed.chunks)

    with db.pool().connection() as conn, conn.transaction():
        conn.execute("DELETE FROM chunks WHERE document_id = %s", (doc_id,))
        with conn.cursor() as cur:
            cur.executemany(
                """INSERT INTO chunks (document_id, chunk_index, text, headings, page_start, page_end,
                                       embedding, embedding_model)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                [
                    (doc_id, c.index, c.text, c.headings, c.page_start, c.page_end,
                     np.asarray(v, dtype=np.float32), settings.embedding_model)
                    for c, v in zip(parsed.chunks, vectors)
                ],
            )
        conn.execute(
            """UPDATE documents SET status = 'ready', num_pages = %s, num_chunks = %s,
                      markdown = %s, updated_at = now() WHERE id = %s""",
            (parsed.num_pages, len(parsed.chunks), parsed.markdown, doc_id),
        )
    log.info("Listo %s: %d chunks en %.1fs", job["filename"], len(parsed.chunks), time.time() - t0)


def fail(doc_id, err: Exception) -> None:
    with db.pool().connection() as conn:
        conn.execute(
            "UPDATE documents SET status = 'error', error = %s, updated_at = now() WHERE id = %s",
            (f"{type(err).__name__}: {err}"[:2000], doc_id),
        )


def main() -> None:
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    db.init_schema()
    log.info("Worker iniciado")
    while _running:
        job = claim()
        if job is None:
            time.sleep(2)
            continue
        try:
            process(job)
        except Exception as e:  # noqa: BLE001 - registramos cualquier error en el documento
            log.exception("Error procesando %s", job["id"])
            fail(job["id"], e)


if __name__ == "__main__":
    main()
