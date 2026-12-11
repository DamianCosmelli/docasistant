# 0007 — Deduplicación por SHA-256

## Estado

Aceptada.

## Contexto

Procesar un documento es costoso (Docling, OCR, chunking, embeddings).
Si el mismo archivo se sube dos veces (por accidente, o porque varios
usuarios cargan el mismo contrato), reprocesarlo desperdicia tiempo y
cómputo, y deja duplicados en la biblioteca que compiten entre sí en la
búsqueda híbrida.

Detectar duplicados por nombre de archivo no sirve: el mismo archivo puede
subirse con otro nombre, o nombres distintos pueden coincidir por
casualidad.

## Decisión

Al subir un archivo, la API calcula su SHA-256 y lo guarda en
`documents.sha256` con una restricción `UNIQUE` (ver
[schema.sql](../../backend/app/schema.sql)). Un archivo con el mismo
contenido exacto que uno ya existente no vuelve a encolarse ni a
reprocesarse.

## Consecuencias

- Subir el mismo archivo dos veces no duplica trabajo del worker ni
  resultados en la búsqueda.
- La deduplicación es por contenido exacto, no por similitud: dos versiones
  ligeramente distintas del mismo documento (una página más, un typo
  corregido) se tratan como documentos distintos. Esto es intencional para
  el MVP: resolverlo requeriría una noción de versionado de documentos,
  fuera de alcance (ver "Fuera del MVP" en el README).
- La restricción vive en la base (`UNIQUE`), no solo en la capa de
  aplicación, así que es imposible insertar un duplicado aunque dos
  requests de subida lleguen en paralelo.
