# QuickCita

Backend de agendamiento de citas vía WhatsApp para negocios locales. El cliente
escribe por WhatsApp, el bot conversa, agenda contra Cal.com y confirma — con
reconciliación automática si algo se cae a mitad de camino.

Clean Architecture: `domain/` → `application/ports/` → `infrastructure/` →
`interfaces/http/` + `middleware/`. v1 greenfield, bajo volumen.

## Decisiones de negocio para v1 (ya tomadas, no se reabren aquí)

1. **Topología de procesos**: cron de reconciliación + worker de recordatorios
   + API corren en el MISMO proceso/contenedor. No se separan todavía → no se
   migra a colas/KMS (disparador no cumplido).
2. **BSP primario**: `whatsapp_provider = 'meta_cloud_api'` es el default
   contractual. Twilio es un adaptador secundario con el `Protocol` ya
   definido pero **sin implementación completa** (cotización pendiente) — ver
   `application/ports/signature_verifier.py::TwilioVerifier`.
3. **Alertas RFC-011**: canal v1 = email simple (SMTP) al correo de Cristian.
   No depende de que WhatsApp esté funcionando.

## Quickstart

```bash
cp .env.example .env            # ajustar si hace falta
docker compose up -d            # Postgres 16 en localhost:5436
pip install -e ".[dev]"
alembic upgrade head
uvicorn app.main:app --reload
curl http://localhost:8000/health
```

> **Nota de puerto**: el plan original pedía el puerto 5433 para no chocar
> con el Postgres "global" del usuario. En la máquina donde se construyó este
> repo ya había 4 Postgres nativos (Windows services) ocupando 5432-5435, así
> que se usa **5436**. Verificar con `netstat -ano | findstr 543` antes de
> asumir que un puerto está libre en otra máquina.

## Schema (migración `0001_initial`)

11 tablas. La pieza central es `appointments`:

- `time_range` es una columna **generada** (`tstzrange(starts_at, ends_at)`).
- `EXCLUDE USING gist (staff_id WITH =, time_range WITH &&) WHERE status NOT IN ('cancelled','failed')`
  — dos citas del mismo `staff` no pueden solaparse salvo que una esté
  cancelada/fallida. Este constraint es el invariante de integridad real del
  sistema (no un detalle de rendimiento).

Todo el DDL vive en `migrations/versions/0001_initial.py` vía `op.execute()`
con el SQL exacto ya decidido (el EXCLUDE, la columna generada y los índices
parciales no son expresables de forma mantenible con el constructor de
tablas de SQLAlchemy).

## Idempotencia de `booking_create` (flujo de creación de citas)

Resuelto el bug que el `llm-judge` marcó: si el claim de idempotencia y el
`INSERT` en `appointments` se intercalan mal, un reintento legítimo del mismo
cliente puede chocar contra el EXCLUDE y recibir "horario no disponible" en
vez de la confirmación real.

Orden correcto (ver pseudocódigo completo en el historial de diseño / RFC):

1. **Claim atómico** — `INSERT INTO idempotency_keys ... ON CONFLICT DO NOTHING`.
   Si la key ya existía: con `response` → se devuelve cacheado; sin `response`
   → 409 `"processing"` (hay un claim en vuelo, **nunca** se cae al paso 2).
2. **Reservar el slot en Postgres PRIMERO** — `INSERT INTO appointments (...,
   status='pending_provider', idempotency_key=$key)`. Si el EXCLUDE dispara
   aquí, es un choque **real** contra otra key (la propia nunca insertó antes).
3. **Llamar a Cal.com** fuera de cualquier transacción de Postgres.
4. **Cierre atómico** — actualizar `appointments.status` + cachear la
   respuesta en `idempotency_keys` juntos, en una sola transacción. Si
   Cal.com falló: se borra el claim (nunca se cachea un "failed" como éxito).

Por qué un reintento nunca choca con el EXCLUDE: el paso 1 intercepta en
CUALQUIER ventana de tiempo (antes del INSERT, durante Cal.com, o después del
cierre) — el dueño original del claim es el único que ejecuta el `INSERT`.

**Reconciliación** (cron, mismo proceso que la API — decisión #1): atiende
`appointments` en `pending_provider` más viejas que N minutos; si Cal.com ya
tiene la reserva (el proceso murió entre el paso 3 y el 4), cierra el claim;
si no, reintenta o marca `failed` + dispara la alerta RFC-011 por email.

### Gaps abiertos (señalados, no resueltos por decisión unilateral)

- `appointments` no tiene columna `provider_retry_count` — hace falta un
  `ALTER TABLE appointments ADD COLUMN IF NOT EXISTS provider_retry_count INT
  NOT NULL DEFAULT 0` en una migración `0002` antes de poder implementar el
  cron de reconciliación tal cual se diseñó. **No se añadió aquí** porque no
  estaba en el schema ya decidido (ver REGLA #6.0: cambios de schema no se
  improvisan).
- El cron de reconciliación y el worker de recordatorios en sí **no están
  implementados todavía** — esta tarea cubrió RFC-001/002 (schema, crypto,
  verificador de firma, app factory). Son el siguiente incremento.

## Investigación: firma de Meta Cloud API

`X-Hub-Signature-256` se firma con HMAC-SHA256 usando el **App Secret de la
app de Meta** (a nivel de App, no por WABA ni por número de teléfono). Fuente:
[Webhooks Getting Started — Validating Payloads](https://developers.facebook.com/docs/graph-api/webhooks/getting-started),
[subscribed_apps](https://developers.facebook.com/docs/graph-api/reference/whats-app-business-account/subscribed_apps/),
[Callback URL override](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/override/).

**⚠️ Asunción abierta, pendiente confirmar con Cristian antes de cerrar
RFC-012**: `MetaCloudApiVerifier` asume que QuickCita opera como "Tech
Provider" con UNA sola Meta App propia (modelo Embedded Signup multi-tenant),
por lo que usa un único `QUICKCITA_META_APP_SECRET` global — a diferencia de
Cal.com, donde cada negocio resuelve su propio
`cal_com_webhook_secret_enc`. Si cada negocio tuviera su propia Meta App, este
contrato cambia (pasaría a necesitar lookup por tenant) y es una decisión de
arquitectura, no un detalle de implementación.

## Qué falta (siguiente iteración, no cubierto en esta tarea)

- Endpoints HTTP reales (`interfaces/http/`): webhook de WhatsApp, webhook de
  Cal.com, creación de citas, CRUD de staff/services/admin.
- `middleware/`: auth de `admin_users`, rate limiting, correlation id.
- Cron de reconciliación + worker de recordatorios (requieren la migración
  `0002` de `provider_retry_count`).
- `CalComVerifier` (firma por-tenant, decisión F) — fuera de alcance de esta
  tarea (solo se pidió Meta + Twilio, decisión H).
- Revisión de `tech-lead-senior` + `senior-security-auditor` +
  `senior-qa-engineer` en paralelo → `llm-judge` sobre este código (REGLA #3)
  — no se corrió en esta tarea, que fue específicamente la implementación de
  `backend-senior`.
