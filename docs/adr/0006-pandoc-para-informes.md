# 0006 — Pandoc para generar informes

## Estado

Aceptada.

## Contexto

`POST /reports` tiene que entregar un documento descargable en varios
formatos (`docx`, `odt`, `html`, `md`) a partir de contenido generado por un
LLM. Generar cada formato con una librería específica (python-docx para
Word, odfpy para ODT, etc.) significaría mantener una plantilla de
renderizado distinta por formato y mantener el LLM atado a la estructura
de cada librería.

## Decisión

El LLM siempre escribe el informe en Markdown estructurado (título con `#`,
secciones con `##`, listas, tablas, sección final `## Fuentes`). Una sola
llamada a Pandoc (`backend/app/reports.py: render`) convierte ese Markdown
al formato pedido:

```bash
pandoc --from markdown --to {fmt} --standalone -o out.{fmt}
```

Para `docx` se puede pasar un `--reference-doc` con una plantilla `.docx`
de referencia (`REPORT_TEMPLATE`) para aplicar estilos corporativos
(tipografías, logo, márgenes) sin tocar el contenido generado. El formato
`md` se guarda directo, sin pasar por Pandoc.

## Consecuencias

- Agregar un nuevo formato de salida que Pandoc soporte (por ejemplo PDF vía
  Typst, planeado fuera del MVP) no requiere cambiar cómo el LLM genera
  contenido, solo el valor de `--to` y eventualmente una plantilla.
- El LLM se enfoca en redactar contenido y estructura, no en marcado
  específico de un formato binario.
- El proceso de conversión corre en el mismo contenedor del backend
  (`pandoc` instalado en `backend/Dockerfile` junto con LibreOffice para
  `.doc` legacy en la ingesta), con un timeout de 120s para evitar que un
  documento problemático cuelgue la generación del informe.
- Un Markdown mal formado por el LLM (por ejemplo, con bloques de código
  envolviendo todo el documento) puede romper la conversión; por eso
  `_clean_markdown` saca el cercado de código si el LLM lo agregó pese a
  las instrucciones.
