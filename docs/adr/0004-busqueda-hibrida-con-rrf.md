# 0004 — Búsqueda híbrida con RRF

## Estado

Aceptada.

## Contexto

La búsqueda solo por similitud de vectores (embeddings) es buena para
parafraseos y preguntas conceptuales, pero pierde precisión con términos
exactos: números de artículo, nombres propios, montos, códigos. La búsqueda
solo por texto completo es buena para esos términos exactos, pero no
entiende sinónimos ni reformulaciones.

Combinar ambas listas de resultados requiere normalizar scores de
naturaleza distinta (distancia coseno vs. `ts_rank_cd`), lo cual es frágil
porque sus escalas no son comparables ni estables entre consultas.

## Decisión

Una sola consulta SQL (`HYBRID_SQL` en
[retrieval.py](../../backend/app/retrieval.py)) calcula, para cada chunk, su
posición (`row_number`) en el ranking por vector (`pgvector`, índice HNSW,
distancia coseno) y en el ranking por texto completo en español
(`ts_rank_cd` sobre un `tsvector` generado y con índice GIN). Los dos
rankings se fusionan con **Reciprocal Rank Fusion**:

```sql
score = Σ 1 / (60 + r)
```

sumando sobre ambas listas cuando un chunk aparece en las dos. Esto evita
combinar scores de distinta naturaleza: solo importa la *posición* de cada
chunk en cada ranking, no su magnitud.

## Consecuencias

- La búsqueda es robusta tanto a preguntas conceptuales como a búsquedas de
  términos exactos, sin necesitar un paso de reranking adicional en el MVP.
- Todo el trabajo pesado queda en una sola ida a la base (CTEs), evitando
  dos round-trips y una fusión en Python.
- El valor `60` en la fórmula de RRF es el estándar de la literatura (menos
  sensible a outliers que promediar scores crudos) y no se expone como
  configurable; si hiciera falta ajustarlo, es un cambio en
  `retrieval.py`.
- `RETRIEVAL_CANDIDATES` (cuántos candidatos trae cada rama antes de
  fusionar) y `TOP_K` (cuántos se devuelven) sí son configurables por
  entorno.
- Queda fuera del MVP un reranker de dos etapas (bge-reranker-v2-m3, ver
  README) para mejorar precisión en bibliotecas grandes.
