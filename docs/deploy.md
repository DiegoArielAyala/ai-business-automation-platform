# Deploy y operación de la demo

Guía para desplegar, operar y hacer rollback de la demo pública. Aplica a
cualquier plataforma que soporte Docker Compose; el target recomendado es
Oracle Cloud Always Free (ver ADR 0009).

## Arquitectura de despliegue

Una sola imagen (Dockerfile) con dos procesos:

| Proceso | Comando | Rol |
|---|---|---|
| `web` | `gunicorn config.wsgi:application` | UI, webhooks, API interna |
| `worker` | `manage.py run_worker` | Ejecuta los pasos de los workflows |
| `db` | `postgres:16-alpine` | Datos y cola (`SKIP LOCKED`) |
| `caddy` | `caddy:2-alpine` | TLS y proxy inverso |

Configuración 100% por variables de entorno. Ningún secreto vive en el repo.

## Checklist pre-deploy

1. **Secretos fuera del código.** Copia `.env.example` a `.env` en el servidor
   y rellena:
   - `DJANGO_SECRET_KEY` — genera con
     `python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"`.
   - `POSTGRES_PASSWORD` — contraseña aleatoria larga.
   - `DJANGO_ALLOWED_HOSTS` — tu dominio (ej. `demo.example.com`).
   - `DEMO_DOMAIN` — usado por Caddy para el certificado TLS.
2. **Política de salida (SSRF).** `OUTBOUND_ALLOWED_HOSTS` está vacío por
   defecto = **fail closed**: ningún delivery sale del servidor. Para Slack:
   `OUTBOUND_ALLOWED_HOSTS=hooks.slack.com`. Nunca permitas rangos privados.
3. **Proveedor IA.** `AI_PROVIDER=fake` por defecto (gratis, determinista).
   Un proveedor real solo con configuración explícita:
   `AI_PROVIDER=gemini` + `GEMINI_API_KEY` (+ `GEMINI_MODEL`, default
   `gemini-3.5-flash-lite`). Verifícalo con `python manage.py ai_smoke`
   (una llamada real con datos sintéticos y límites bajos).
4. **Rate limits.** Revisa `AUTH_*`, `*_RUNS_PER_MINUTE`, `RUN_RETRIES_PER_MINUTE`
   y `AI_*` en `.env.example`. Los defaults son conservadores para una demo.

## Deploy

```bash
# En el servidor, con el repo clonado y .env configurado:
docker compose -f docker-compose.deploy.yml build
docker compose -f docker-compose.deploy.yml run --rm web uv run --no-sync python manage.py migrate
docker compose -f docker-compose.deploy.yml up -d
```

Caddy obtiene el certificado TLS automáticamente en cuanto apunta el DNS al
servidor.

### Migraciones

- Las migraciones se aplican **antes** de reiniciar el tráfico:
  `docker compose ... run --rm web uv run --no-sync python manage.py migrate`.
- CI verifica con `makemigrations --check` que no falten migraciones.
- Revisa el SQL de la migración antes de aplicar en producción
  (`manage.py sqlmigrate app 000N`).

### Rollback

1. Identifica el último commit bueno: `git log --oneline`.
2. Reimplementa el código: `git checkout <good-sha>` (o re-despliega la
   imagen anterior si guardaste el tag).
3. **Migraciones reversibles:** si la migración nueva tiene
   `RunPython`, ejecuta `manage.py migrate app 000N` para volver atrás.
   Si es destructiva, restaura desde backup antes de continuar.
4. `docker compose -f docker-compose.deploy.yml up -d --build`.

Backup de la base (antes de cada migrate en producción):

```bash
docker compose -f docker-compose.deploy.yml exec db \
  pg_dump -U app app | gzip > backup-$(date +%F).sql.gz
```

## Operación diaria

### Health check

- `GET /health/` → `200 {"status": "ok", "database": true}` o `503`.
- Úsalo como health check del platform (Oracle Cloud, UptimeRobot, etc.).

### Logs

- Producción: **una línea JSON por evento** (timestamp, level, logger,
  message + contexto). El log viewer de la plataforma los parsea sin
  configuración.
- Local: texto plano legible.
- Ver `LOG_LEVEL=DEBUG` para depurar. Nunca aparecen secretos: las URLs se
  redactan a origen (`redact_url`) y los errores se truncan.

```bash
docker compose -f docker-compose.deploy.yml logs -f web worker
```

### Retención de datos

Los runs antiguos crecen sin límite si nadie los borra. Ejecuta
`purge_old_runs` desde cron:

```bash
# En el servidor: borra runs con más de RUN_RETENTION_DAYS (default 30).
0 4 * * * cd /opt/app && docker compose -f docker-compose.deploy.yml run --rm web uv run --no-sync python manage.py purge_old_runs >> /var/log/purge.log 2>&1
```

`RUN_RETENTION_DAYS=0` desactiva el purgado. `--dry-run` reporta sin borrar.

### Smoke test post-deploy

Tras cada deploy, verifica el flujo completo con datos sintéticos:

```bash
docker compose -f docker-compose.deploy.yml run --rm web uv run --no-sync python manage.py smoke_test
```

- Crea una organización `SMOKE-DELETE-ME`, dispara un run, ejecuta el worker
  real y comprueba estados + salida estructurada.
- **Siempre limpia** los datos sintéticos (incluso al fallar). `--keep` los
  deja para inspección manual.
- Sale con código distinto de 0 si falla → úsalo como gate de deploy.
- No envía datos a destinos externos (el workflow de smoke solo tiene paso
  IA).

### Rate limiting de auth

Login: `AUTH_LOGIN_MAX_ATTEMPTS` por IP+email; signup:
`AUTH_SIGNUP_MAX_ATTEMPTS` por IP. Ventana: `AUTH_RATE_LIMIT_WINDOW_SECONDS`.
Detrás de Caddy, `TRUST_X_FORWARDED_FOR=True` ya está activo en producción
para que la IP sea la real del cliente.

### API pública (phase 6)

Apagada por defecto: `API_ENABLED=True` la habilita. Límites:
`API_REQUESTS_PER_MINUTE` por key, `API_AUTH_MAX_ATTEMPTS` por IP para
autenticaciones fallidas y `API_RUNS_PER_MINUTE` por workflow (más los topes
`ORG_RUNS_PER_MINUTE` y `SYSTEM_RUNS_PER_MINUTE`, que ya incluyen los runs de
la API). La página `/api/keys/` sigue funcionando (crea y revoca keys) y
muestra un aviso mientras la API esté apagada; los endpoints `/api/v1/`
responden 403 en ese estado.

## Oracle Cloud Always Free (target recomendado)

1. Cuenta Always Free → instancia **VM Standard A1.Flex** (ARM, hasta
   4 OCPU/24 GB gratis) o **VM.Standard.E2.1.Micro** (AMD, 1 GB RAM).
   Ubuntu 24.04 como imagen base.
2. Abre en el security list los puertos 80/443 (y 22 para SSH).
3. `curl -fsSL https://get.docker.com | sh` + `usermod -aG docker $USER`.
4. Clona el repo en `/opt/app`, configura `.env`, sigue el checklist y el
   deploy de arriba.
5. Apunta el DNS del dominio a la IP pública de la VM.

Notas de la capa gratuita:
- La instancia ARM es gratuita **mientras se permanezca dentro de los
  límites Always Free**; Oracle puede reclamarla si no se usa 7 días
  seguidos — un health check externo periódico lo evita.
- Con 1 VM se ejecutan web + worker + db + caddy vía Compose; la ARM de
  4 OCPU sobra para la demo, la micro AMD queda justa (usar la ARM).

Alternativa: Render/Fly/Railway — suben el mismo `Dockerfile`, pero con
costo mensual y cold starts. La config es portable (ver ADR 0009).

## Variables de entorno de producción

Todas documentadas en `.env.example`. Las críticas:

| Variable | Producción |
|---|---|
| `DJANGO_SECRET_KEY` | Obligatoria, aleatoria |
| `DJANGO_ALLOWED_HOSTS` | Dominio del demo |
| `POSTGRES_PASSWORD` | Obligatoria, aleatoria |
| `OUTBOUND_ALLOWED_HOSTS` | `hooks.slack.com,...` (vacío = sin entregas) |
| `AI_PROVIDER` | `fake` salvo que actives un proveedor real |
| `GEMINI_API_KEY` | Obligatoria si `AI_PROVIDER=gemini`; solo por entorno, nunca en el repo |
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` (free tier) |
| `TRUST_X_FORWARDED_FOR` | `True` (ya en production settings) |
| `RUN_RETENTION_DAYS` | `30` (o el que definas) |
| `API_ENABLED` | `False` hasta que quieras exponer la API pública |
| `DOC_MAX_FILE_BYTES` / `DOC_ORG_MAX_COUNT` | `512000` / `50` por organización (subida de documentos) |
| `RETRIEVE_MAX_CHARS` | `2000` de texto por paso `retrieve` (debe sumar menos que `AI_MAX_INPUT_CHARS`) |
