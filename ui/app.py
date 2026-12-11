"""Interfaz de chat (Chainlit) de Document AI Assistant.

- Adjuntá archivos con el clip para sumarlos a la biblioteca.
- Elegí modelo, modo y alcance desde el panel de configuración (ícono de engranaje).
- Comandos: /docs, /informe <pedido>, /ayuda
"""
import asyncio
import os
from pathlib import Path

import chainlit as cl
import httpx
from chainlit.input_widget import Select

API_URL = os.getenv("API_URL", "http://api:8000")
POLL_SECONDS = 3
POLL_MAX_SECONDS = 20 * 60
ALL_LIBRARY = "Toda la biblioteca"
MODE_LABELS = {"Automático": "auto", "Consulta (con citas)": "qa", "Resumen completo": "summary"}
FORMATS = ["docx", "md", "odt", "html"]

HELP = """**Cómo usarlo**
- Adjuntá documentos (pdf, docx, doc, md, txt; hasta 10 MB) con el clip. Se procesan en segundo plano.
- Preguntá en lenguaje natural. Si pedís un *resumen*, se usa el documento completo.
- Con el engranaje elegís **modelo** (local o API), **modo** y **alcance** (un documento o toda la biblioteca).

**Comandos**
- `/docs` — listar la biblioteca y su estado
- `/informe <pedido>` — genera un documento descargable. Ej.: `/informe informe ejecutivo de riesgos del contrato`
- `/ayuda` — esta ayuda"""


def api() -> httpx.AsyncClient:
    return httpx.AsyncClient(base_url=API_URL, timeout=httpx.Timeout(900, connect=10))


def _error_detail(resp: httpx.Response) -> str:
    try:
        return resp.json().get("detail", resp.text)
    except ValueError:
        return resp.text


# ---------------------------------------------------------------- configuración

async def refresh_settings(select_doc_id: str | None = None) -> None:
    async with api() as client:
        docs = (await client.get("/documents")).json()
        models = (await client.get("/models")).json()

    ready = [d for d in docs if d["status"] == "ready"]
    scope_map = {ALL_LIBRARY: None}
    for d in ready:
        scope_map[f"{d['filename']} · {d['id'][:8]}"] = d["id"]
    cl.user_session.set("scope_map", scope_map)

    labels = list(scope_map)
    scope_index = 0
    if select_doc_id:
        scope_index = next((i for i, k in enumerate(labels) if scope_map[k] == select_doc_id), 0)
    else:  # mantener la selección actual si sigue existiendo
        current = (cl.user_session.get("settings") or {}).get("scope")
        if current in labels:
            scope_index = labels.index(current)

    model_values = models["models"] or [models["default"]]
    prev = cl.user_session.get("settings") or {}
    model_index = model_values.index(prev["model"]) if prev.get("model") in model_values else (
        model_values.index(models["default"]) if models["default"] in model_values else 0)

    settings = await cl.ChatSettings([
        Select(id="model", label="Modelo (local = on-premise, api = proveedor externo)",
               values=model_values, initial_index=model_index),
        Select(id="mode", label="Modo", values=list(MODE_LABELS),
               initial_index=list(MODE_LABELS).index(prev.get("mode", "Automático"))),
        Select(id="scope", label="Alcance", values=labels, initial_index=scope_index),
        Select(id="format", label="Formato de informes", values=FORMATS,
               initial_index=FORMATS.index(prev.get("format", "docx"))),
    ]).send()
    cl.user_session.set("settings", settings)


def current_options() -> dict:
    s = cl.user_session.get("settings") or {}
    scope_id = (cl.user_session.get("scope_map") or {}).get(s.get("scope"))
    return {
        "model": s.get("model"),
        "mode": MODE_LABELS.get(s.get("mode", "Automático"), "auto"),
        "doc_ids": [scope_id] if scope_id else None,
        "format": s.get("format", "docx"),
    }


@cl.on_chat_start
async def start():
    cl.user_session.set("history", [])
    try:
        await refresh_settings()
    except httpx.HTTPError:
        await cl.Message(content="⚠️ No pude conectar con la API. ¿Está levantado el servicio `api`?").send()
        return
    await cl.Message(content="Hola. Subí documentos o preguntá sobre tu biblioteca.\n\n" + HELP).send()


@cl.on_settings_update
async def on_settings(settings: dict):
    cl.user_session.set("settings", settings)


# ---------------------------------------------------------------- carga de archivos

async def upload_and_wait(element) -> str | None:
    status_msg = cl.Message(content=f"📄 Subiendo **{element.name}**…")
    await status_msg.send()
    async with api() as client:
        with open(element.path, "rb") as fh:
            resp = await client.post("/documents", files={"file": (element.name, fh, element.mime)})
        if resp.status_code >= 400:
            status_msg.content = f"❌ **{element.name}**: {_error_detail(resp)}"
            await status_msg.update()
            return None
        doc = resp.json()
        if doc.get("duplicate"):
            status_msg.content = f"ℹ️ **{element.name}** ya estaba en la biblioteca (estado: {doc['status']})."
            await status_msg.update()
            return doc["id"] if doc["status"] == "ready" else None

        waited = 0
        while waited < POLL_MAX_SECONDS:
            await asyncio.sleep(POLL_SECONDS)
            waited += POLL_SECONDS
            doc = (await client.get(f"/documents/{doc['id']}")).json()
            if doc["status"] == "ready":
                pages = f"{doc['num_pages']} páginas, " if doc.get("num_pages") else ""
                n = doc["num_chunks"]
                status_msg.content = f"✅ **{element.name}** listo ({pages}{n} fragmento{'s' if n != 1 else ''})."
                await status_msg.update()
                return doc["id"]
            if doc["status"] == "error":
                status_msg.content = f"❌ **{element.name}**: {doc['error']}"
                await status_msg.update()
                return None
            label = "procesando (OCR si es escaneado)" if doc["status"] == "processing" else "en cola"
            status_msg.content = f"⏳ **{element.name}**: {label}… {waited}s"
            await status_msg.update()

    status_msg.content = f"⌛ **{element.name}** sigue procesándose. Consultá `/docs` en unos minutos."
    await status_msg.update()
    return None


# ---------------------------------------------------------------- comandos

async def cmd_docs():
    async with api() as client:
        docs = (await client.get("/documents")).json()
    if not docs:
        await cl.Message(content="La biblioteca está vacía. Adjuntá un documento para empezar.").send()
        return
    icon = {"ready": "✅", "processing": "⏳", "pending": "🕒", "error": "❌"}
    lines = ["| | Documento | Páginas | Fragmentos | ID |", "|---|---|---|---|---|"]
    for d in docs:
        lines.append(f"| {icon.get(d['status'], '')} | {d['filename']} | {d['num_pages'] or '-'} | "
                     f"{d['num_chunks'] or '-'} | `{d['id'][:8]}` |")
    await cl.Message(content="\n".join(lines)).send()


async def cmd_report(instruction: str):
    if not instruction:
        await cl.Message(content="Indicá qué querés generar. Ej.: `/informe resumen ejecutivo del contrato`").send()
        return
    opts = current_options()
    msg = cl.Message(content=f"📝 Generando documento ({opts['format']})… puede tardar unos minutos.")
    await msg.send()
    async with api() as client:
        resp = await client.post("/reports", json={
            "instruction": instruction, "doc_ids": opts["doc_ids"], "model": opts["model"],
            "format": opts["format"],
        })
        if resp.status_code >= 400:
            msg.content = f"❌ {_error_detail(resp)}"
            await msg.update()
            return
        report = resp.json()
        file_resp = await client.get(f"/reports/{report['id']}/download")
    file_el = cl.File(name=report["filename"], content=file_resp.content, display="inline")
    preview = report["markdown"][:1500] + ("…" if len(report["markdown"]) > 1500 else "")
    await cl.Message(content=f"**{report['title']}** — listo para descargar.\n\n---\n{preview}",
                     elements=[file_el]).send()


# ---------------------------------------------------------------- chat

def format_sources(result: dict) -> str:
    if not result.get("sources"):
        return ""
    if result["mode"] == "summary":
        return "\n\n**Documentos resumidos:** " + ", ".join(s["filename"] for s in result["sources"])
    lines = [f"- [{s['n']}] {s['filename']}" + (f" ({s['pages']})" if s["pages"] else "")
             + (f" — {s['headings']}" if s["headings"] else "") for s in result["sources"]]
    return "\n\n**Fuentes**\n" + "\n".join(lines)


@cl.on_message
async def on_message(message: cl.Message):
    # 1) Archivos adjuntos
    files = [e for e in (message.elements or []) if getattr(e, "path", None)]
    last_ready = None
    for el in files:
        if Path(el.name).suffix.lower() not in {".pdf", ".docx", ".doc", ".md", ".txt"}:
            await cl.Message(content=f"❌ **{el.name}**: formato no soportado.").send()
            continue
        last_ready = await upload_and_wait(el) or last_ready
    if files:
        await refresh_settings(select_doc_id=last_ready)
        if last_ready:
            await cl.Message(content="El alcance quedó en el último documento cargado (cambialo con el engranaje).").send()

    text = (message.content or "").strip()
    if not text:
        return

    # 2) Comandos
    if text.startswith("/"):
        cmd, _, arg = text.partition(" ")
        if cmd == "/docs":
            return await cmd_docs()
        if cmd == "/informe":
            return await cmd_report(arg.strip())
        if cmd in ("/ayuda", "/help"):
            return await cl.Message(content=HELP).send()

    # 3) Pregunta
    opts = current_options()
    history = cl.user_session.get("history") or []
    async with cl.Step(name="Buscando en la biblioteca", type="retrieval"):
        async with api() as client:
            resp = await client.post("/chat", json={
                "question": text, "doc_ids": opts["doc_ids"], "model": opts["model"],
                "mode": opts["mode"], "history": history[-6:],
            })
    if resp.status_code >= 400:
        await cl.Message(content=f"❌ {_error_detail(resp)}").send()
        return
    result = resp.json()
    await cl.Message(content=result["answer"] + format_sources(result)).send()
    history += [{"role": "user", "content": text}, {"role": "assistant", "content": result["answer"]}]
    cl.user_session.set("history", history[-12:])
