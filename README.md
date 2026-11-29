# Belo 30x — Banca Agéntica Gobernada

Plataforma de banca agéntica construida sobre **Belo MCP** que combina razonamiento con Modelos de Lenguaje (LLM) y motores de reglas determinísticas para automatizar pagos, distribución de ingresos, enrutamiento multi-venue, verificación documental de comprobantes y auditoría financiera inmutable.

El sistema opera bajo un principio estricto de **seguridad por diseño**: la inteligencia artificial interpreta intenciones, cotiza rutas y audita documentos, pero **ninguna operación mueve fondos sin superar primero un motor de políticas determinísticas, una validación criptográfica (`ValidatedApproval`) y, cuando corresponde, la autorización humana mediante Magic Links firmados**.

---

## Arquitectura del Sistema

![Arquitectura del Sistema](./Arquitectura.png)

La solución está dividida en cuatro capas desacopladas:

### 1. Frontend — Next.js (App Router + TypeScript)
Interfaz web responsiva con gestión de sesión JWT, aislamiento de lectura por propietario y actualización reactiva:
* **Panel Principal (`/`):** Resumen de saldos en tiempo real, consola de instrucciones en lenguaje natural, simulador de eventos financieros y gestión rápida de propuestas.
* **Gobernanza y Reglas (`/rules`):** Configuración persistente de topes por transacción, presupuesto mensual, reserva mínima, auto-aprobación de suscripciones, redes permitidas y distribución automática de ingresos (50/30/20).
* **Centro de Propuestas y Rutas (`/proposals`):** Comparador multi-venue (`RouteComparison`) que permite inspeccionar tasas, comisiones y realizar *override* manual de ruta antes de aprobar.
* **Flujo de Aprobación y Revisión (`/approve/[id]` y `/magic-approve`):** Consumo seguro de enlaces firmados con expiración (`X-Approval-Token`), desglose de riesgos y panel de adjunto de comprobantes (`SecurityCasePanel`).
* **Auditoría Inmutable (`/audit/[id]`):** Historial desplegable en acordeón con todas las operaciones del usuario, cronología paso a paso y descarga de reportes PDF individuales y consolidados.
* **Alertas y Soporte en Vivo (`AlertCenter` y `SupportChatDrawer`):** Notificaciones flotantes en tiempo real y asistente conversacional conectado a Groq con contexto vivo de saldos, reglas, tickets y cotizaciones de Belo.

### 2. Backend — FastAPI (Python)
Orquestador central estructurado por dominios funcionales:
* **API Gateway y Seguridad (`main.py`):** Autenticación con JWT Bearer, validación estricta de propiedad (`_require_owner`) en lecturas y escrituras, y verificación de tokens efímeros para aprobaciones remotas.
* **Normalizador de Eventos (`Event Normalizer`):** Convierte lenguaje natural y webhooks/eventos de entrada en estructuras financieras tipadas mediante **Groq LLM**, con respaldo heurístico determinístico.
* **Motor de Políticas y Detector de Anomalías (`PolicyEngine` & `AnomalyDetector`):** Evalúa topes, presupuestos, listas blancas, redes habilitadas y desviaciones atípicas de monto o destino antes de autorizar cualquier ejecución.
* **Enrutador Multi-Venue (`RoutingService`):** Cotiza y compara ejecución directa en Belo frente a rutas DeFi (Curve + LayerZero) consultando precios en tiempo real y llamadas RPC (`quoteSend`).
* **Verificador Agéntico de Comprobantes (`SecurityCase`):** Pipeline híbrido que extrae texto plano de facturas/recibos mediante **OCR.space** (con respaldo multi-idioma `spa`/`eng`) o **`pypdf`** (para PDFs), y utiliza **Groq LLM** para contrastar monto, comercio y unicidad del archivo contra la transacción retenida, escalando automáticamente a Soporte ante discrepancias.
* **Despachador de Notificaciones (`Notification Dispatcher`):** Genera Magic Links firmados con HMAC/JWT y envía alertas HTML transaccionales vía **EmailJS**.
* **Servicio de Ejecución (`ExecutorService`):** Verifica la firma `ValidatedApproval` y ejecuta operaciones reales en **Belo MCP** (`belo_swap`, `belo_withdraw_onchain`) o en modo simulación (`DRY_RUN` / `MOCK_MODE`).
* **Bitácora Inmutable y Generador PDF (`AuditLogger`):** Registra cada transición de estado y genera comprobantes PDF descargables.

### 3. Persistencia — Supabase (PostgreSQL)
Almacenamiento relacional con respaldo automático en memoria (`memory_fallback`) para continuidad operativa:
* `users`: Credenciales, `$belotag` y datos de perfil.
* `user_balances`: Saldos multi-activo (`USDT`, `USDC`, `ARGt`).
* `user_rules`: Configuración financiera y de seguridad personalizada por usuario.
* `proposals`: Ciclo de vida completo de cada operación (`PENDING_APPROVAL`, `AUTO_APPROVED`, `BLOCKED_RULE`, `SUSPICIOUS_HOLD`, `EXECUTED`, `REJECTED`, `FAILED`).
* `audit_logs`: Registro cronológico inmutable de eventos, decisiones humanas, dictámenes OCR/LLM, hashes de ejecución y tickets de soporte.

### 4. Servicios Externos e Infraestructura
* **Belo MCP Server (`JSON-RPC 2.0`):** Ejecución de conversiones (`belo_swap`) y retiros on-chain (`belo_withdraw_onchain`).
* **Belo Public Price API:** Consulta de tasas y spreads en tiempo real (`USDT`, `ARGt`, `COLt`).
* **Groq Cloud API:** Inferencia de baja latencia para normalización de intenciones, explicaciones en lenguaje natural, validación de facturas y soporte al usuario.
* **EmailJS REST API:** Entrega de correos HTML con botones de aprobación y rechazo de un clic.
* **OCR.space API & `pypdf`:** Extracción de texto desde comprobantes en imagen (`PNG`, `JPG`, `WEBP`) y documentos `PDF`.

---

## Casos de Uso Implementados (UC1 – UC13)

| ID | Caso de Uso | Disparador | Comportamiento del Sistema |
| :--- | :--- | :--- | :--- |
| **UC1** | **Registro y Sesión Segura** | `/register` y `/login` | Crea cuenta con `$belotag`, inicializa reglas por defecto y saldos semilla, y emite token JWT Bearer. |
| **UC2** | **Gobernanza Determinística** | `/rules` (`PUT /rules`) | Persiste topes por operación, presupuesto mensual, reserva mínima, redes permitidas y reparto de ingresos. |
| **UC3** | **Aprobación por Magic Link** | Correo EmailJS o `/approve/[id]` | Valida token firmado con expiración; permite aprobar o rechazar remotamente con idempotencia. |
| **UC4** | **Auditoría Inmutable y PDF** | `/audit/[id]` | Muestra todas las operaciones en acordeón desplegable con su línea de tiempo y exporta reportes PDF individuales o consolidados. |
| **UC5** | **Distribución de Ingresos** | Ingreso `USDT` (`income_800_usdt`) | Calcula automáticamente el reparto configurado (ej. 50% ahorro, 30% gastos, 20% inversión) y solicita aprobación. |
| **UC6** | **Evaluación de Políticas** | Todo evento entrante | Aplica reglas determinísticas: auto-aprueba recurrentes bajo umbral (`AUTO_RULE`) o bloquea excesos (`BLOCKED_RULE`). |
| **UC7** | **Ruteo Multi-Venue y Override** | Operaciones de cambio/bridge | Compara rutas y permite al usuario seleccionar una ruta alternativa (`HUMAN_ROUTE_OVERRIDE`) antes de ejecutar. |
| **UC8** | **Detección de Anomalías** | Monto atípico o destino no confiable | Retiene preventivamente la operación en estado `SUSPICIOUS_HOLD` exigiendo respaldo documental. |
| **UC9** | **Ejecución Validada en MCP** | Aprobación automática o humana | Verifica firma `ValidatedApproval` y ejecuta en Belo MCP (live o simulación) actualizando saldos. |
| **UC10** | **Alertas en Tiempo Real** | Creación de propuesta accionable | Notifica en el centro de alertas in-app (`AlertCenter`) y envía Magic Link por correo vía EmailJS. |
| **UC11** | **Verificación Agéntica de Facturas** | Adjunto de imagen/PDF en retención | Extrae texto con OCR.space / `pypdf` y valida con Groq LLM coincidencia de monto (±2%), comercio y archivo único. |
| **UC12** | **Escalamiento Autónomo a Soporte** | Fallo de validación o riesgo alto | El agente genera automáticamente un ticket `BELO-SUP-XXXXXX` (SLA 24h) y registra `ESCALATED_TO_SUPPORT`. |
| **UC13** | **Asistente de Soporte en Vivo** | Drawer `Soporte` en la UI | Responde consultas sobre tasas actuales de Belo, saldos, límites activos y tickets escalados usando contexto real. |

---

## Estructura del Repositorio

```text
belo-30x-agentic-banking/
├── Arquitectura.png                  # Diagrama de arquitectura de componentes
├── backend/
│   ├── app/
│   │   ├── audit/                    # Bitácora inmutable y generación de PDFs (UC4)
│   │   ├── cases/                    # Verificación OCR/LLM de comprobantes (UC11/UC12)
│   │   ├── core/                     # Configuración (.env), seguridad JWT y utilidades
│   │   ├── mcp_belo/                 # Cliente JSON-RPC Belo MCP, precios, bridge y executor
│   │   ├── notifications/            # Magic Links firmados, EmailJS y dispatcher (UC3/UC10)
│   │   ├── policy/                   # Motor de reglas y detector de anomalías (UC6/UC8)
│   │   ├── schemas/                  # Modelos Pydantic de eventos, propuestas, reglas y auditoría
│   │   ├── simulator/                # Generador de escenarios preconfigurados
│   │   ├── storage/                  # Repositorios Supabase con respaldo en memoria
│   │   ├── support/                  # Gestión de tickets de soporte Belo
│   │   └── main.py                   # API Gateway FastAPI y orquestación del pipeline
│   ├── tests/                        # Pruebas automatizadas de casos de uso
│   ├── supabase_schema.sql           # Esquema SQL de tablas para Supabase
│   └── requirements.txt              # Dependencias Python multiplataforma
└── frontend/
    └── frontend/
        ├── app/                      # Rutas App Router (/, /rules, /proposals, /approve, /magic-approve, /audit)
        └── src/
            ├── components/           # AppShell, Dashboard, AlertCenter, SupportChatDrawer, SecurityCasePanel, RouteComparison
            ├── config/               # Variables de entorno y endpoints
            └── lib/                  # Cliente HTTP, tipos y gestión de tokens en sesión
```

---

## Variables de Entorno

### Backend (`backend/.env`)

```env
# Modo de ejecución (true = simulación segura; false = ejecución real en Belo MCP)
DRY_RUN=true
MOCK_MODE=true

# Seguridad y Frontend
APP_SECRET_KEY=cambia_esta_clave_secreta_en_produccion
FRONTEND_BASE_URL=http://localhost:3000

# Belo MCP
BELO_MCP_URL=[https://mcp.belo.app/mcp](https://mcp.belo.app/mcp)
BELO_MCP_API_KEY=tu_api_key_de_belo_mcp

# Groq LLM
GROQ_API_KEY=tu_api_key_de_groq
GROQ_MODEL=qwen/qwen3.8-27b

# Supabase (opcional: si se omite, opera con almacenamiento en memoria)
SUPABASE_URL=[https://tu-proyecto.supabase.co](https://tu-proyecto.supabase.co)
SUPABASE_SERVICE_ROLE_KEY=tu_service_role_key

# EmailJS (notificaciones Magic Link)
EMAILJS_SERVICE_ID=tu_service_id
EMAILJS_TEMPLATE_ID=tu_template_id
EMAILJS_PUBLIC_KEY=tu_public_key
EMAILJS_PRIVATE_KEY=tu_private_key

# OCR.space (verificación de facturas en imagen)
OCR_SPACE_API_KEY=tu_api_key_de_ocr_space
```

### Frontend (`frontend/frontend/.env.local`)

```env
NEXT_PUBLIC_API_BASE_URL=http://localhost:8000
```

---

## Instalación y Ejecución Local

### 1. Base de Datos (Supabase)
1. Crea un proyecto en Supabase y abre el **SQL Editor**.
2. Ejecuta el contenido de `backend/supabase_schema.sql` para crear las tablas `users`, `user_balances`, `user_rules`, `proposals` y `audit_logs`.

### 2. Backend (FastAPI)
```bash
cd backend
python -m venv venv

# Activar entorno virtual:
# Windows (Git Bash): source venv/Scripts/activate
# Linux / macOS:      source venv/bin/activate

pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```
Verifica que el servicio esté activo en `http://localhost:8000/health`.

### 3. Frontend (Next.js)
```bash
cd frontend/frontend
npm install
npm run dev
```
Abre `http://localhost:3000` en el navegador, registra un usuario con tu correo electrónico y comienza a operar desde el panel principal.

---

## Modos de Operación (`DRY_RUN` y `MOCK_MODE`)

* **Modo Simulación (`DRY_RUN=true`, `MOCK_MODE=true`):** Ejecuta todo el pipeline agéntico completo (Groq LLM, motor de reglas, cotizaciones reales de precios, envío de correos EmailJS, OCR de facturas, persistencia en Supabase y generación de PDFs), simulando únicamente la firma final hacia Belo MCP. Ideal para pruebas funcionales y demostraciones sin consumo de liquidez.
* **Modo Live (`DRY_RUN=false`, `MOCK_MODE=false`):** Conecta `ExecutorService` directamente con `https://mcp.belo.app/mcp` mediante JSON-RPC 2.0 para ejecutar conversiones (`belo_swap`) y retiros validados (`belo_withdraw_onchain`).