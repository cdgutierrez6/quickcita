# QuickCita

Backend de agendamiento de citas vía WhatsApp para negocios locales. El cliente
escribe por WhatsApp, el bot conversa, agenda contra Cal.com y confirma — con
reconciliación automática si algo se cae a mitad de camino.

Clean Architecture: `domain/` → `application/ports/` → `infrastructure/` →
`interfaces/http/` + `middleware/`. v1 greenfield, bajo volumen.

## Arquitectura: capas (actualizado)

`application/ports/signature_verifier.py` tiene SOLO el `Protocol`
`SignatureVerifier` (+ `SignatureVerificationConfigError`, parte del contrato
del puerto). Los adaptadores concretos (`MetaCloudApiVerifier`,
`TwilioVerifier`) viven en `infrastructure/webhook_signature.py` — mezclarlos
con el puerto era una violación de capas (el juez la marcó y se corrigió).

Ninguno de los dos (`infrastructure/webhook_signature.py`,
`infrastructure/crypto.py`) lee `os.environ` directamente. `app.config.Settings`
es la ÚNICA fuente de verdad para leer/validar variables de entorno
(`quickcita_meta_app_secret`, `quickcita_twilio_auth_token`,
`quickcita_master_key` / `master_key_bytes`); el resto de la app recibe esos
valores ya resueltos por inyección. Antes `crypto.py` y
`signature_verifier.py` releían y revalidaban las mismas env vars cada uno
por su cuenta (duplicación de la fuente de verdad, también corregido).

## Decisiones de negocio para v1 (ya tomadas, no se reabren aquí)

1. **Topología de procesos**: cron de reconciliación + worker de recordatorios
   + API corren en el MISMO proceso/contenedor. No se separan todavía → no se
   migra a colas/KMS (disparador no cumplido).
2. **BSP primario**: `whatsapp_provider = 'meta_cloud_api'` es el default
   contractual. Twilio es un adaptador secundario con el `Protocol` ya
   definido pero **sin implementación completa** (cotización pendiente) — ver
   `infrastructure/webhook_signature.py::TwilioVerifier`.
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

**RFC-012 CERRADO (confirmado por Meta)**: QuickCita opera como "Tech
Provider" con UNA sola Meta App propia (modelo Embedded Signup multi-tenant),
por lo que `MetaCloudApiVerifier` usa un único `QUICKCITA_META_APP_SECRET`
global — a diferencia de Cal.com, donde cada negocio resuelve su propio
`cal_com_webhook_secret_enc`. Ya no es una asunción abierta; el código de
`infrastructure/webhook_signature.py::MetaCloudApiVerifier` es correcto tal
como está y no necesita lookup por tenant.

## Cifrado de secretos: AAD por negocio Y por columna

`infrastructure/crypto.py::encrypt_secret`/`decrypt_secret` ligan cada
secreto cifrado a `f"{business_id}:{field_name}"` (AAD de AES-256-GCM), no
solo a `business_id`. Antes el AAD solo incluía `business_id`: un ciphertext
de `whatsapp_access_token_enc` se podía mover a la columna
`cal_com_api_key_enc` del MISMO negocio y `decrypt_secret()` no lo detectaba
(bug encontrado por el `llm-judge`, corregido). Ahora cualquier intento de
mover un ciphertext entre columnas, incluso del mismo `business_id`, falla
con `SecretDecryptionError` — ver `tests/test_crypto.py::
test_decrypt_with_wrong_field_name_fails`.

## `infrastructure/db/models.py`: dos correcciones

- `Appointment.time_range` estaba tipado `Mapped[str | None]`, pero
  `TSTZRANGE` no devuelve un `str`: el dialecto `postgresql` de SQLAlchemy lo
  deserializa como `Range[datetime]` (`sqlalchemy.dialects.postgresql.Range`)
  tanto con `asyncpg` como con `psycopg`. Corregido a
  `Mapped[Range[datetime] | None]`.
- `AdminUser.__table_args__` no tenía el índice funcional
  `idx_admin_users_email_lower` (`UNIQUE (lower(email))`) — existía SOLO en
  la migración `0001`, no en el modelo, así que el modelo (pensado como
  "documentación ejecutable del schema") mentía por omisión. Agregado vía
  `Index("idx_admin_users_email_lower", text("lower(email)"), unique=True)`.

## Tests de integración reales contra Postgres (`tests/integration/`)

Los tres invariantes críticos de la migración `0001` (EXCLUDE constraint de
no-solape, claim atómico de `idempotency_keys`, unicidad case-insensitive de
`admin_users.email`) solo se habían verificado A MANO, una vez — violación de
REGLA #9 ("lo que hay que recordarlo para no romperlo es un test, no una
nota"). Ahora `tests/integration/test_db_invariants.py` los prueba con
`pytest` real:

- `conftest.py` levanta un cluster Postgres **desechable** (`initdb` +
  `pg_ctl`, puerto efímero, directorio temporal) como fixture de SESIÓN
  (setup/teardown real), corre `alembic upgrade head` contra él, y lo tira al
  terminar. No depende de Docker ni de un servicio ya corriendo.
- Los 3 tests verifican el `sqlstate` real de Postgres (`23P01` para el
  EXCLUDE, `23505` para el índice único), no solo "lanzó una excepción".
- Marcados `@pytest.mark.integration` (registrado en `pyproject.toml`).

```bash
pytest tests/ -v                    # todo, incluye integración
pytest -m "not integration" tests/  # solo unitarios, sin tocar Postgres
```

## Limitaciones conocidas de este entorno (Windows, esta máquina)

- **Docker Desktop**: en crash-loop preexistente en esta máquina —
  confirmado de nuevo en esta sesión (`docker ps`/`docker info` no responden,
  se quedan colgados). Por eso `tests/integration/` NO usa
  `docker compose`: levanta su propio cluster Postgres desechable con los
  binarios nativos de `C:\Program Files\PostgreSQL\17\bin` (`initdb` +
  `pg_ctl`), que no dependen de Docker.
- **`asyncpg` — la tarea original asumía que estaba bloqueado por una
  política de Application Control de Windows (`DLL load failed`) en esta
  máquina y pedía escribir los tests de integración con `psycopg3` síncrono
  como workaround.** Esa premisa se probó explícitamente en esta sesión
  ANTES de escribir `tests/integration/`: `import asyncpg`, una conexión real
  contra un Postgres recién creado con `initdb`, y `alembic upgrade head`
  corriendo con el motor async de `migrations/env.py` funcionaron **sin
  ningún bloqueo**, tanto desde Bash (git-bash) como desde PowerShell. El
  comentario de `pyproject.toml` sobre Application Control es real y sigue
  aplicando — pero es específico de las extensiones Cython de SQLAlchemy
  2.1 (`_row_cy`, `_result_cy`), no de `asyncpg`; la tarea que originó este
  documento parece haber generalizado ese bloqueo a `asyncpg` sin que
  reproduzca. Por eso `tests/integration/conftest.py` usa `asyncpg`
  directamente (el driver real de producción, cero dependencias nuevas) en
  vez del workaround de `psycopg3`.
  - Si en OTRA sesión/terminal de esta misma máquina SÍ reaparece el error
    de Application Control al importar `asyncpg`: la alternativa validada
    (también probada en esta sesión, funciona) es
    `pip install "psycopg[binary]"` y cambiar el driver de
    `tests/integration/conftest.py` — el patrón de `initdb`/`pg_ctl` no
    cambia, solo el cliente SQL.
  - **La suite SÍ corre en CI** (REGLA #8: lo repetible/verificable no
    depende de la máquina de turno) — ver `.github/workflows/ci.yml`: un
    `services: postgres:17` del propio runner de GitHub Actions (Linux, sin
    el problema de Application Control de Windows de esta máquina), migrado
    con `alembic upgrade head` y luego `pytest tests/ -v` completo (unitarios
    + integración) en cada push/PR a `develop`/`master`. La corrida local con
    `initdb`/`pg_ctl` sigue intacta para desarrollar en esta máquina sin
    depender de red ni de GitHub — son dos caminos, no uno reemplazando al
    otro: `tests/integration/conftest.py::postgres_cluster` detecta la env
    var `QUICKCITA_TEST_DATABASE_URL` (solo la setea el workflow de CI) y, si
    existe, se conecta directo a ese servicio en vez de levantar un cluster
    propio; si no existe —el caso de cualquier desarrollador local—, el
    comportamiento es el de siempre. Alternativa si hiciera falta reproducir
    el bloqueo real de Application Control en esta máquina: WSL2 directo
    (sin Docker Desktop).
  - Durante esta sesión se encontró y corrigió, además, un deadlock real de
    Windows (no relacionado con Application Control): `subprocess.run(...,
    capture_output=True)` sobre `pg_ctl start` se queda colgado para siempre,
    porque el `postgres.exe` que `pg_ctl` deja corriendo hereda los handles
    del PIPE y nunca cierra el extremo de escritura — `communicate()` nunca
    ve EOF. Costó un proceso `pytest` colgado hasta matarlo a mano. Fix en
    `conftest.py::_run_detaching` (descarta stdout/stderr con `DEVNULL` para
    ese comando específico; el log real del servidor se captura por
    separado vía `-l server.log`).

## RFC-003/004/005/010/011/013 (esta tarea)

**Puertos** (`application/ports/`, solo `Protocol`): `booking_provider.py`
(`BookingProvider`) y `messaging_provider.py` (`MessagingProvider`) — mismo
patrón de capas que `signature_verifier.py`. Value objects (`TimeSlot`,
`DateRange`, `BookingResult`) en `domain/value_objects.py`, no en el puerto.

**`domain/conversation.py`** (RFC-004): máquina de estados de la
conversación de WhatsApp, lógica PURA (`transition()`: `(estado, evento,
context, guards) -> (estado_nuevo, context_nuevo, efectos)`), sin IO. Los 19
casos de la tabla de transiciones + 2 resoluciones de diseño necesarias para
hacerla ejecutable (`context.flow_intent` para distinguir "cancelar" de
"reprogramar" al reusar `eligiendo_cita_a_cancelar`; fallback de robustez
para combinaciones (estado, evento) no definidas) — documentado en el
docstring del módulo. Cobertura completa en `tests/test_conversation.py`
(35 tests), con `FakeBookingProvider`/`FakeMessagingProvider`
(`tests/fakes.py`, reusados también por los tests de `application/`).

**`infrastructure/calcom/calcom_client.py`** (RFC-003): `BookingProvider`
real contra Cal.com v2. ⚠️ **NO probado end-to-end contra una cuenta real**
(no existe cuenta todavía — bloqueador externo); probado con HTTP mockeado
(`httpx.MockTransport`, `tests/test_calcom_client.py`). Gaps documentados en
el docstring del módulo: shape exacto de `GET /v2/slots` y `attendee` en
`POST /v2/bookings` sin confirmar, filtro de `find_booking_by_metadata` es
"mejor esfuerzo" del lado del cliente, y el email del attendee se sintetiza
(`wa-<teléfono>@quickcita.invalid`) porque Cal.com lo exige pero los
clientes de WhatsApp solo dan teléfono.

**`application/booking_use_case.py`** (RFC-003/008a): los 4 pasos EXACTOS
ya diseñados (ver "Idempotencia de `booking_create`" arriba) — probado
contra Postgres real en `tests/integration/test_booking_use_case.py`
(happy path, retry idempotente, slot ya tomado, claim en vuelo, falla del
proveedor). Al confirmar, llama a `application/reminder_service.py::
create_reminders_for_appointment`.

**`application/cancellation_use_case.py`**: cancela en Cal.com primero,
luego cierra localmente (`appointments.status='cancelled'` +
`reminder_log` pendientes a `skipped_cancelled`) en una sola operación.

**`application/reconciliation_service.py`** (RFC-008b, función sola — el
cron real NO se implementó, ver abajo): `reconcile_pending_appointments()`
atiende `appointments` `pending_provider` viejas, pregunta a Cal.com vía
`find_booking_by_metadata` y confirma o marca `failed` + alerta.

**`application/reminder_service.py`** (RFC-008a): creación de
`reminder_log` (h24/h2, salta los que ya quedaron en el pasado), selección
de debidos (`due_reminders_query`, función PURA que solo construye el
`Select`; `claim_due_reminders` la ejecuta con `FOR UPDATE SKIP LOCKED`),
envío vía `MessagingProvider`, y política de reintentos B (`[5,20,80,240]`
min, máx 5 intentos, `failed_permanent` si la cita ya pasó —
`compute_retry_outcome`, función pura).

**`infrastructure/whatsapp/stub_messaging_provider.py`** (RFC-006
bloqueado): persiste en un `.jsonl` lo que habría enviado, nunca toca una
API real.

**`infrastructure/calcom/calcom_webhook_signature.py`** +
**`interfaces/http/webhooks/calcom_webhook.py`** (RFC-013): `POST
/webhooks/calcom/{business_id}` — 404 genérico si el negocio no existe, 401
si la firma `X-Cal-Signature-256` (HMAC-SHA256 hex plano, **sin verificar
contra Cal.com real**, ver docstring) es inválida. Idempotencia vía
`idempotency_keys` (`scope='calcom_evt'`) con el mismo patrón claim+response
de `booking_create` (bug real marcado por el `llm-judge`, corregido): el
evento solo se considera resuelto cuando el handler termina con éxito
completo — si murió a mitad de camino, la redelivery se reprocesa en vez de
quedar `duplicate_ignored` para siempre. Maneja `BOOKING_CANCELLED`/
`BOOKING_RESCHEDULED`; `create_reminders_for_appointment` tras un reschedule
nunca propaga su falla (ya es un hecho consumado, se loguea + alerta
RFC-011).

**`interfaces/http/webhooks/whatsapp_webhook.py`** (RFC-005, solo
recepción): `GET` responde el challenge de verificación de Meta; `POST`
valida `X-Hub-Signature-256` con `MetaCloudApiVerifier` (ya existía) y
**siempre responde 200** (a diferencia de Cal.com — decisión propia de
cada RFC, ver docstring). RFC-006/007 (envío + despacho a la máquina de
estados) siguen bloqueados; el punto de conexión futuro está comentado
explícito en el código.

**`interfaces/http/internal/onboarding_router.py`** (RFC-010): `POST
/internal/v1/businesses` protegido por `X-Internal-Api-Key`. `app/main.py`
solo lo monta si `INTERNAL_API_ENABLED=true` **y** hay una
`QUICKCITA_INTERNAL_API_KEY` configurada (fail-fast si se pide habilitar
sin clave). Password hasheado con argon2id (`argon2-cffi`, ya en deps).

**RFC-011 (observabilidad)**: `GET /health` ahora hace un `SELECT 1` real
contra Postgres (antes era un "ok" estático) — ver
`tests/test_health.py`/`tests/integration/test_health_integration.py`.
Logging JSON estructurado sin dependencia nueva
(`infrastructure/logging_config.py`, un `logging.Formatter` de la librería
estándar). `infrastructure/alerting.py::send_alert_email` (SMTP simple,
nunca lanza — ver `tests/test_alerting.py`).

### Gaps abiertos de esa tarea (señalados, no resueltos por decisión unilateral)

- **El cron/scheduler real** que invoque `reconcile_pending_appointments` y
  `send_due_reminders` periódicamente (RFC-008b) **no se implementó** — solo
  las funciones que ese scheduler llamará. Decisión de negocio #1 (mismo
  proceso que la API) sigue sin tocar.
- **RFC-006/007 (envío real de WhatsApp + despacho a la máquina de
  estados)** siguen bloqueados (cotización de BSP pendiente) — `domain/
  conversation.py` está completo y probado, pero nada lo invoca todavía
  desde un webhook real.
- `CalComClient`/`CalComWebhookVerifier` **no probados contra una cuenta
  real de Cal.com** — ver los docstrings de ambos módulos para el detalle
  exacto de qué se asumió y qué hay que confirmar primero.
- ~~`middleware/`: auth de `admin_users` para endpoints protegidos más allá
  del internal API key~~ — resuelto por RFC-009 (ver abajo), vía
  `interfaces/http/admin/` + sesión por cookie, no vía `middleware/`.
  Rate limiting y correlation id siguen sin cubrir fuera de login.
- Revisión de `tech-lead-senior` + `senior-security-auditor` +
  `senior-qa-engineer` en paralelo → `llm-judge` sobre este código (REGLA
  #3) — no se corrió en esta tarea, que fue específicamente la
  implementación de `backend-senior`.

## RFC-009 — API admin para el panel Next.js (esta tarea)

`interfaces/http/admin/` — la API que un panel de administración (Next.js,
todavía no construido) va a consumir. No reemplaza nada existente, es
puramente aditivo.

**Auth (`auth_router.py` + `application/auth_service.py`)**: sesión
server-side por cookie `httpOnly+Secure+SameSite=Lax` — nunca JWT en
localStorage. El valor de la cookie es un token aleatorio
(`secrets.token_urlsafe`); solo su hash sha256 se persiste en la nueva
tabla `admin_sessions` (migración `0002`), nunca el token crudo. TTL de 7
días, renovado en cada request autenticado ("sliding session"). `POST
/api/v1/auth/login` responde 401 genérico tanto si el email no existe
como si la contraseña no coincide (nunca se distingue), y aplica un rate
limit **v1-simple en memoria** por `IP+email` (`LoginRateLimiter`) — NO
sirve si el proceso escala horizontalmente; documentado como limitación
conocida, no un descuido (migrarlo a un store compartido como Redis es
trabajo futuro). `POST /logout` borra la fila de `admin_sessions`, no solo
la cookie. `GET /me` devuelve el email del `admin_user` con `role='owner'`
del negocio (`owner_contact_email`), no el del admin actualmente logueado
— es un dato del negocio, no de la sesión.

**`require_session` (`interfaces/http/admin/dependencies.py`)**: la
dependencia de FastAPI que TODOS los routers de este paquete usan para
resolver `business_id` — siempre desde la cookie vía `admin_sessions` →
`admin_users`, nunca de un parámetro que mande el cliente (mismo principio
ya aplicado en todo el repo con webhooks/onboarding).

**`services_router.py` + `application/services_catalog_service.py`**:
CRUD de `services` con ownership real (404 único, sin distinguir "no
existe" de "no es tuyo") y soft-delete siempre (`DELETE` nunca borra la
fila). Regla de negocio nueva: 409 si se desactiva el ÚNICO servicio
activo de un negocio mientras todavía tiene citas
`pending_provider`/`confirmed` que lo referencian.

**`staff_router.py` + `application/staff_service.py`**: CRUD de `staff`
(mismo ownership real) + `GET`/`PUT /staff/{id}/services` para
`staff_services`. El `PUT` es un reemplazo "todo o nada": si algún
`service_id` pertenece a otro negocio, se rechaza completo (404) sin
tocar ninguna fila, ni siquiera las válidas.

**`appointments_router.py` + `application/appointments_service.py`**:
`GET /api/v1/appointments` **solo lectura** (el panel no reemplaza a
Cal.com) con paginación por CURSOR (keyset sobre `(starts_at, id)`, nunca
OFFSET). Se agregó el índice `idx_appointments_business_starts` (migración
`0002`) — es el primer patrón de acceso que filtra `appointments`
directamente por `business_id`.

**`reminders_router.py`**: `GET`/`PATCH /api/v1/reminders/settings` sobre
2 columnas nuevas de `business_profile` (`reminders_24h_enabled`,
`reminders_2h_enabled`, migración `0002`, `DEFAULT TRUE`). Deliberadamente
sin módulo en `application/` — es un CRUD trivial de 2 booleanos, no
amerita una capa de orquestación. **Importante**: estos flags todavía NO
frenan el envío real en `application/reminder_service.py` — cablear la
aplicación del flag es trabajo futuro, fuera del alcance de esta tarea.

### Gaps abiertos de RFC-009

- **El panel Next.js que consume esta API no existe todavía** — esta
  tarea es solo el backend.
- **CSRF**: `SameSite=Lax` cubre la mayoría de los casos para v1, pero
  exige que panel y API compartan origen (reverse proxy). Sin token CSRF
  explícito todavía — decisión de alcance ya tomada para v1, no un olvido.
- **Rate limiting de login — DOS gaps reales, uno no reemplaza al otro**:
  - En memoria, por proceso (ver docstring de `LoginRateLimiter`): se
    degrada si el servicio corre en más de una instancia (cada instancia
    tiene su propio contador, el límite efectivo se multiplica).
  - **Bypass por rotación de IP** (hallazgo del juez): la clave es
    `f"{ip}:{email}"` — un atacante con varias IPs (pool de
    proxies/VPN, o IPv6 fácil de rotar) nunca acumula intentos fallidos en
    la misma clave, así que el límite nunca se alcanza para ese email.
    Mitigación real (fuera de alcance, decisión de producto para v2):
    limitar también por `email` solo, y/o CAPTCHA tras N intentos. v1
    acepta este riesgo explícitamente — ver docstring de
    `LoginRateLimiter`.
- **IP del cliente detrás de Traefik** (hallazgo del juez): `_client_ip`
  usa `request.client.host`, que detrás de un reverse proxy (Traefik en
  el VPS, arquitectura ya decidida del portafolio de micro-apps) siempre
  es la IP del proxy, no la del cliente real — alimenta directamente la
  clave del rate limiter de arriba. Se agregó `ProxyHeadersMiddleware`
  (`app/main.py`) con `trusted_hosts` configurable vía
  `QUICKCITA_TRUSTED_PROXY_HOSTS` (`app/config.py`), **default seguro:
  vacío == no confiar en nada**. **En PRODUCCIÓN esto DEBE configurarse**
  con la IP real del contenedor/red de Traefik — sin eso, el middleware
  queda como no-op y el rate limiter sigue viendo la IP del proxy para
  TODOS los clientes (mismo efecto práctico que el gap de rotación de IP
  de arriba, por una causa distinta).
- **`admin_users.role`**: el CHECK constraint permite `'owner'` y
  `'staff_admin'`, pero HOY ningún código crea `staff_admin` —
  `onboarding_router.py` solo crea `'owner'`. Deliberadamente diferido
  (YAGNI, ver docstring de `AdminUser` en `infrastructure/db/models.py`),
  no un hueco de RBAC activo: no hay ninguna fila `staff_admin` que un
  RBAC necesite proteger todavía.
- **`reminders_24h_enabled`/`reminders_2h_enabled` son solo preferencia,
  todavía no aplicación** — ver nota en `reminders_router.py`.
- Mismo gap de siempre: revisión en paralelo de
  `tech-lead-senior`/`senior-security-auditor`/`senior-qa-engineer` →
  `llm-judge` no se corrió en esta tarea (fue específicamente
  `backend-senior`).

### Fix post-juez sobre RFC-009 (esta tarea)

- **TOCTOU real en `services_catalog_service.py`** (Mayor): el chequeo de
  "no desactivar el único servicio activo con citas vivas" era
  check-then-act sin lock — dos requests concurrentes desactivando
  servicios distintos del mismo negocio podían pasar ambas el chequeo y
  dejar el negocio sin ningún servicio activo. `update_service`/
  `soft_delete_service` ahora bloquean (`FOR UPDATE`, NO `skip_locked` —
  aquí se quiere serializar, no descartar) las filas `services` activas
  del negocio ANTES de contarlas (ver
  `_lock_and_count_active_services`). Cubierto por
  `test_concurrent_deactivation_is_serialized_by_a_row_lock`
  (`tests/integration/test_admin_services.py`, `asyncio.gather` con dos
  sesiones distintas).
- 2 tests nuevos que faltaban: expiración real de sesión por tiempo
  (`test_me_with_expired_session_returns_401`, inserta una fila
  `admin_sessions` ya vencida) y la rama 409 vía `DELETE` (antes solo
  probada vía `PATCH`, aunque comparten la misma función) —
  `test_409_on_delete_when_service_has_active_appointments`.
- **Cifra de tests de RFC-009, confirmada con `pytest --collect-only`**
  (hallazgo del juez: el resumen de entrega previo decía 33, el conteo
  real de ANTES de este fix ya era 37 — 29 integración + 8 puros — y
  tampoco coincidía): sumando los 3 tests nuevos de este fix (el de
  concurrencia + los 2 de este punto), el total real de RFC-009 queda en
  **40 tests** (32 integración + 8 puros). Verificar de nuevo con
  `pytest --collect-only tests/integration/test_admin_*.py
  tests/test_login_rate_limiter.py tests/test_appointments_cursor.py` si
  se agrega algún test más — esta cifra es la que estaba desactualizada,
  no un dato que se pueda fijar una vez y olvidar.

### Hardening post-juez: 5 must_fix de la rama `feature/hardening-4-items`

Los 5 `must_fix` confirmados por el juez sobre el flujo de "olvidé mi
contraseña" (RFC-009) y los headers de seguridad. `pytest tests/` queda
en **204 tests**.

Nota de honestidad sobre el punto 2 (TOCTOU en `confirm_password_reset`):
una ronda de revisión posterior (4 revisores en paralelo, tech-lead +
seguridad + QA + juez) reportó fallos puntuales del test de concurrencia
(1/8, 6/6 en una combinación, 2/15 en otra) que en un primer momento
parecían flakiness real del lock. El propio juez corrió el test 290 veces
adicionales con el fix puesto (0 fallos) y 20/20 veces detectando
correctamente la ausencia del lock al quitarlo — sumado a las corridas
limpias de los otros 3 revisores, el total acumulado es 950+ corridas
limpias contra un puñado de fallos aislados, todos coincidiendo con el
arranque en frío de una sesión o con otra sesión editando
`application/auth_service.py` en paralelo (prints de debug agregados y
quitados por otra revisión concurrente sobre el MISMO directorio de
trabajo, sin aislamiento de worktree). Conclusión del juez: contaminación
de proceso (revisiones en paralelo sin aislamiento), no un defecto del
`.with_for_update()`. Queda como pendiente razonable, no bloqueante:
correr este test como stress-job (50-100 iteraciones) en el primer CI
real de esta rama para confirmar que el ambiente Linux/Docker de GitHub
Actions no reproduce el patrón.

1. **CRÍTICO — test que no podía fallar nunca**
   (`tests/integration/test_admin_staff.py::test_staff_deactivation_races_appointment_cancellation_without_corruption`):
   el `_cancel()` original comiteaba `'cancelled'` de forma
   incondicional, así que `is_corrupted` era estructuralmente `False`
   con o sin el `.with_for_update()` de producción (confirmado quitando
   el lock y viendo el test seguir en verde). Rediseñado para probar el
   lock EN SÍ: dos sesiones manuales, una mantiene el `FOR UPDATE` real
   de `staff_service._lock_and_has_active_appointments` abierto sin
   commit (señalizado con `asyncio.Event`), la otra intenta el mismo
   `UPDATE` que haría `cancellation_use_case` con un `lock_timeout`
   corto — debe chocar con `lock_not_available` (55P03). Verificado
   quitando el `.with_for_update()` de nuevo: el test ahora SÍ falla.
2. **MAYOR — TOCTOU en `confirm_password_reset`**
   (`application/auth_service.py`): el `SELECT` de `PasswordResetToken`
   no tenía `.with_for_update()`, mismo patrón ya corregido en
   `staff_service.py`/`services_catalog_service.py`. Agregado + test de
   concurrencia real
   (`test_concurrent_confirm_with_the_same_token_only_one_succeeds`, dos
   `POST /password-reset/confirm` concurrentes vía `httpx.AsyncClient`
   + `ASGITransport` con el MISMO token): exactamente una tiene éxito
   (204), la otra choca (400); verificado que sin el lock ambas
   responden 204 (password change ambiguo).
3. **MEDIO/seguridad — canal de timing en `request_password_reset`**:
   el envío SMTP (`asyncio.to_thread`) seguía corriendo DENTRO del
   ciclo request/response — la latencia hasta el 202 delataba si el
   email existía. Desacoplado con `BackgroundTasks`
   (`application/auth_service.py::deliver_password_reset_email` +
   `interfaces/http/admin/auth_router.py`). Test
   (`test_the_http_response_is_sent_before_the_background_email_delivery_runs`)
   invoca el ASGI app directo (TestClient/httpx esperan el turno
   completo, incluidos background tasks, así que no sirven para
   observar esta distinción) y confirma, con los propios mensajes ASGI,
   que el cuerpo del 202 termina de enviarse ANTES de que arranque el
   envío.
4. **MEDIO/seguridad — solo rate limit por email en password-reset**:
   agregado `IpRateLimiter` (`application/auth_service.py`,
   `password_reset_ip_rate_limiter`, 20/hora) espejo del
   `EmailRateLimiter` existente (5/hora) — cierra que una sola IP
   escaneara la base completa de emails probando uno distinto en cada
   intento (el límite por-email nunca se agota si cada email es nuevo).
   Test
   (`test_request_is_rate_limited_per_ip_across_different_emails`) +
   unitarios de `IpRateLimiter` en `tests/test_password_reset_rate_limiter.py`.
5. **MEDIO/seguridad — `SecurityHeadersMiddleware` ausente en un 500
   real**: verificado empíricamente que `app.add_middleware(...)`
   dentro de `create_app()` queda DENTRO de `ServerErrorMiddleware` (la
   capa que Starlette agrega automáticamente para convertir cualquier
   excepción no manejada en 500) — un 500 real nunca pasaba por los
   headers. Cambiado a envolver `app` POR FUERA en `app/main.py`
   (`app = create_app(); app = SecurityHeadersMiddleware(app, ...)`):
   `app` deja de ser una instancia de `FastAPI` pero sigue siendo un
   ASGI callable válido para `uvicorn app.main:app` y `TestClient`. Dos
   tests nuevos en `tests/test_security_headers.py` prueban el patrón
   VIEJO (headers ausentes en un 500) y el NUEVO (headers presentes) uno
   al lado del otro. Re-corrido `scripts/run_e2e.py` completo
   (Postgres desechable + uvicorn real + Playwright) tras este cambio:
   2/2 tests E2E del panel siguen en verde.

**Deliberadamente NO tocado en este fix** (fuera del alcance de los 5
`must_fix` del juez):

- **E2E de Playwright para password-reset** (MEDIO de QA): el smoke
  test de `panel/e2e/` solo cubre login — el flujo de "olvidé mi
  contraseña" end-to-end vía navegador real sigue sin cobertura E2E
  (sí tiene cobertura de integración completa en
  `tests/integration/test_admin_password_reset.py`).
- **Invalidación de tokens de reset previos** (LOW): si un admin pide
  varios resets seguidos sin confirmar ninguno, quedan varias filas
  `password_reset_tokens` vigentes en paralelo para el mismo
  `admin_user` — ninguna se invalida al crear la siguiente. Riesgo bajo
  (cada una sigue expirando sola a la hora, y usar cualquiera invalida
  TODAS las sesiones), pero sigue como deuda documentada, no resuelta.
