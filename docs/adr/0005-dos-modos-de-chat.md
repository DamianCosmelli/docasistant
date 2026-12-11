# 0005 — Dos modos de chat con detección automática

## Estado

Aceptada.

## Contexto

Dos tipos de pedido sobre la biblioteca tienen requisitos opuestos:

- **Preguntas puntuales** ("¿cuál es el monto del contrato?"): conviene
  responder solo con los fragmentos más relevantes (top-k), citando la
  fuente exacta, sin cargar documentos enteros que no aportan al caso.
- **Resúmenes/síntesis** ("resumí este informe"): necesitan el documento
  completo (o varios), no solo los fragmentos más parecidos a la pregunta,
  porque el objetivo es cubrir todo el contenido, no responder algo puntual.

Usar siempre retrieval de top-k produciría resúmenes incompletos; usar
siempre el documento completo sería carísimo y lento para preguntas
puntuales en bibliotecas grandes.

## Decisión

Dos modos con lógicas separadas en
[chat.py](../../backend/app/chat.py):

- `qa`: usa la búsqueda híbrida ([ADR-0004](0004-busqueda-hibrida-con-rrf.md))
  para traer `top_k` fragmentos, los numera y le pide al LLM citar cada
  afirmación con `[n]`.
- `summary`: resuelve un alcance de documentos (`resolve_scope`, acotado por
  `MAX_SUMMARY_DOCS` si no se especifica), arma su texto completo y lo
  resume en una pasada si entra en el presupuesto de contexto del modelo
  (`MODEL_CONTEXT_CHARS`), o con map-reduce recursivo si no entra.

El modo se detecta automáticamente (`detect_mode`) por palabras clave en la
pregunta (`resumen`, `síntesis`, `summary`, `overview`, etc.), pero la UI
puede forzarlo explícitamente con el selector de modo.

## Consecuencias

- Cada modo usa la estrategia de recuperación de contexto adecuada a su
  objetivo, en vez de forzar una única estrategia para ambos casos.
- La detección automática por palabras clave es heurística: una pregunta
  que no contenga esas palabras pero que en espíritu sea un pedido de
  síntesis caerá en modo `qa` salvo que el usuario fuerce el modo desde la
  UI.
- El map-reduce de `summary` es recursivo por niveles: si los resúmenes
  parciales siguen sin entrar en el presupuesto tras una ronda, se vuelven
  a agrupar y resumir hasta que entran en una pasada final. Esto acota la
  cantidad de llamadas al LLM de forma logarítmica en vez de lineal con la
  cantidad de documentos.
- `reports.py` reutiliza `summarize_text` del modo resumen para generar
  informes, en vez de duplicar la lógica de map-reduce.
