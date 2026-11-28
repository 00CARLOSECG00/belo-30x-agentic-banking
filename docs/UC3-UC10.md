# UC3 y UC10: aprobar con un enlace y recibir alertas

## Qué hace

| Caso | Resultado |
|---|---|
| UC3 | Cada propuesta que espera decisión tiene un enlace firmado. Aprueba o rechaza sin iniciar sesión, vence en 15 minutos y sirve para una sola decisión. |
| UC10 | Al quedar pendiente o retenida: aviso en la app y, si se configura, mensaje de Telegram con botones o envío a un webhook. |

```mermaid
flowchart LR
  E[Evento] --> R{Reglas}
  R -- pendiente o retenida --> N[Aviso en la app]
  R -- pendiente o retenida --> C[Telegram o webhook]
  C -- botón o enlace firmado --> D[Decidir]
  N -- sesión --> D
  D -- aprobada --> X[Ejecución simulada]
  D --> A[Auditoría]
```

## Ejecutarlo

```powershell
cd backend
python -m venv .venv
.venv\Scripts\python.exe -m pip install fastapi uvicorn pydantic pydantic-settings python-dotenv httpx supabase web3 fpdf2
.venv\Scripts\python.exe -m uvicorn app.main:app --port 8000
```

```powershell
cd frontend\frontend
npm ci
npm run dev
```

Pruebas (sin red y en memoria):

```powershell
cd backend
.venv\Scripts\python.exe -m unittest discover -s tests
```

## Conectar Telegram

1. En Telegram, escribe a `@BotFather`, envía `/newbot` y copia el token del bot.
2. En `backend/.env` agrega `TELEGRAM_BOT_TOKEN=` con ese token y reinicia el backend.
3. Abre tu bot y envía `/start`: responde con tu chat id.
4. Agrega `TELEGRAM_CHAT_ID=` con ese número y `ALERT_BELOTAG=` con el $belotag de la demo. Reinicia.
5. `GET /health` debe mostrar `"alert_channels": {"telegram": true, ...}`.

- Usa un chat privado: quien pueda pulsar los botones en el chat configurado puede decidir.
- Cada integrante necesita su propio bot: dos backends leyendo el mismo bot se estorban.
- Con el frontend en `localhost`, los botones Aprobar y Rechazar funcionan desde el celular,
  pero el enlace "Revisar" solo abre en la computadora. Con el frontend publicado en https
  aparece como botón.
- Los botones necesitan un backend encendido sin parar. En servicios que se duermen sin
  visitas, usa el enlace publicado o pon `TELEGRAM_POLLING=false`.

Webhook: `ALERT_WEBHOOK_URL=` (junto con `ALERT_BELOTAG=`) recibe un JSON
`proposal.requires_action` con `magic_link` y `expires_at`. Sirve para enviarlo por correo desde
una automatización.

## Cambios en la API

| Endpoint | Cambio |
|---|---|
| `POST /api/proposals/{id}/decide` | Pide sesión del dueño o la cabecera `X-Approval-Token` |
| `GET /api/proposals/{id}` | Devuelve `review_url`, `approval_access` y `link_expires_at` en lugar de `magic_link` |
| `POST /api/proposals/{id}/magic-link` | Nuevo. Entrega al dueño un enlace firmado |
| `POST /api/proposals/{id}/notify` | Nuevo. Reenvía el aviso con un enlace nuevo |
| `POST /api/events/process` y `/simulate/{escenario}` | Ahora piden sesión del dueño |
| `PUT /api/users/{id}/rules` | Ahora pide sesión del dueño |
| `POST /api/users/onboard` | Solo entra a cuentas sin contraseña |
| `GET /health` | Agrega `alert_channels` |

Para probar en `/docs`: inicia sesión con `/api/auth/login`, pulsa **Authorize** y pega el
`access_token`.

## Cómo se protege el enlace

- Firma HMAC-SHA256 sobre propuesta, dueño y vencimiento. La parte firmada viaja después de `#`,
  así que no llega a los registros del servidor, y no se guarda en la auditoría.
- Deja de servir al vencer o cuando la propuesta ya se decidió. Dos decisiones simultáneas
  ejecutan una sola (válido con un único proceso del backend).
- Una operación retenida se puede rechazar desde Telegram, pero aprobarla exige abrir la
  pantalla de revisión.

## Pendiente (fuera de UC3 y UC10)

- Leer saldos, reglas, propuestas y auditoría por id todavía no pide sesión.
- Las cuentas creadas con inicio rápido no tienen contraseña: quien sepa el $belotag entra.
- Antes de publicar: definir `APP_SECRET_KEY` y revisar los permisos de la base en Supabase.
- Con `TELEGRAM_CHAT_ID` único, los avisos externos son para una sola cuenta de demostración.
- `requirements.txt` incluye `pywin32`, que no se instala en Linux.
