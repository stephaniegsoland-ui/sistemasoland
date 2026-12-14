# Soland Backend

API de Soland con FastAPI, SQLAlchemy y MySQL (SQLite está disponible para desarrollo y pruebas). Esta guía reúne configuración local, Docker, despliegue, operación y recuperación.

## Requisitos

- Python 3.12 y pip. En Windows, instala también los requisitos nativos que necesiten OpenCV/OCR; algunas dependencias opcionales pueden requerir compiladores.
- MySQL 8.4 para desarrollo integrado o una instancia MySQL administrada.
- Docker Engine con el complemento Docker Compose para el modo contenedorizado.

## Instalación local

Desde la raíz del repositorio:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Edita `.env`: establece un `SECRET` aleatorio y privado, configura `DB_URL` para MySQL (o usa SQLite para desarrollo), y ajusta `CORS_ALLOWED_ORIGINS` a los orígenes locales del frontend. Si no necesitas un servicio externo, deja vacías las claves de SMTP, Roboflow y DeepSeek. No uses las credenciales de ejemplo en un entorno compartido.

Inicia la API:

```powershell
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

La API estará en <http://localhost:8000>, su health check en <http://localhost:8000/health> y la documentación interactiva en <http://localhost:8000/docs>. Ejecuta pruebas con `python -m pytest -q`; Pytest y la integración compatible `httpx2` quedan fijados en `requirements.txt`.

## Tareas operativas y compras

- Tareas: `GET/POST /api/tasks`, `PATCH /api/tasks/{task_id}` y `POST /api/tasks/bulk-status`. Supervisores y administradores pueden asignar tareas y actualizar hasta 100 tareas abiertas/en progreso en una operación; cada usuario puede crear tareas propias y actualizar el estado de las que tiene asignadas. Las tareas con fecha límite dentro de 24 horas generan un recordatorio al responsable, y las tareas se escalan a supervisores cuando llevan 24 horas vencidas. El ciclo revisa cada 15 minutos y evita duplicados.
- Agenda y reuniones: `GET /api/calendar/events?start=YYYY-MM-DD&end=YYYY-MM-DD` reúne fechas de tareas visibles al usuario, vencimientos documentales, solicitudes de procura pendientes, mantenimientos por kilometraje vencidos y videollamadas a las que tiene acceso. `POST /api/calendar/meetings` permite a cualquier usuario autenticado programar reuniones e invitar participantes activos; `GET /api/calendar/meetings` lista reuniones accesibles y `PATCH /api/calendar/meetings/{id}` cancela una reunión (organizador, supervisor o administrador). Los enlaces de llamada usan una sala Jitsi aleatoria; cámara y micrófono no se activan hasta que el usuario se une. Jitsi es un servicio externo.
- Preferencias personales: `GET/PUT /api/settings/preferences` incluye el tema visual de cada cuenta (`classic`, `christmas`, `halloween`, `ocean`, `spring`); los usuarios existentes sin selección reciben `classic` por defecto.
- Auditoría: la bitácora administrativa existente (`GET /api/settings/audit`) registra la creación/edición de tareas, operaciones masivas y acciones de cotizaciones y órdenes de compra.
- Centro de acciones: el dashboard presenta accesos rápidos y recomendaciones priorizadas a partir de tareas vencidas, inventario, aprobaciones pendientes y disponibilidad de flota. Las notificaciones accionables abren el módulo relacionado.
- Indicadores: `GET /api/operations/kpis` informa tareas abiertas/vencidas/escaladas, faltantes de inventario, disponibilidad de flota y tiempo promedio de aprobación de procura de los últimos 30 días.
- Cotizaciones: después de aprobar una procura, un supervisor o administrador puede registrar cotizaciones vinculadas a empresas activas existentes. El sistema las ordena por costo y plazo y permite crear un borrador de orden.
- Aprobación de órdenes: `POST /api/purchase-orders/{order_id}/approve` está reservado a administradores. La aprobación queda registrada, pero no envía la orden al proveedor; el envío y la compra siguen requiriendo gestión manual.

Las tablas de tareas, cotizaciones, órdenes y eventos de estado de procura se crean al iniciar la API mediante `SQLModel.metadata.create_all`.

## Variables de entorno

Usa `.env.example` como plantilla local y `deploy-production.env.example` como referencia para servicios de producción. Configura los valores reales en el gestor de secretos del proveedor, no en Git.

| Variable | Propósito |
| --- | --- |
| `SECRET` | Clave de firma de sesiones/tokens; obligatoria y privada. Usa una clave aleatoria de al menos 32 bytes. |
| `DB_URL` | URL SQLAlchemy asíncrona: `mysql+aiomysql://usuario:clave@host:3306/base` o `sqlite+aiosqlite:///./soland.db`. Codifica caracteres especiales de la contraseña como URL. |
| `DB_URL_DOCKER` | URL de MySQL que usa la API dentro de Compose; el host debe ser el nombre del servicio de DB (`db`), no `localhost`. |
| `USE_SQLITE_FALLBACK` | Déjalo en `false` en producción para impedir que una configuración MySQL incompleta cambie silenciosamente a SQLite. |
| `MYSQL_USER`, `MYSQL_PASSWORD`, `MYSQL_ROOT_PASSWORD`, `MYSQL_DATABASE` | Inicialización del contenedor MySQL local. Protege las contraseñas; cambiar estos valores no modifica una base ya inicializada en el volumen. |
| `CORS_ALLOWED_ORIGINS` | Lista separada por comas de orígenes exactos del frontend (esquema, host y puerto, sin rutas). Obligatoria en `APP_ENV=production`. |
| `APP_ENV` | Usa `production` en producción; en desarrollo/test permite valores como `development` y `test`. |
| `DEFAULT_ADMIN_PASSWORD`, `BOOTSTRAP_ADMIN`, `RESET_DEFAULT_ADMIN_PASSWORD` | Inicialización de administrador. No uses credenciales predecibles; desactiva el bootstrap/reset después de una inicialización controlada. |
| `FRONTEND_URL`, `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM_EMAIL`, `SMTP_USE_TLS`, `SMTP_USE_SSL` | Enlaces y correo de recuperación de contraseña. El password SMTP es secreto. |
| `MEDIA_ROOT`, `MAX_UPLOAD_MB` | Ruta persistente de documentos/fotos y límite máximo de carga (15 MB por defecto). Respaldar también los archivos fuera de MySQL. |
| `DEEPSEEK_API_KEY`, `DEEPSEEK_MODEL`, `ROBOFLOW_API_KEY`, `ROBOFLOW_WORKFLOW_URL`, `ROBOFLOW_MODEL_ID`, `ROBOFLOW_CONFIDENCE_THRESHOLD` | Integraciones opcionales de IA; almacena las claves como secretos. |

## Docker Compose

Para desarrollo local con MySQL y API:

```powershell
Copy-Item .env.example .env
# Cambia SECRET y las contraseñas de MySQL en .env; no reutilices valores de ejemplo.
docker compose up --build -d
docker compose ps
docker compose logs -f api
```

Compose mantiene la base en el volumen `db_data` y los uploads en `media_data`. La API espera a que MySQL responda y tiene un health check HTTP. Para detener los servicios sin borrar datos: `docker compose down`. No uses `docker compose down -v` para detener/reiniciar: elimina los volúmenes de datos. El puerto MySQL sólo debe exponerse a la red necesaria; limita el firewall si se ejecuta en un servidor.

Configura un `SECRET` aleatorio, contraseñas únicas y una lista CORS de producción antes de exponer la API públicamente. Para archivos persistentes fuera del contenedor, monta un volumen durable en `MEDIA_ROOT` y respáldalo junto con la base. En PaaS con disco efímero, integra almacenamiento de objetos para uploads antes de producción.

## Despliegue

Despliega la API como contenedor o servicio ASGI:

```bash
docker build -t soland-api:<version> .
docker run --env-file .env -p 8000:8000 soland-api:<version>
```

En un proveedor gestionado, configura los valores de producción de la tabla anterior en su gestor de variables/secrets, usa una instancia MySQL externa persistente y establece `DB_URL` y `USE_SQLITE_FALLBACK=false`. El contenedor escucha en `0.0.0.0:$PORT` (8000 por defecto); el proxy TLS debe reenviar a ese puerto. `render.yaml` es una plantilla de Render y `README_DEPLOY.md` describe Render, Cloud Run y el alojamiento Node del frontend.

Antes de publicar: verifica que el backup reciente se pueda leer, aplica el despliegue en una ventana controlada, revisa `/health` y el log de arranque, y prueba un flujo autenticado de extremo a extremo desde el dominio del frontend. Mantén la imagen anterior etiquetada para rollback. No inicies el bootstrap/restablecimiento de administrador sin una intervención controlada.

### Protección de ramas

En GitHub, configura `main` y `master` como ramas protegidas y exige estos checks:

- `Backend CI / test`
- `Frontend CI / build`

No permitas bypass ni merges directos. El check backend incluye pruebas, migración MySQL, `pip-audit`, Bandit y Gitleaks.

### Migraciones de base de datos

La estructura se versiona con Alembic. Antes de desplegar una nueva versión:

```powershell
python -m pip install -r requirements.txt
python -m alembic upgrade head
```

Para revertir únicamente la última migración:

```powershell
python -m alembic downgrade -1
```

Haz siempre un backup antes de `upgrade` y ejecuta la migración con el mismo `DB_URL` que usa la API. La migración inicial de empresas elimina RIF duplicados conservando el registro más antiguo y aplica eliminación en cascada para retenciones.

## Health checks, monitoreo y alertas

- `GET /health` devuelve `{"status":"ok"}` para confirmar que el proceso HTTP responde. Es una comprobación de vida, **no** garantiza conectividad con MySQL.
- Comprueba MySQL por separado con el monitor del proveedor o `docker compose ps`; vigila conexiones fallidas, almacenamiento libre, latencia y crecimiento de la base.
- Centraliza los logs de `docker compose logs --since=15m api` o los del proveedor. Alerta sobre respuestas 5xx, reinicios, timeouts, errores de conexión DB y espacio bajo.
- Monitoriza la disponibilidad de `/health` externamente y prueba periódicamente el login y una operación de lectura. Protege `/docs` si la política de exposición del servicio lo requiere.
- No incluyas tokens, contraseñas, datos personales ni contenido de documentos en logs o alertas. Revisa también uso de CPU/memoria y espacio de `MEDIA_ROOT`.

## Backup y restauración MySQL

Define y prueba una retención según el objetivo de recuperación del negocio. Mantén backups cifrados fuera del host/volumen de la base, con acceso restringido, y valida periódicamente su integridad. `mysqldump --single-transaction` es apropiado para tablas InnoDB. Los uploads de `MEDIA_ROOT` necesitan una copia separada y coordinada.

### Backup con Compose

Desde la raíz del repositorio, crea el dump en una ubicación protegida:

```bash
docker compose exec -T db sh -c 'exec mysqldump -uroot -p"$MYSQL_ROOT_PASSWORD" --single-transaction --routines --triggers "$MYSQL_DATABASE"' > soland-$(date +%F-%H%M).sql
```

La redirección crea un archivo SQL sensible en el host: muévelo a almacenamiento cifrado con controles de acceso, verifica que no esté vacío y registra fecha/retención. No lo publiques como artefacto CI ni lo guardes dentro del volumen de MySQL. Para MySQL administrado, usa el backup/PITR del proveedor o `mysqldump -h HOST -u USUARIO -p --single-transaction --routines --triggers BASE > backup.sql`; `-p` solicita la contraseña sin incluirla en el comando.

### Restaurar sin sobrescribir la base activa

Primero conserva un backup actual de la instancia objetivo. Comprueba el dump y restaura inicialmente a una base de staging nueva y aislada; no importes directamente sobre producción. Ejemplo Compose:

```bash
docker compose exec -T db sh -c 'exec mysql -uroot -p"$MYSQL_ROOT_PASSWORD" -e "CREATE DATABASE soland_restore_stage"'
docker compose exec -T db sh -c 'exec mysql -uroot -p"$MYSQL_ROOT_PASSWORD" soland_restore_stage' < soland-YYYY-MM-DD-HHMM.sql
```

Conecta una instancia de aplicación de prueba a `soland_restore_stage`, valida esquema, recuentos, login y archivos requeridos. Antes del corte, coordina mantenimiento para evitar escrituras concurrentes, conserva la instancia original, actualiza la configuración de conexión hacia la base recuperada y comprueba la aplicación. La importación puede crear/actualizar datos y no es una operación de solo lectura; nunca sustituyas la DB activa ni retires la original hasta validar la recuperación y tener autorización. Guarda las claves en variables seguras; no las añadas a los dumps ni al historial de shell.

## Recuperación de incidentes

1. Confirma impacto y momento de inicio; revisa logs, health HTTP, MySQL, espacio disponible y estado del proveedor.
2. Si el incidente coincide con un despliegue, vuelve a la última imagen/revisión conocida y conserva los logs para diagnóstico. No restaures la base si el problema es sólo de aplicación.
3. Si hay corrupción o pérdida de datos, detén escrituras de forma coordinada, preserva la instancia actual y sigue el procedimiento de restauración en staging. Estima la pérdida desde el último backup/PITR y requiere aprobación antes del corte.
4. Comprueba `/health`, conectividad DB, login, operaciones críticas y acceso a archivos tras recuperar. Reanuda el tráfico gradualmente y monitoriza errores.
5. Documenta el incidente y la causa; verifica que backups, alertas y capacidad de recuperación estén operativos.

## CI

GitHub Actions instala dependencias, compila Python y ejecuta `pytest` en cada push y pull request hacia `main`/`master`. La CI usa SQLite en memoria y una clave exclusivamente de prueba; no necesita credenciales reales de producción.
