"""API HTTP de Document AI Assistant."""
import hashlib
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from uuid import UUID

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from psycopg.errors import UniqueViolation
from pydantic import BaseModel, Field

from . import chat, db, llm, reports
from .config import ALLOWED_EXTENSIONS, settings


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init_schema()
    (Path(settings.data_dir) / "uploads").mkdir(parents=True, exist_ok=True)
    yield


app = FastAPI(title="Document AI Assistant", version="0.1.0", lifespan=lifespan)

DOC_COLUMNS = "id, filename, mime, size_bytes, status, error, num_pages, num_chunks, created_at, updated_at"


# ---------------------------------------------------------------- utilidades

@app.get("/health")
def health():
    with db.pool().connection() as conn:
        conn.execute("SELECT 1")
    return {"status": "ok"}


@app.get("/models")
def models():
    try:
        return {"models": llm.list_models(), "default": settings.default_chat_model}
    except Exception:  # noqa: BLE001 - el gateway puede no estar listo
        return {"models": [settings.default_chat_model], "default": settings.default_chat_model}


# ---------------------------------------------------------------- documentos

@app.post("/documents", status_code=202)
async def upload_document(file: UploadFile = File(...)):
    filename = Path(file.filename or "documento").name
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(415, f"Formato no soportado ({ext}). Permitidos: {sorted(ALLOWED_EXTENSIONS)}")

    max_bytes = settings.max_upload_mb * 1024 * 1024
    data = await file.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise HTTPException(413, f"El archivo supera {settings.max_upload_mb} MB")
    if not data:
        raise HTTPException(400, "El archivo está vacío")

    sha = hashlib.sha256(data).hexdigest()
    with db.pool().connection() as conn:
        existing = conn.execute(f"SELECT {DOC_COLUMNS} FROM documents WHERE sha256 = %s", (sha,)).fetchone()
        if existing:
            return {**existing, "duplicate": True}

        path = Path(settings.data_dir) / "uploads" / f"{sha}{ext}"
        path.write_bytes(data)
        try:
            row = conn.execute(
                f"""INSERT INTO documents (filename, mime, sha256, size_bytes, storage_path)
                    VALUES (%s, %s, %s, %s, %s) RETURNING {DOC_COLUMNS}""",
                (filename, file.content_type, sha, len(data), str(path)),
            ).fetchone()
        except UniqueViolation:  # subida concurrente del mismo archivo
            conn.rollback()
            row = conn.execute(f"SELECT {DOC_COLUMNS} FROM documents WHERE sha256 = %s", (sha,)).fetchone()
            return {**row, "duplicate": True}
    return {**row, "duplicate": False}


@app.get("/documents")
def list_documents():
    with db.pool().connection() as conn:
        return conn.execute(f"SELECT {DOC_COLUMNS} FROM documents ORDER BY created_at DESC").fetchall()


@app.get("/documents/{doc_id}")
def get_document(doc_id: UUID):
    with db.pool().connection() as conn:
        row = conn.execute(f"SELECT {DOC_COLUMNS} FROM documents WHERE id = %s", (doc_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Documento no encontrado")
    return row


@app.get("/documents/{doc_id}/markdown")
def get_document_markdown(doc_id: UUID):
    with db.pool().connection() as conn:
        row = conn.execute("SELECT filename, markdown FROM documents WHERE id = %s", (doc_id,)).fetchone()
    if not row or row["markdown"] is None:
        raise HTTPException(404, "Documento no encontrado o aún no procesado")
    return row


@app.post("/documents/{doc_id}/reprocess", status_code=202)
def reprocess_document(doc_id: UUID):
    with db.pool().connection() as conn:
        row = conn.execute(
            f"""UPDATE documents SET status = 'pending', error = NULL, updated_at = now()
                WHERE id = %s AND status IN ('ready', 'error') RETURNING {DOC_COLUMNS}""",
            (doc_id,),
        ).fetchone()
    if not row:
        raise HTTPException(409, "El documento no existe o se está procesando")
    return row


@app.delete("/documents/{doc_id}", status_code=204)
def delete_document(doc_id: UUID):
    with db.pool().connection() as conn:
        row = conn.execute(
            "DELETE FROM documents WHERE id = %s RETURNING storage_path", (doc_id,)
        ).fetchone()
    if not row:
        raise HTTPException(404, "Documento no encontrado")
    Path(row["storage_path"]).unlink(missing_ok=True)


# ---------------------------------------------------------------- chat

class Message(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class ChatRequest(BaseModel):
    question: str = Field(min_length=1)
    doc_ids: list[UUID] | None = None
    model: str | None = None
    mode: Literal["auto", "qa", "summary"] = "auto"
    history: list[Message] = []


@app.post("/chat")
def chat_endpoint(req: ChatRequest):
    model = req.model or settings.default_chat_model
    mode = chat.detect_mode(req.question) if req.mode == "auto" else req.mode
    try:
        if mode == "summary":
            return chat.summarize(req.question, req.doc_ids, model)
        return chat.answer(req.question, req.doc_ids, model, [m.model_dump() for m in req.history])
    except chat.ScopeError as e:
        raise HTTPException(422, str(e)) from e


# ---------------------------------------------------------------- informes

class ReportRequest(BaseModel):
    instruction: str = Field(min_length=3)
    doc_ids: list[UUID] | None = None
    model: str | None = None
    format: Literal["docx", "md", "html", "odt"] = "docx"


@app.post("/reports", status_code=201)
def create_report(req: ReportRequest):
    try:
        return reports.generate(req.instruction, req.doc_ids, req.model or settings.default_chat_model, req.format)
    except chat.ScopeError as e:
        raise HTTPException(422, str(e)) from e


@app.get("/reports")
def list_reports():
    with db.pool().connection() as conn:
        return conn.execute(
            "SELECT id, title, instruction, document_ids, model, format, created_at FROM reports ORDER BY created_at DESC"
        ).fetchall()


@app.get("/reports/{report_id}/download")
def download_report(report_id: UUID):
    with db.pool().connection() as conn:
        row = conn.execute("SELECT storage_path FROM reports WHERE id = %s", (report_id,)).fetchone()
    if not row or not Path(row["storage_path"]).exists():
        raise HTTPException(404, "Informe no encontrado")
    path = Path(row["storage_path"])
    return FileResponse(path, filename=path.name)
