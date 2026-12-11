CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS documents (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    filename      TEXT NOT NULL,
    mime          TEXT,
    sha256        TEXT NOT NULL UNIQUE,
    size_bytes    INTEGER NOT NULL,
    storage_path  TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'pending'
                  CHECK (status IN ('pending', 'processing', 'ready', 'error')),
    error         TEXT,
    num_pages     INTEGER,
    num_chunks    INTEGER,
    markdown      TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS documents_status_idx ON documents (status, created_at);

CREATE TABLE IF NOT EXISTS chunks (
    id               BIGSERIAL PRIMARY KEY,
    document_id      UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    chunk_index      INTEGER NOT NULL,
    text             TEXT NOT NULL,
    headings         TEXT,
    page_start       INTEGER,
    page_end         INTEGER,
    embedding        vector({EMBEDDING_DIM}) NOT NULL,
    embedding_model  TEXT NOT NULL,
    tsv              tsvector GENERATED ALWAYS AS
                     (to_tsvector('spanish', coalesce(headings, '') || ' ' || text)) STORED
);

CREATE INDEX IF NOT EXISTS chunks_doc_idx ON chunks (document_id, chunk_index);
CREATE INDEX IF NOT EXISTS chunks_tsv_idx ON chunks USING GIN (tsv);
CREATE INDEX IF NOT EXISTS chunks_emb_idx ON chunks USING hnsw (embedding vector_cosine_ops);

CREATE TABLE IF NOT EXISTS reports (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    title         TEXT NOT NULL,
    instruction   TEXT NOT NULL,
    document_ids  UUID[] NOT NULL DEFAULT '{}',
    model         TEXT NOT NULL,
    format        TEXT NOT NULL,
    storage_path  TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
