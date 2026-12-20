# Plan de desarrollo — AI Business Automation Platform

## Contexto

- Fecha del plan original: 2026-12-06 (sesión OpenCode `ses_db3827080fferfJFrDx7uhMhSK`, flujo de planificación en sesión `build`).
- Fecha de reconstrucción: 2026-12-10.
- Este documento reconstruye el plan original con las decisiones tomadas y el estado real del código.
- Estado actual: **Fases 1-5 completadas y commiteadas; Fase 4 cerrada (Gemini + smoke test); Fase 6 en curso (reintentos manuales, schedules, ramificaciones/condiciones, canvas visual, API pública/API keys, billing/roles/invitaciones y RAG/documentos entregados).** Aplicación local, no desplegada, no lista para producción.

## Objetivo del producto (V1)

Plataforma SaaS para automatizar procesos de negocio con workflows, integraciones e IA.

Caso de uso inicial: **triage de leads**.

1. Entra un lead (webhook o ejecución manual).
2. Un paso de IA clasifica y extrae campos estructurados.
3. El resultado se envía a Slack o a un endpoint HTTP.
4. Se registra cada ejecución y paso para depuración/auditoría.

## Decisiones cerradas

| Decisión | Elección |
|---|---|
| Producto V1 | Lead triage |
| Arquitectura | Monolito modular en Django |
| Base de datos/cola | PostgreSQL; cola en DB con `FOR UPDATE SKIP LOCKED` (sin Redis/Celery en V1) |
| Frontend | Django templates + HTMX + Tailwind (CLI standalone, sin Node) |
| Auth | Django nativo, email/password, custom user model desde el día 1 |
| Tenancy | `organization_id` por fila; aislamiento por membresía activa; sin confiar en org enviada por cliente |
| Workflows | Formulario lineal en V1; modelo preparado para canvas futuro |
| Versionado | `Workflow` + `WorkflowVersion` inmutable en JSONB validado; `WorkflowRun` apunta a la versión exacta |
| Triggers V1 | Webhook + ejecución manual |
| Integraciones V1 | HTTP genérico + Slack Incoming Webhook |
| IA | Salida estructurada validada; interfaz `AIProvider` |
| Proveedor IA | `FakeAIProvider` por defecto en tests/dev; `GeminiAIProvider` implementado en fase 4 (free tier, apagado salvo `AI_PROVIDER=gemini` + key); Ollama descartado del proyecto |
| Despliegue | Local-first ahora; portable a demo pública después |
| Presupuesto | ~0 € en desarrollo |

## Fuera de alcance (V1)

- Canvas visual, schedules/ramificaciones, roles/invitaciones y facturación sin proveedor de pagos (entregados como extensiones de Fase 6).
- Slack App/OAuth (solo Incoming Webhook).
- Proveedor de pagos real (Stripe u otro) y facturación automática.
- API pública con API keys y RAG/documentos (entregados como extensiones de Fase 6).
- Reintentos manuales desde UI.
- Microservicios, Kubernetes, Redis, Celery, S3, Sentry obligatorio.

## Principios transversales (obligatorios)

Estos requisitos aplican desde la fase donde se implementa cada funcionalidad. No se posponen como “hardening” final, salvo mejoras adicionales de producción.

### 1. Seguridad

- **Aislamiento por organización:** toda lectura/escritura de datos tenant-owned filtra por organización resuelta en servidor. Nunca confiar en `organization_id` del cliente.
- **Autenticación y autorización:** endpoints privados requieren usuario autenticado y membresía válida; webhooks públicos requieren token secreto por workflow/trigger y validación de firma/token.
- **Validación de entrada:** payloads JSON, formularios y definiciones de workflow validados con schema/límites (tamaño, tipos, campos permitidos).
- **SSRF y egreso:** URLs de HTTP/Slack son input controlado por usuario. Antes de habilitar entregas reales en entornos no locales, aplicar validación de esquema/host, allowlist o bloqueo de rangos privados/link-local/metadata, y timeout estricto. En local se documenta el riesgo; en demo/prod no se permite salida arbitraria.
- **Rate limiting:** aplicar límites en login/signup, webhook de ingesta y ejecución manual para evitar abuso y consumo descontrolado.
- **Secretos:** nunca exponer API keys/tokens en logs, respuestas o repo. Configuración por variables de entorno.
- **Manejo de errores:** respuestas sin stack traces ni detalles internos sensibles.

### 2. Control de consumo de IA

Antes de integrar un proveedor real (Gemini u otro), deben existir controles técnicos y pruebas.

- **Límites de entrada/salida:** máximo de caracteres/tokens de entrada y máximo de tokens de salida por request.
- **Cuotas por organización/usuario:** límite diario/mensual de ejecuciones y/o tokens; rechazo claro al superar cuota.
- **Límite global:** tope global de uso para proteger el presupuesto de la demo.
- **Concurrencia:** límite de llamadas IA simultáneas por worker/proceso y por organización para evitar ráfagas.
- **Timeouts y reintentos:** timeout por llamada; reintento solo en errores transitorios; sin bucles infinitos.
- **Registro de uso:** persistir por ejecución/organización el proveedor, modelo, tokens estimados/reales (si disponibles), estado y costo estimado.
- **Modo seguro por defecto:** desarrollo/tests usan `FakeAIProvider`; proveedor real deshabilitado salvo configuración explícita.
- **Datos:** la demo usa datos sintéticos; no enviar PII real a proveedores externos sin evaluación explícita.

### 3. Infraestructura, almacenamiento y recursos

- **Límites de payload:** tamaño máximo para webhooks, inputs manuales, definiciones de workflow y respuestas externas almacenadas.
- **Retención/crecimiento:** definir política de retención o tope para runs/steps/logs/respuestas guardadas; evitar crecimiento infinito.
- **Almacenamiento local:** no generar archivos grandes innecesarios; evitar descargas duplicadas; verificar espacio en disco antes de operaciones pesadas (modelos, datasets, imágenes Docker grandes).
- **Recursos de proceso:** worker con límites razonables (`WORKER_LEASE_SECONDS`, backoff, cantidad de pasos por ciclo); evitar polling agresivo.
- **Coste operativo:** toda integración externa nueva debe evaluar coste, cuotas y plan de apagado/limitación.

## Hoja de ruta

### Fase 1 — Fundación ✅

**Objetivo:** base ejecutable, testeada y con aislamiento por tenant.

- [x] Repo, tooling, Docker Compose (PostgreSQL), Makefile, CI.
- [x] ADRs iniciales.
- [x] Custom user model (email), signup/login/logout.
- [x] Organización + membresía owner al registrarse.
- [x] Aislamiento por organización (middleware + servicios + tests).
- [x] `/health/`, templates base, Tailwind.
- [x] README y checks de CI.

**Criterios de aceptación**
- [x] `make setup`, `make db`, `make migrate`, `make test` funcionan desde cero.
- [x] Registro, login y logout operativos.
- [x] Un usuario no puede ver/modificar datos de otra organización (tests de aislamiento).
- [x] `/health/` responde 200.
- [x] CI en verde (tests/checks relevantes).

**Evidencia:** commits `888e524`, `155ccd3`, `e0b59c3`.

### Fase 2 — Workflows ✅

**Objetivo:** definir workflows lineales versionados y editables desde UI.

- [x] Modelos `Workflow` y `WorkflowVersion` (inmutable, JSONB).
- [x] Validación de definición con Pydantic (`schema_version`).
- [x] Servicio de creación/publicación de versión.
- [x] UI: lista, creación, detalle de workflow.
- [x] Tests de schema, servicios, vistas y tenancy.

**Criterios de aceptación**
- [x] Una definición inválida es rechazada con errores claros.
- [x] Publicar cambios crea una nueva versión; las versiones publicadas no se mutan.
- [x] La UI permite crear y ver workflows dentro de la organización activa.
- [x] Tests prueban acceso cross-org bloqueado en vistas/servicios.

**Evidencia:** commits `fe87413`, `30f2f83`.

### Fase 3 — Motor de ejecución ✅

**Objetivo:** ejecutar workflows de forma confiable y auditable.

- [x] 3.1 Modelos `WorkflowRun` / `StepRun` + servicio de creación de run.
- [x] 3.1 Capa IA: interfaz `AIProvider` + `FakeAIProvider` determinista.
- [x] 3.2 Worker con comando `run_worker` (incluye `--once`).
- [x] 3.2 Claim de pasos pendientes con `FOR UPDATE SKIP LOCKED`.
- [x] 3.2 Ejecución ordenada de pasos, estados, errores, reintentos con backoff.
- [x] 3.3 Delivery Slack (Incoming Webhook) y HTTP genérico.
- [x] 3.3 Contrato de templates `$name`, idempotency key HTTP, timeout/redacción de respuesta.
- [x] 3.4 Leases, recuperación de pasos expirados, fencing token, concurrencia.
- [x] 3.5 Endpoint webhook para ingesta de leads (token por workflow/trigger, validación de payload, límite de tamaño/rate limit).
- [x] 3.6 Ejecución manual desde UI (“Run now”) con input JSON validado y control de permisos/rate limit.
- [x] 3.7 Pantallas de listado/detalle de ejecuciones (runs y steps) con aislamiento por organización.
- [x] 3.8 Registro de uso de IA (`AIUsageRecord`) y límites/cuotas/concurrencia básicos.
- [x] 3.9 Validación/seguridad de entrega: protección SSRF/allowlist para URLs salientes antes de habilitar en demo/prod.

**Criterios de aceptación**
- [x] El worker no ejecuta el mismo step dos veces en estado interno por reclamo concurrente (SKIP LOCKED + fencing).
- [x] Un step fallido reintenta con backoff y termina en estado fallido tras agotar intentos.
- [x] Un step huérfano (lease expirado) se recupera y se reintenta o falla según intentos.
- [x] El webhook rechaza requests sin token válido, payload inválido, payload sobredimensionado o exceso de rate.
- [x] “Run now” solo lo ejecuta un usuario autenticado/autorizado de la organización dueña del workflow.
- [x] La UI de ejecuciones muestra runs/steps solo de la organización activa y permite depurar estado/error/output.
- [x] No se puede disparar ni ver ejecuciones de otra organización (tests cross-org).
- [x] Las URLs de entrega se validan según política de entorno (local documentado; demo/prod con protección SSRF/allowlist).
- [x] Existen límites de tamaño para payload/input/output almacenado y logs sin secretos.
- [x] Pruebas automatizadas cubren éxito, fallo, retry, recuperación, concurrencia y seguridad básica.

**Evidencia:** commits `d67a86e`, `4209abd`, `737f48f`, `1e28db0`, `e6bd5d5` + cierre de límites de almacenamiento/higiene de logs (post-`e6bd5d5`).

### Fase 4 — IA + conectores + trigger real ✅

**Objetivo:** cerrar el flujo end-to-end de lead triage.

- [x] Diseñar/implementar controles de consumo IA antes de habilitar Gemini (tokens, cuotas org/usuario, límite global, concurrencia, timeout).
- [x] Implementar `AIUsageRecord` (u equivalente) y validaciones previas a la llamada al proveedor.
- [x] Spike/evaluación de Gemini detrás de `AIProvider` (sin acoplar dominio al SDK). *Dependencia `google-genai` aprobada e instalada (3.9.0).*
- [x] Configuración segura de credenciales/secrets por entorno; proveedor real apagado por defecto.
- [x] Webhook autenticado (token por workflow/trigger), validación de payload y auditoría mínima.
- [x] Flujo E2E: webhook/manual → run → AI → Slack/HTTP → historial visible.
- [x] Pruebas de integración con adaptadores falsos y pruebas de límites/cuotas.

**Criterios de aceptación**
- [x] Gemini (si se habilita) solo funciona detrás de `AIProvider` y con configuración explícita.
- [x] Ninguna llamada real a IA se ejecuta si falta cuota, excede límites de entrada/salida o supera concurrencia permitida.
- [x] El uso de IA queda registrado con organización, workflow/run, proveedor/modelo y métricas disponibles.
- [x] El flujo E2E completo pasa en test/CI usando `FakeAIProvider` y entregas fake.
- [x] Existe un smoke test manual/documentado para proveedor real con datos sintéticos y límites bajos.
- [x] Los errores de proveedor/cuota son visibles y seguros (sin filtrar secretos).

**Notas de implementación — Gemini (2026-12-14):**
- **Dependencia:** `google-genai>=3.0,<4.0` (3.9.0) aprobada por el dueño del proyecto e instalada con `uv add`.
- **Adapter:** `GeminiAIProvider` en `apps/ai/providers.py`, registrado en el mismo registry. Se construye solo con `AI_PROVIDER=gemini` + `GEMINI_API_KEY`; sin key levanta `ImproperlyConfigured`. El SDK se importa de forma perezosa (los procesos que usan `fake` no lo cargan) y el cliente se cachea por key.
- **Request:** prompt + payload JSON de entrada, `response_mime_type=application/json`, `max_output_tokens` y `temperature` desde `AIRequest`, timeout por llamada vía `HttpOptions.timeout` (además del watchdog del worker).
- **Respuesta:** JSON parseado a dict (tolera fences markdown); si no es objeto JSON se hace **un único intento de reparación** con prompt acotado (ADR 0006) y luego falla; uso contado con `prompt_token_count` + `candidates_token_count` + `thoughts_token_count`.
- **Errores:** `AIProviderError` acotado a 500 chars y con la key redactada (`redact_secrets`, además de patrones `AIza…`/`AQ.…`); el comando `ai_smoke` también redacta antes de mostrar el error.
- **Config:** `.env.example` documenta `GEMINI_API_KEY` y `GEMINI_MODEL` (default `gemini-3.5-flash-lite`, único free-tier estable probado: `gemini-2.5-flash` devuelve 404 para cuentas nuevas y `gemini-3.5-flash` respondió 503 por demanda).
- **Fix de entorno:** `config/settings/base.py` ahora carga `.env` con `environ.Env.read_env()` **solo si la variable no existe ya** (las env vars reales de deploy/CI tienen prioridad). Antes `.env` se copiaba con `make setup` pero nada lo leía.
- **Smoke:** `manage.py ai_smoke [--model] [--max-output-tokens ≤500] [--timeout ≤60]` — una sola llamada real con lead sintético, imprime output/tokens/latencia, sale ≠0 si falla, nunca imprime la key. Documentado en README.
- **Evidencia real:** `ai_smoke` ejecutado contra `gemini-3.5-flash-lite` → `{"category": "warm", ...}`, 112 input / 25 output tokens, ~2 s.
- **Tests nuevos:** `apps/ai/tests/test_gemini_provider.py` (23) y `apps/ai/tests/test_ai_smoke_command.py` (5), todos con cliente stub (sin red, sin consumo de cuota).
- **Evidencia:** commit `9e954cf`.

**Deuda conocida:** el ADR 0006 menciona “reparación con prompt” (implementada, ver arriba) y “coste estimado por llamada”; el costo estimado sigue sin calcularse (solo se guardan tokens reales).

### Fase 5 — Endurecimiento y demo ✅

**Objetivo:** demo pública segura y operable.

- [x] Hardening: SSRF/egress, rate limits, validaciones, límites de payload y retención.
- [x] Observabilidad mínima: logs estructurados, health checks, errores claros.
- [x] Deploy portátil (Render/Fly/Railway/VPS) con bajo costo.
- [x] Migraciones/operación controlada, smoke tests.

**Criterios de aceptación**
- [x] La demo corre con configuración por entorno y secretos fuera del código.
- [x] Endpoints públicos tienen rate limiting y validación de payload.
- [x] La política de URLs salientes bloquea destinos no permitidos en demo/prod.
- [x] Hay health check, logs útiles y procedimiento básico de rollback/migración.
- [x] Se ejecuta smoke E2E post-deploy con datos sintéticos.

**Notas de implementación (2026-12-12):**
- Retención: `manage.py purge_old_runs` (`RUN_RETENTION_DAYS`, default 30, 0 = off), borrado por lotes con `--dry-run`; cron documentado en `docs/deploy.md`.
- Rate limit de auth: modelo `AuthAttempt` + `apps/accounts/ratelimit.py` (login por IP+email, signup por IP, ventana configurable); `TRUST_X_FORWARDED_FOR` solo detrás de proxy (activado en production settings).
- Logs: `config/logging.py` — texto plano en local, JSON por línea en producción (`LOGGING` en settings).
- Deploy: `Dockerfile` único web+worker (gunicorn), `docker-compose.deploy.yml` (db/web/worker/caddy con TLS), runbook `docs/deploy.md`, **ADR 0009** (target: Oracle Cloud Always Free, portable a Render).
- Smoke: `manage.py smoke_test` in-process con datos sintéticos y limpieza garantizada; sale ≠0 si falla.
- Fix: migración `workflows.0002` ahora backfillea `webhook_token` antes del índice único (la BD existente tenía filas previas y el `AddField` fallaba).

**Evidencia:** commit `5b337b8`.

### Fase 6 — Extensiones ⏳

**Objetivo:** capacidades de producto posteriores a V1.

- [x] Reintentos manuales desde UI.
- [x] Schedules.
- [x] Ramificaciones/condiciones.
- [x] Canvas visual.
- [x] API pública/API keys.
- [x] Billing/roles avanzados (fundación sin proveedor de pagos).
- [x] RAG/documentos (full-text en Postgres, sin embeddings).

**Criterios de aceptación**
- [ ] Cada extensión define alcance, riesgos de seguridad/coste, tests y criterio de rollout antes de implementarse.
- [ ] No se habilita una extensión sin aislamiento tenant, límites de recursos y observabilidad mínima.

**Notas de implementación — Reintentos manuales (2026-12-14):**
- **Alcance:** botón “Retry failed steps” en el detalle de un run fallido; reencola únicamente los pasos `FAILED` y reabre el run. Los pasos `SUCCEEDED`/`SKIPPED` no se repiten (no se reenvían entregas ya exitosas ni se reejecuta la IA ya cobrada).
- **Riesgos:** abuso para consumir cuota de IA/ancho de banda; reintentos en bucle; doble entrega si se reencolaran pasos ya completados.
- **Protecciones:** solo runs en estado `FAILED`; workflow debe estar activo; aislamiento por organización (`select_for_update` org → run, igual orden que `start_run`); tope `MAX_RUN_RETRIES = 3` por run; rate limit org `RUN_RETRIES_PER_MINUTE` (default 5/min) sobre `last_retried_at`; los pasos reencolados pasan por las cuotas/concurrencía IA existentes; endpoint `POST` con login + CSRF.
- **Tests:** `apps/executions/tests/test_manual_retry.py` (15 tests: servicio, límites, aislamiento, vista y fin del run con worker).
- **Rollout:** migración aditiva `executions.0006`; sin cambios de comportamiento para runs existentes; visible solo en runs fallidos.

**Pendiente de alcance antes de implementar:** schedules, ramificaciones/condiciones, canvas, API keys, billing/RAG (cada uno requiere alcance, riesgos, tests y criterio de rollout).

**Notas de implementación — Schedules (2026-12-14):**
- **Alcance:** `WorkflowSchedule` (one-to-one por workflow) con intervalo en minutos (5–10080), `enabled`, `last_run_at`/`next_run_at`. Se configura desde el detalle del workflow (`POST workflows:schedule`). El worker ejecuta el tick en `process_one_step` (sin proceso extra).
- **Riesgos:** bucles que disparen runs continuos y consuman IA/entregas; runs duplicados por varios workers; runs de un workflow inactivo.
- **Protecciones:** intervalo mínimo 5 min; tope de 10 schedules por tick; claim con `select_for_update(skip_locked)` re-verificado tras el lock y orden canónico de locks org → workflow → schedule (sin ciclos con `set_schedule`/`start_run`); runs `schedule` incluidos en los topes org y system (`ORG_RUNS_PER_MINUTE`, `SYSTEM_RUNS_PER_MINUTE`) — test incluido; si el tope salta, el schedule retrocede 60 s (`SCHEDULE_BACKOFF_SECONDS`) en vez de romper el worker; workflow inactivo ⇒ schedule deshabilitado; aislamiento por organización en el endpoint; los runs programados pasan por las cuotas/concurrencía/límites de tokens IA existentes.
- **Tests:** `apps/workflows/tests/test_schedules.py` (10) y `apps/executions/tests/test_scheduler.py` (9), con `FakeAIProvider`.
- **Rollout:** migraciones `workflows.0003` + `executions.0007` (choices); sin cambios para organizaciones sin schedules; ningún proveedor real involucrado.
- **Evidencia:** commits `f22c2f1` (reintentos manuales) y `9e9fc71` (schedules).

**Pendiente de alcance antes de implementar:** ramificaciones/condiciones, canvas, API keys, billing/RAG (cada uno requiere alcance, riesgos, tests y criterio de rollout).

**Notas de implementación — Ramificaciones/condiciones (2026-12-14):**
- **Alcance:** campo opcional `when` en cualquier step (lista AND, 1–5 condiciones): `path` acotado (raíces `input.*` o `steps.<nombre de step anterior>.*`) + operador cerrado (`eq`, `ne`, `in`, `not_in`, `contains`, `exists`, `gt`, `lt`) + `value` acotado (escalar o lista de escalares, ≤500 chars / ≤20 items). El worker evalúa antes del dispatch; si no se cumple, el step pasa a `SKIPPED` sin ejecutar: sin llamada al proveedor IA, sin `AIUsageRecord`, sin entrega y sin consumir el intento del claim. El editor añade los tres campos de condición al paso de acción.
- **Decisiones técnicas:** sin lenguaje de expresiones ni `eval` (validación declarativa en Pydantic, evaluación pura en `schema.py`, cero dependencias nuevas); referencias solo a steps anteriores en tiempo de publicación (imposibilita ciclos y garantiza que la salida exista); `steps.<nombre>` se resuelve con el **nombre más largo** compartiendo validación y runtime (los nombres admiten espacios y puntos); valor ausente → `None` (`exists` false, `eq` compara contra null — documentado); tipos mezclados/booleanos nunca ordenan ni igualan (`true ≠ 1`); el skip escribe con el mismo guardado por lease que `_complete_step`; `SCHEMA_VERSION` sigue en 1 (campo opcional aditivo, sin migración; la regla del docstring quedó explícita).
- **Riesgos:** ramas que skipean todo (el run queda `partial` con los pasos visibles, nunca `succeeded`); evaluación que falle (el `try` de `execute_step` la convierte en retry acotado, no en skip silencioso); pérdida de lease durante el skip (descartado, como en completion); el ahorro de IA es por diseño — el skip ocurre **antes** de `_reserve_ai_usage`, no se evaden cuotas.
- **Tests (57 nuevos):** `apps/workflows/tests/test_schema_conditions.py` (25: validación, referencias, límites, compat con definiciones sin `when`), `apps/workflows/tests/test_condition_evaluation.py` (13: evaluador puro), `apps/executions/tests/test_conditions.py` (10: skip/branching en worker, cuota IA, lease, recovery, retry), `test_views.py` (+7: formulario y errores), `test_models.py` (+1: almacenamiento sin ruido `null`) y E2E `test_e2e_lead_triage.py` (+1: webhook → AI → condición fallida → `partial` sin entrega).
- **Rollout:** sin migraciones ni endpoints nuevos; definiciones/versiones existentes sin `when` se comportan igual; sin cambios de aislamiento, rate limits ni cuotas. Limitación documentada: el formulario sigue siendo de 2 pasos (condiciona el paso de acción); `when` en cualquier step queda soportado por schema/worker para canvas/API.

**Pendiente de alcance antes de implementar:** canvas, API keys, billing/RAG (cada uno requiere alcance, riesgos, tests y criterio de rollout).

**Notas de implementación — Canvas visual (2026-12-15):**
- **Alcance:** página de solo lectura `workflows/<id>/canvas/` que dibuja la definición de una `WorkflowVersion` como SVG generado en servidor (`apps/workflows/canvas.py`, función pura `render_workflow_canvas`). Un nodo por paso (tipo + detalle + condiciones), flechas de conexión, selectores de versión (`?version=N`, por defecto la última; no numérico o inexistente → 404) y enlace desde el detalle. Sin edición: publicar sigue siendo el formulario lineal.
- **Tecnología:** SVG en Python + HTML escapado, sin JavaScript, sin dependencias nuevas, sin build de JS (ver **ADR 0010**). Los atributos del SVG son inline (no clases Tailwind), porque el CSS compilado no escanea markup generado en runtime.
- **Riesgos:** inyección de contenido del usuario en el SVG (nombres/prompt/URLs/condiciones); 500 ante una fila `definition` malformada; render incorrecto con textos largos o 25 pasos; fuga de datos entre organizaciones.
- **Protecciones:** todo texto de usuario pasa por `html.escape` en un único punto (el renderizador) y solo ese resultado se marca seguro en la vista; lectura defensiva con `.get` (una definición inválida dibuja un grafo parcial, no rompe la página); lookup de workflow y versión siempre dentro de la organización (`get_workflow`), versión desconocida → 404; sin endpoints de escritura, sin consultas nuevas relevantes, sin consumo de IA ni egreso.
- **Tests (23):** `apps/workflows/tests/test_canvas.py` — renderizador (nodos por tipo, etiquetas, condiciones, truncado, 25 pasos, tolerancia a filas malformadas, XML bien formado, crecimiento del lienzo, escape de `<script>`), vista (auth, membresía sin org → dashboard, aislamiento cross-org 404, selección de versión, versión no numérica/desconocida → 404, sin versiones, escape end-to-end, enlace desde el detalle).
- **Rollout:** sin migraciones, sin endpoints de escritura, sin cambios de comportamiento existentes; la página es aditiva y solo lectura. `make css` recompilado por las clases nuevas del template.

**Pendiente de alcance antes de implementar:** API keys, billing/RAG (cada uno requiere alcance, riesgos, tests y criterio de rollout).

**Notas de implementación — API pública con API keys (2026-12-15):**
- **Alcance:** app nueva `apps/api` con `APIKey`/`APIRequest` y cuatro endpoints JSON bajo `/api/v1/` (listar workflows, definición con `?version=`, crear run, leer run con pasos) autenticados por `Authorization: Bearer <key>` o `X-API-Key`, más la UI de gestión `/api/keys/` (crear/revocar, org-scoped, sesión). Nueva opción de trigger `WorkflowRun.Trigger.API` para que los runs de la API sean visibles y estén cubiertos por los topes existentes. Sin scopes: una key da acceso total a los endpoints de la org (ver **ADR 0011**).
- **Decisiones:** la org sale de la key (`request.organization = key.organization`), nunca de sesión/header/body; la key en claro solo existe en la respuesta de creación (hash SHA-256 + `prefix` público en la fila, nunca en admin/respuestas/logs); errores JSON también en 404/405; límites por capas — fallos de auth por IP (`AuthAttempt` kind `api`), peticiones autenticadas por key (`APIRequest`, ventana de 60 s), runs por workflow (`API_RUNS_PER_MINUTE`, 0 desactiva solo ese tope) + org + sistema (el trigger `api` se añadió a `rate_limited_triggers` y al conteo global; sin eso el trigger nuevo habría sido ilimitado).
- **Riesgos:** fuga de la key (hash + una sola exhibición), fuerza bruta/abuso del camino 401, abuso de runs y lecturas (carga de BD), cross-tenant, coste IA por ejecuciones API, keys activas en un deploy que no las quiere.
- **Protecciones:** hash en DB y búsqueda por hash (nunca comparación del secreto); límite por IP **antes** de hashear; tope por key **antes** de la vista; `get_workflow`/`get_run`/`for_organization` en todos los reads; `start_run` reutilizado (mismos bloqueos org→workflow, `FOR UPDATE`, topes y validación de payload con `MAX_MANUAL_INPUT_BYTES`); cuotas IA sin cambios (se aplican en el worker, agnósticas al trigger); **`API_ENABLED=False` por defecto** (403 en toda la superficie hasta que se encienda); CSRF solo aplica a la UI de keys (los endpoints son `csrf_exempt` por diseño, no hay cookie); el secreto no se escribe en sesión (se renderiza en la misma respuesta) ni en logs (test con `caplog`).
- **Tests (69):** `apps/api/tests/` — `test_models.py` (10: hash, un solo secreto, revocación, org, tope), `test_ratelimit.py` (6: por key, ventana, poda, 0 = off), `test_auth.py` (12: 401/403/429, Bearer vs X-API-Key, esquemas ajenos, secreto ausente en respuesta y logs, org de la key pese a la sesión), `test_endpoints.py` (24: shapes, `?version`, aislamiento, payloads inválidos/grandes, 405 JSON, 404 JSON), `test_rate_limits.py` (4: workflow/org/sistema y ventana compartida con otros triggers), `test_keys_ui.py` (12: auth, exhibición única, revoke cross-org, CSRF), `test_e2e_api_run.py` (1: key → run → worker → lectura de vuelta) + `apps/accounts/tests/test_rate_limit.py` (+2 para el límite por IP).
- **Rollout:** migraciones aditivas `api.0001`, `accounts.0003` (choices), `executions.0008` (choices); sin cambios de comportamiento para nadie mientras `API_ENABLED=False`; para habilitar: `API_ENABLED=True` en el entorno (`.env.example` y tabla de `docs/deploy.md` actualizados). Nuevas env vars: `API_ENABLED`, `API_REQUESTS_PER_MINUTE`, `API_AUTH_MAX_ATTEMPTS`, `API_RUNS_PER_MINUTE`.

**Pendiente de alcance antes de implementar:** RAG/documentos (requiere alcance, riesgos, tests y criterio de rollout).

**Notas de implementación — Billing/roles avanzados (2026-12-17):**
- **Alcance aprobado:** fundación de billing **sin proveedor de pagos** (campo `plan` en `Organization` + capa única de resolución de límites + página Billing), **enforcement de roles** con página de Miembros, e **invitación por link con caducidad** (sin SMTP). Ver **ADR 0012**.
- **Roles:** el middleware resuelve ahora la membresía (`request.membership`) y `apps/core/permissions.py` concentra la única comprobación de rol (`is_owner`, `owner_required`). Solo owner: API keys, schedules, Miembros y Billing; el member conserva workflows, runs y reintentos (comportamiento previo intacto). El navbar solo pinta los enlaces owner-only para owners.
- **Miembros:** `/accounts/members/` (owner) + un único `POST /accounts/members/action/` con CSRF (`set_role`, `deactivate`, `reactivate`, `invite`, `revoke_invite`). Reglas: nadie cambia su propio rol, nadie se desactiva a sí mismo, siempre queda ≥1 owner activo; ids de otra organización → 404 (no se pueden sondear).
- **Invitaciones:** `MembershipInvitation` (token `secrets.token_urlsafe(32)`, caduca a 7 días, uso único, máx. 25 pendientes por org) mostrado **una sola vez** en la respuesta que lo crea. Aceptación solo vía **POST** con email coincidente (el GET muestra confirmación, así una imagen embebida no añade a nadie), con `select_for_update` para evitar aceptaciones dobles. Sin SMTP: el owner copia el link.
- **Billing:** `Organization.plan` (`free`/`pro`) + `apps/accounts/plans.py` con `PLAN_LIMITS` y `get_limit(name, organization)`: el valor del plan gana si la tier lo define; si no, el setting (que **es** la tier free). Todas las cuotas por organización pasan por `get_limit` (topes de runs, cuotas IA diarias/concurrencía, API req/min, reintentos/min, retención); las globales (sistema, tokens globales IA, modelo/timeouts) siguen en settings. `/accounts/billing/` (owner) muestra plan, uso del mes y límites efectivos. El plan **solo se cambia en el admin**: sin proveedor de pagos, un auto-servicio sería subida de presupuesto IA gratis.
- **Riesgos:** coste IA (un plan `PRO` sube cuotas reales → solo staff puede cambiarlo); una lectura nueva directa de `settings` ignoraría el plan (por eso `get_limit` es obligatorio en todo punto de enforcement); link de invitación como secreto bearer perdible; rol no verificado en vistas nuevas si se olvida `@owner_required`.
- **Tests (51 nuevos):** `apps/accounts/tests/test_roles.py` (11: 403 en API keys/schedules, miembros siguen pudiendo crear/ejecutar/reintentar, navbar), `test_members.py` (26: página, roles, desactivación, scoping cross-org, invitaciones), `test_billing.py` (12: página owner-only, uso del mes, `get_limit`, cambio de plan real en `start_run`). Ajustados `test_keys_ui.py` y `test_schedules.py` a membresías `OWNER` (ahora esas operaciones son de owner). Total de la suite: **482 tests en verde**, `ruff check`/`format` limpios, `manage.py check` sin incidencias.
- **Rollout:** migraciones aditivas `accounts.0004` (invitaciones) y `accounts.0005` (`plan`, default `free`); sin cambios de comportamiento para la tier free (los settings siguen mandando) ni para usuarios sin membresía owner; nuevas páginas solo visibles/permitidas para owners. Sin dependencias nuevas, sin servicios externos, sin env vars nuevas.

**Notas de implementación — RAG/documentos (2026-12-18):**
- **Alcance aprobado (2026-12-17):**
- **Motor de búsqueda:** full-text search de Postgres (`tsvector`/`tsquery` con config `simple` + fallback `icontains`), **sin embeddings y sin dependencias nuevas**. Cero coste por consulta y el buscador es sustituible por embeddings después sin tocar UI ni schema.
- **Formatos:** solo texto plano — `.txt`, `.md`, `.csv`, `.json` (sin parsers de terceros, sin PDF). Validación por extensión + tamaño + UTF-8 + ausencia de bytes NUL.
- **Integración con workflows:** nuevo tipo de paso **`retrieve`** (aditivo, `SCHEMA_VERSION` sigue en 1, igual que `when`), que guarda los fragmentos en su `output` como cualquier otro paso. El paso IA siguiente los recibe en su payload (`input.steps.<nombre>.text`), que además cuenta para `AI_MAX_INPUT_CHARS`.
- **Almacenamiento:** **sin `media/` ni `FileField`** — el texto vive en Postgres (`Document.content` + `DocumentChunk.content`). No hay ficheros en disco, ni paths, ni serving estático de subidas.
- **Fuera de alcance:** embeddings/pgvector, PDF, OCR, RAG multi-organización, retención automática de documentos (borrado manual desde la UI).

**Riesgos y protecciones:**
- *Abuso de subida:* tope por archivo `DOC_MAX_FILE_BYTES` (512 KB), tope por org `DOC_ORG_MAX_COUNT` (50, vía `get_limit` → escalable por plan), tope de trozos `DOC_MAX_CHUNKS` (200) y `DOC_CHUNK_MAX_CHARS` (1500); allowlist de extensión, UTF-8 estricto y rechazo de NUL; nombre guardado como `basename` (sin path del cliente); **nada se escribe en disco**.
- *Aislamiento:* `Document`/`DocumentChunk` son `TenantModel` y toda lectura pasa por `for_organization`; ids ajenos → 404.
- *Coste:* la retrieval **no llama al proveedor IA** (cero tokens, cero `AIUsageRecord`); la carga es solo SQL acotada por `top_k` ≤ 10 y `RETRIEVE_MAX_CHARS` (2000) por ejecución.
- *Inyección de prompt:* los documentos son contenido de la propia org que entra en el prompt — mismo estatus que el `prompt` del usuario; la salida del modelo sigue validándose como JSON y nunca se ejecuta.
- *Inyección SQL:* la query pasa por `SearchQuery`/ORM (parametrizada), nunca por SQL crudo.
- *Plantillas:* `query_template` usa el mismo `render_template` (`$placeholder`) que HTTP/Slack; una clave inexistente falla el paso con el retry acotado existente.
- *Integración IA:* el paso IA solo añade `steps` al payload si hay pasos previos → los workflows lineales actuales (IA primero) no cambian de forma ni de consumo.

**Tests (62 nuevos):** `apps/documents/tests/` (44: `test_chunking.py` 8 puro sin BD, `test_upload.py` 12 validación/cuota/nombre seguro, `test_search.py` 12 búsqueda, aislamiento y presupuesto de caracteres, `test_views.py` 14 páginas, descarga y 404 cross-org), `apps/workflows/tests/test_retrieve.py` (12: schema aditivo con `SCHEMA_VERSION` en 1, ejecución en worker con cero `AIUsageRecord`, payload del paso IA con/sin pasos previos, condición sobre `steps.*`, aislamiento, fin del run), `test_views.py` (+3: formulario con/sin documentos), `test_canvas.py` (+2: nodo RETRIEVE) y `apps/api/tests/test_e2e_api_run.py` (+1: run con `retrieve` por la API pública).

**Rollout:** app nueva `documents` con `documents.0001` y entrada en `LOCAL_APPS`; sin tablas existentes modificadas; `SCHEMA_VERSION` sigue en 1 (definiciones publicadas intactas); la feature queda inerte hasta que alguien suba un documento y añada un paso `retrieve`; enlace «Documents» en el navbar + `make css` recompilado; nuevas env vars opcionales con default (`DOC_MAX_FILE_BYTES`, `DOC_ORG_MAX_COUNT`, `DOC_MAX_CHUNKS`, `DOC_CHUNK_MAX_CHARS`, `RETRIEVE_MAX_CHARS`) documentadas en `.env.example` y `docs/deploy.md`; sin servicios externos ni dependencias nuevas. Ver **ADR 0013**.

**Estado:** las seis extensiones de Fase 6 están entregadas; RAG/documentos cierra la lista. No hay más extensiones aprobadas en Fase 6.

## Prueba E2E mínima (definición)

La prueba E2E principal debe demostrar el valor del producto de punta a punta. Se ejecuta en CI con dependencias fake/controladas.

**Flujo E2E V1 (lead triage)**
1. Crear organización y usuario owner (o fixture equivalente).
2. Autenticarse como usuario de esa organización.
3. Crear/publicar workflow lineal: `AI classify/extract` → `HTTP` o `Slack`.
4. Disparar ejecución manual o webhook autenticado con un lead de prueba.
5. El worker procesa el run hasta completar pasos.
6. Verificar:
   - se creó `WorkflowRun` y `StepRun`s con estados finales correctos;
   - el paso IA produjo salida estructurada válida;
   - la entrega recibió el payload esperado (fake HTTP/Slack server);
   - la UI/detalle expone estado, input, output y errores;
   - no hay acceso cross-org al run/workflow.
7. Verificar caso de fallo controlado:
   - proveedor/entrega falla transitoriamente → retry;
   - exceso de cuota/rate limit/payload inválido → rechazo seguro.

**Criterio de pase E2E**
- El flujo completo termina en verde sin intervención manual.
- Los asserts cubren aislamiento, estados, retries y resultado observable.

## Riesgos / limitaciones conocidas

- Delivery at-least-once: puede haber duplicados si el worker cae después del envío externo y antes de marcar éxito.
- Slack Incoming Webhook no tiene deduplicación nativa.
- HTTP tiene `Idempotency-Key`, pero el receptor debe deduplicar.
- No hay heartbeat; el lease debe ser mayor al paso más lento.
- URLs de HTTP/Slack son controladas por usuario; se validan con la política SSRF/allowlist (ADR 0008). Residual: DNS rebinding entre validación y conexión.
- Los límites de payload/output y la higiene de logs cubren almacenamiento y errores; la retención (borrado de runs antiguos) sigue pendiente para fase 5.

## Próximo paso propuesto

Fases 1-5 y 4 cerradas. Fase 6 en curso. Queda:

1. Despliegue real siguiendo `docs/deploy.md` + `smoke_test` post-deploy (y `ai_smoke` contra Gemini si se usa el proveedor real).
2. Fase 6 completada en cuanto a extensiones (canvas, API keys, billing/roles y RAG/documentos entregados); queda solo desplegar y smoke-testear.
3. Deuda: costo estimado por llamada IA (ADR 0006) y, opcional, E2E completo con proveedor real en un entorno de demo.

**Ensayo de deploy local (2026-12-18):** se ejecutó el runbook completo de `docs/deploy.md` en esta máquina con `docker-compose.deploy.yml` (proyecto `deploy-rehearsal`, `.env` aparte con secretos generados, fuera del repo): build de la imagen, `migrate` sobre BD nueva, `up` de web + worker + db + caddy, y verificación:

- `GET /health/` → `200 {"status": "ok", "database": true}` por HTTP (308 a HTTPS) y por HTTPS con el certificado interno de Caddy para `localhost`.
- `/accounts/signup/` y `/accounts/login/` → 200 (collectstatic/whitenoise OK: `/static/css/app.css` → 200), `/documents/` anónimo → 302 a login, `/api/v1/` → `403 {"error": "The API is disabled."}` (API apagada por defecto, como está diseñado).
- `manage.py smoke_test` **dentro del stack** → PASSED (run sintético creado, worker real, limpieza).
- Logs de producción en JSON (una línea por evento) y worker con lease activo.

**Bug encontrado y corregido:** `docker-compose.deploy.yml` no pasaba `DEMO_DOMAIN` al contenedor `caddy`, así que el `{$DEMO_DOMAIN}` del `Caddyfile` quedaba vacío y Caddy entraba en crash-loop (`unrecognized global option: reverse_proxy`). Ahora el servicio declara `DEMO_DOMAIN: ${DEMO_DOMAIN:?...}` → falla temprano y con mensaje claro si falta, y arranca bien si existe.

Pendiente para el despliegue real: servidor (VM Oracle Cloud u otro), DNS apuntando al servidor, `.env` de producción con `DJANGO_ALLOWED_HOSTS`/`DEMO_DOMAIN`/`POSTGRES_PASSWORD` y el checklist de `docs/deploy.md`. El ensayo no valida el certificado Let's Encrypt real (solo el CA interno de Caddy) ni el rate limiting con IP real detrás del proxy.
