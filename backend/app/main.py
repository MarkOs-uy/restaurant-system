from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from sqlalchemy import text

from threading import Thread

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

import asyncio
import logging
import os
from pathlib import Path
from datetime import datetime, timezone


from app import models
from app.services.event_worker import EventWorker
from app.services.event_cleanup import EventCleanup
from app.services.print_worker import PrintWorker
from app.db.session import engine
from app.events.redis_listener import redis_event_listener

from app.core.event_delivery import (
    EVENT_DELIVERY_MODE,
    EventDeliveryMode,
)

from app.scheduler.scheduler import scheduler
from app.scheduler.backup_jobs import register_jobs

# routers
from app.routers import tables, orders, products, cash_register, category, order_items
from app.routers import layout, system_settings, stations, auth, users, kitchen, reports, backups
from app.routers import printers, print_jobs

from app.domain.errors.base import DomainError
from app.domain.errors.error_codes import ErrorCode
from app.websocket import ws
from app.core.config import CORS_ORIGINS
from app.core.redis import redis_client

from app.infrastructure.printing.printer_factory import (
    PrinterFactory,
)
from app.infrastructure.printing.network_policy import (
    PrinterNetworkPolicy,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)

logger = logging.getLogger("app.main")

# --------------------------------------------------------------------------------------
# Configuración del ciclo de vida de la aplicación.
# --------------------------------------------------------------------------------------
@asynccontextmanager
async def lifespan(
    app: FastAPI,
) -> AsyncGenerator[None, None]:

    logger.info("Backend arrancando...")

    worker_task = None

    redis_task = None

    cleanup_task = None

    print_worker = None

    print_thread = None

    scheduler_started = False

    app.state.print_worker_enabled = False

    app.state.print_worker = None

    app.state.print_thread = None

    try:

        # -------------------------------------------------
        # Event worker
        # -------------------------------------------------

        worker = EventWorker(
            delivery_mode=EVENT_DELIVERY_MODE,
        )

        worker_task = asyncio.create_task(
            worker.run()
        )

        logger.info(
            "Event worker iniciado: mode=%s",
            EVENT_DELIVERY_MODE.value,
        )

        # -------------------------------------------------
        # Redis listener
        # -------------------------------------------------

        if EVENT_DELIVERY_MODE == EventDeliveryMode.REDIS:

            redis_task = asyncio.create_task(
                redis_event_listener()
            )

            logger.info("Redis listener iniciado")

        else:

            logger.info(
                "Redis listener deshabilitado: modalidad local"
            )

        # -------------------------------------------------
        # Event cleanup
        # -------------------------------------------------

        cleanup = EventCleanup(
            interval_seconds=3600
        )

        cleanup_task = asyncio.create_task(
            cleanup.run()
        )

        logger.info("Event cleanup iniciado")

        # -------------------------------------------------
        # Scheduler
        # -------------------------------------------------

        scheduler_enabled = (
            os.getenv(
                "SCHEDULER_ENABLED",
                "true",
            ).strip().lower()
            in {"true", "1", "yes"}
        )

        if scheduler_enabled:

            logger.info("Iniciando scheduler...")

            register_jobs()
            scheduler.start()
            scheduler_started = True

            logger.info("Scheduler iniciado")

        else:

            logger.info(
                "Scheduler deshabilitado por configuración"
            )

        # -------------------------------------------------
        # Print worker
        # -------------------------------------------------

        print_worker_enabled = (
            os.getenv(
                "PRINT_WORKER_ENABLED",
                "false",
            ).strip().lower()
            in {"true", "1", "yes"}
        )

        app.state.print_worker_enabled = (
            print_worker_enabled
        )

        if print_worker_enabled:

            network_policy = (
                PrinterNetworkPolicy.from_env()
            )

            printer_factory = PrinterFactory(
                network_policy=network_policy,
            )

            print_worker = PrintWorker(
                printer_factory=printer_factory,
            )

            print_thread = Thread(
                target=print_worker.run,
                name="MarchaPrintWorker",
                daemon=False,
            )

            app.state.print_worker = print_worker

            app.state.print_thread = print_thread

            print_thread.start()

            logger.info(
                "Print worker iniciado id=%s",
                print_worker.worker_id,
            )

        else:

            logger.info(
                "Print worker deshabilitado "
                "por configuración"
            )

        yield

    finally:

        logger.info("Backend apagándose...")

        # -------------------------------------------------
        # Solicitar detención del trabajador de impresión
        # -------------------------------------------------

        if print_worker is not None:

            print_worker.stop()

        # -------------------------------------------------
        # Detener scheduler
        # -------------------------------------------------

        if scheduler_started:

            scheduler.shutdown(wait=False)

            logger.info("Scheduler detenido")

        # -------------------------------------------------
        # Cancelar trabajadores asíncronos
        # -------------------------------------------------

        tasks = [
            task
            for task in (
                redis_task,
                worker_task,
                cleanup_task,
            )
            if task is not None
        ]

        for task in tasks:

            task.cancel()

        if tasks:

            await asyncio.gather(
                *tasks,
                return_exceptions=True,
            )

        logger.info(
            "Trabajadores asíncronos detenidos"
        )

        # -------------------------------------------------
        # Esperar apagado del trabajador de impresión
        # -------------------------------------------------

        if (
            print_thread is not None
            and print_thread.ident is not None
        ):

            logger.info(
                "Esperando finalización del print worker..."
            )

            await asyncio.to_thread(
                print_thread.join,
                30.0,
            )

            if print_thread.is_alive():

                logger.critical(
                    "Print worker did not stop "
                    "within shutdown timeout"
                )

                raise RuntimeError(
                    "Print worker shutdown timeout"
                )

            else:

                logger.info(
                    "Print worker detenido correctamente"
                )

# --------------------------------------------------------------------------------------
# Aplicación FastAPI.
# --------------------------------------------------------------------------------------
app = FastAPI(lifespan=lifespan, redirect_slashes=False)

# --------------------------------------------------------------------------------------
# Configuración de archivos estáticos.
# --------------------------------------------------------------------------------------
uploads_dir = Path(__file__).resolve().parent.parent / "uploads"
uploads_dir.mkdir(parents=True, exist_ok=True)
app.mount("/uploads", StaticFiles(directory=uploads_dir), name="uploads")

# --------------------------------------------------------------------------------------
# Configuración CORS.
# --------------------------------------------------------------------------------------
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# --------------------------------------------------------------------------------------
# Registro de routers.
# --------------------------------------------------------------------------------------
app.include_router(auth.router, prefix="/api")
app.include_router(backups.router, prefix="/api")
app.include_router(cash_register.router, prefix="/api")
app.include_router(category.router, prefix="/api")
app.include_router(kitchen.router, prefix="/api")
app.include_router(order_items.router, prefix="/api")
app.include_router(orders.router, prefix="/api")
app.include_router(products.router, prefix="/api")
app.include_router(reports.router, prefix="/api")
app.include_router(stations.router, prefix="/api")
app.include_router(tables.router, prefix="/api")
app.include_router(users.router, prefix="/api")
app.include_router(ws.router)
app.include_router(layout.router, prefix="/api")
app.include_router(system_settings.router, prefix="/api")
app.include_router(printers.router, prefix="/api")
app.include_router(print_jobs.router, prefix="/api")
# --------------------------------------------------------------------------------------
# Endpoints del sistema.
# --------------------------------------------------------------------------------------
@app.get("/")
def root() -> dict[str, str]:
    return {"status": "running"}


BACKUP_DIR = Path(
    os.getenv("BACKUP_DIR", "/backups")
)


def get_latest_backup() -> dict:
    try:
        if not BACKUP_DIR.exists():
            return {
                "status": "missing",
                "last_backup_at": None,
            }

        backup_files = [
            path
            for path in BACKUP_DIR.rglob("*")
            if path.is_file()
        ]

        if not backup_files:
            return {
                "status": "missing",
                "last_backup_at": None,
            }

        latest = max(
            backup_files,
            key=lambda path: path.stat().st_mtime,
        )

        modified_at = datetime.fromtimestamp(
            latest.stat().st_mtime,
            tz=timezone.utc,
        )

        return {
            "status": "ok",
            "last_backup_at": modified_at.isoformat(),
        }

    except Exception:
        return {
            "status": "error",
            "last_backup_at": None,
        }


def get_print_worker_health(app: FastAPI) -> dict:

    enabled = getattr(
        app.state,
        "print_worker_enabled",
        False,
    )

    if not enabled:

        return {
            "enabled": False,
            "status": "disabled",
        }

    worker = getattr(
        app.state,
        "print_worker",
        None,
    )

    thread = getattr(
        app.state,
        "print_thread",
        None,
    )

    if worker is None or thread is None:

        return {
            "enabled": True,
            "status": "error",
            "reason": "worker_not_initialized",
        }

    return worker.monitor.snapshot(
        thread_alive=thread.is_alive(),
    )


@app.get("/health")
@app.get("/api/health")
async def health(request: Request):
    database_ok = False
    redis_ok = False
    redis_required = (
        EVENT_DELIVERY_MODE == EventDeliveryMode.REDIS
    )

    # -------------------------------------------------------------------------
    # PostgreSQL
    # -------------------------------------------------------------------------
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))

        database_ok = True

    except Exception:
        database_ok = False

    # -------------------------------------------------------------------------
    # Redis
    # -------------------------------------------------------------------------
    if redis_required:

        try:

            await asyncio.wait_for(
                redis_client.ping(),
                timeout=2.0,
            )

            redis_ok = True

        except Exception:

            redis_ok = False

    # -------------------------------------------------------------------------
    # Backups
    # -------------------------------------------------------------------------
    backup = get_latest_backup()

    # -------------------------------------------------------------------------
    # Estado del trabajador de impresión
    # -------------------------------------------------------------------------

    printing = get_print_worker_health(
        request.app
    )

    # -------------------------------------------------------------------------
    # Estado general del backend
    # -------------------------------------------------------------------------

    healthy = database_ok and (not redis_required or redis_ok)

    if not healthy:

        operational_status = "error"

    elif printing["status"] in {
        "error",
        "degraded",
        "stalled",
        "starting",
    }:

        operational_status = "degraded"

    else:

        operational_status = "ok"

    payload = {

        "status": (
            "ok" if healthy else "error"
        ),

        "operational_status": operational_status,

        "service": "restaurant-pos",

        "version": "1.0.0",

        "database": {
            "status": (
                "ok" if database_ok else "error"
            ),
        },

        "event_delivery_mode": EVENT_DELIVERY_MODE.value,

        "redis": {
            "status": (
                "disabled"
                if not redis_required
                else "ok" if redis_ok else "error"
            ),
        },

        "backup": backup,

        "printing": {
            "enabled": printing["enabled"],
            "status": printing["status"],
        },
    }

    return JSONResponse(
        status_code=200 if healthy else 503,
        content=payload,
    )


# -------------------------------------------------------
# Estados HTTP específicos del subsistema de impresión
# -------------------------------------------------------

PRINT_JOB_HTTP_STATUS = {

    ErrorCode.PRINT_JOB_NOT_FOUND.value: 404,

    ErrorCode.PRINTER_NOT_FOUND.value: 404,

    ErrorCode.PERMISSION_DENIED.value: 403,

    ErrorCode.PRINT_JOB_INVALID_STATUS.value: 409,

    ErrorCode.PRINT_JOB_ACTION_STATE_CONFLICT.value: 409,

    ErrorCode.PRINT_JOB_ACTION_IDEMPOTENCY_CONFLICT.value: 409,

    ErrorCode.PRINT_JOB_ATTEMPTS_EXHAUSTED.value: 409,

    ErrorCode.PRINT_JOB_ATTEMPTS_LIMIT_EXCEEDED.value: 409,

    ErrorCode.PRINTER_INACTIVE.value: 409,

    ErrorCode.PRINT_JOB_INVALID_PAYLOAD.value: 409,

    ErrorCode.PRINT_JOB_ACTION_BUSY.value: 503,

    ErrorCode.PRINT_JOB_ACTION_TIMEOUT.value: 503,
}

# -------------------------------------------------------
# Estados HTTP específicos del despacho de órdenes
# -------------------------------------------------------

ORDER_DISPATCH_HTTP_STATUS = {

    ErrorCode.ORDER_NOT_FOUND.value: 404,

    ErrorCode.PERMISSION_DENIED.value: 403,

    ErrorCode.USER_INACTIVE.value: 403,

    ErrorCode.USER_NOT_FOUND.value: 403,

    ErrorCode.ORDER_ALREADY_CLOSED.value: 409,

    ErrorCode.ORDER_ALREADY_CANCELLED.value: 409,

    ErrorCode.NOT_PENDING_ITEMS_TO_SEND.value: 409,

    ErrorCode.ORDER_DISPATCH_IDEMPOTENCY_CONFLICT.value: 409,

    ErrorCode.STATION_NOT_FOUND.value: 409,

    ErrorCode.STATION_INVALID_CONFIGURATION.value: 409,

    ErrorCode.STATION_PRINTER_REQUIRED.value: 409,

    ErrorCode.PRINTER_NOT_FOUND.value: 409,

    ErrorCode.PRODUCT_NOT_FOUND.value: 409,

    ErrorCode.PRINT_JOB_IDEMPOTENCY_CONFLICT.value: 409,

    ErrorCode.ORDER_DISPATCH_BUSY.value: 503,

    ErrorCode.ORDER_DISPATCH_TIMEOUT.value: 503,
}

# -------------------------------------------------------
# Estados HTTP específicos de cancelación de órdenes
# -------------------------------------------------------
ORDER_CANCELLATION_HTTP_STATUS = {
    ErrorCode.ORDER_CANCELLATION_IDEMPOTENCY_CONFLICT.value: 409,
    ErrorCode.ORDER_CANCELLATION_BUSY.value: 503,
    ErrorCode.ORDER_CANCELLATION_TIMEOUT.value: 503,
    ErrorCode.PERMISSION_DENIED.value: 403,
}

# --------------------------------------------------------------------------------------
# Manejadores globales de excepciones.
# --------------------------------------------------------------------------------------
@app.exception_handler(DomainError)
async def domain_error_handler(
    request: Request,
    exc: DomainError,
) -> JSONResponse:

    logger.warning("%s: %s", exc.code, exc.message,)
    error_code = (
        exc.code.value
        if isinstance(exc.code, ErrorCode)
        else exc.code
    )

    status_code = 400
    request_path = request.scope.get("path", "",)

    if (
        request_path == "/api/print-jobs"
        or request_path.startswith(
            "/api/print-jobs/"
        )
    ):
        status_code = PRINT_JOB_HTTP_STATUS.get(error_code, 400)
    elif (
        request_path.startswith("/api/orders/")

        and request_path.endswith("/send-to-kitchen")
    ):
        status_code = ORDER_DISPATCH_HTTP_STATUS.get(error_code, 400)

    if (
        request_path.endswith("/cancel")
        and (
            request_path.startswith("/api/orders/")
            or request_path.startswith("/api/order-items/")
        )
    ):
        status_code = ORDER_CANCELLATION_HTTP_STATUS.get(
            error_code, status_code
        )

    return JSONResponse(
        status_code=status_code,
        content={
            "error": error_code,
            "detail": exc.message,
            "context": exc.context,
        },
    )

@app.exception_handler(Exception)
async def unexpected_error_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("Unexpected server error")
    return JSONResponse(
        status_code=500,
        content={
            "error": "internal_error",
            "detail": "Error interno del servidor"
        }
    )
