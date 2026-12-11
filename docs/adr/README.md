# Architecture Decision Records

Registro de decisiones de arquitectura del proyecto, formato
[Michael Nygard](https://cognitect.com/blog/2011/11/15/documenting-architecture-decisions):
contexto, decisión y consecuencias (incluidas las negativas).

| ADR | Título |
|---|---|
| [0001](0001-embeddings-siempre-locales.md) | Embeddings siempre locales |
| [0002](0002-postgres-como-cola-sin-redis.md) | Postgres como cola de ingesta, sin Redis |
| [0003](0003-litellm-como-gateway-unico.md) | LiteLLM como gateway único de modelos |
| [0004](0004-busqueda-hibrida-con-rrf.md) | Búsqueda híbrida con RRF |
| [0005](0005-dos-modos-de-chat.md) | Dos modos de chat con detección automática |
| [0006](0006-pandoc-para-informes.md) | Pandoc para generar informes |
| [0007](0007-deduplicacion-por-sha256.md) | Deduplicación por SHA-256 |

Para registrar una decisión nueva: copiar el formato de cualquier ADR
existente, numerar correlativo, y nunca editar retroactivamente el contexto
de una ya aceptada — si cambia, se marca `Reemplazada por ADR-00XX` y se crea
una nueva.
