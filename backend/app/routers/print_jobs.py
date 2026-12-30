import logging

from collections.abc import Callable
from typing import TypeVar

from fastapi import (
    APIRouter,
    Depends,
    Path,
    Query,
    status,
)

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from pydantic import ValidationError

from app.dependencies.roles import admin_only

from app.domain.errors.base import DomainError
from app.domain.errors.error_codes import ErrorCode

from app.domain.printing.dependencies import (
    get_print_job_service,
    get_print_job_admin_service,
)

from app.domain.printing.print_job_service import (
    PrintJobService,
)

from app.domain.printing.print_job_admin_service import (
    PrintJobAdminService,
)

from app.models.user import User

from app.models.enums import PrintJobStatus

from app.schemas.kitchen_ticket import KitchenTicketData

from app.schemas.print_job import (
    PrintJobResponse,
    PrintJobDetailResponse,
    PrintJobAttentionSummaryResponse,
)

from app.schemas.print_job_action import (
    PrintJobActionRequest,
    PrintJobUnblockRequest,
    PrintJobRetryRequest,
    PrintJobRetryUncertainRequest,
    PrintJobActionResponse,
    PrintJobActionStateResponse,
)


logger = logging.getLogger(__name__)


router = APIRouter(
    prefix="/print-jobs",
    tags=["print-jobs"],
)


T = TypeVar("T")


# -------------------------------------------------------
# Ejecutar operación administrativa HTTP
# -------------------------------------------------------

def _execute_transaction(
    db: Session,
    operation: Callable[[], T],
    *,
    write: bool = False,
) -> T:

    """
    Establece los límites temporales de la operación.

    El callable debe devolver una respuesta independiente
    de SQLAlchemy, previamente validada.

    Confirma únicamente las operaciones de escritura.
    Revierte las operaciones fallidas y finaliza
    las transacciones de lectura.
    """

    try:

        db.execute(
            text("SET LOCAL lock_timeout = '3s'")
        )

        db.execute(
            text("SET LOCAL statement_timeout = '10s'")
        )

        response = operation()

        if write:

            db.commit()

        else:

            db.rollback()

        return response

    except DBAPIError as exc:

        db.rollback()

        sqlstate = (

            getattr(exc.orig, "pgcode", None)

            or getattr(exc.orig, "sqlstate", None)
        )

        if sqlstate in {"55P03", "40P01"}:

            logger.warning(
                "Print job operation contention: %s",
                sqlstate,
            )

            raise DomainError(
                "Print job operation temporarily busy",

                code=ErrorCode.PRINT_JOB_ACTION_BUSY,

            ) from exc

        if sqlstate == "57014":

            logger.warning(
                "Print job operation canceled"
            )

            raise DomainError(
                "Print job operation timed out or was canceled",

                code=ErrorCode.PRINT_JOB_ACTION_TIMEOUT,

            ) from exc

        raise

    except Exception:

        db.rollback()

        raise


# -------------------------------------------------------
# Ejecutar acción administrativa y construir respuesta
# -------------------------------------------------------

def _execute_admin_action(
    service: PrintJobAdminService,
    method: Callable,
    user: User,
    job_id: int,
    request: PrintJobActionRequest,
) -> PrintJobActionResponse:

    def operation():

        action = method(
            restaurant_id=user.restaurant_id,

            job_id=job_id,

            actor_id=user.id,

            request=request,
        )

        return PrintJobActionResponse.model_validate(
            action,
            from_attributes=True,
        )

    return _execute_transaction(
        db=service.db,

        operation=operation,

        write=True,
    )

# -------------------------------------------------------
# Listar trabajos de impresión
# -------------------------------------------------------

@router.get(
    "/",

    response_model=list[PrintJobResponse],

    status_code=status.HTTP_200_OK,

    summary="Listar trabajos de impresión",

    description=(
        "Devuelve los trabajos de impresión del "
        "restaurante autenticado. Permite aplicar "
        "filtros y paginación."
    ),
)
def list_print_jobs(

    job_status: PrintJobStatus | None = Query(
        default=None,
        alias="status",
    ),

    printer_id: int | None = Query(
        default=None,
        gt=0,
    ),

    station_id: int | None = Query(
        default=None,
        gt=0,
    ),

    order_id: int | None = Query(
        default=None,
        gt=0,
    ),

    limit: int = Query(
        default=100,
        ge=1,
        le=500,
    ),

    offset: int = Query(
        default=0,
        ge=0,
    ),

    user: User = Depends(admin_only),

    service: PrintJobService = Depends(
        get_print_job_service
    ),
):

    def operation():

        jobs = service.list_jobs(
            restaurant_id=user.restaurant_id,

            status=job_status,

            printer_id=printer_id,

            station_id=station_id,

            order_id=order_id,

            limit=limit,

            offset=offset,
        )

        return [

            PrintJobResponse.model_validate(
                job,
                from_attributes=True,
            )

            for job in jobs
        ]

    return _execute_transaction(
        service.db,
        operation,
    )

# -------------------------------------------------------
# Resumen de atención administrativa
# -------------------------------------------------------

@router.get(
    "/attention-summary",

    response_model=PrintJobAttentionSummaryResponse,

    status_code=status.HTTP_200_OK,

    summary="Consultar incidencias de impresión",

    description=(
        "Devuelve la cantidad de trabajos que requieren "
        "atención administrativa en el restaurante autenticado."
    ),
)
def get_print_job_attention_summary(

    user: User = Depends(admin_only),

    service: PrintJobService = Depends(
        get_print_job_service
    ),
):

    def operation():

        counts = service.get_attention_summary(
            restaurant_id=user.restaurant_id,
        )

        return PrintJobAttentionSummaryResponse(

            blocked=counts[PrintJobStatus.BLOCKED],

            failed=counts[PrintJobStatus.FAILED],

            uncertain=counts[PrintJobStatus.UNCERTAIN],

            total=sum(counts.values()),
        )

    return _execute_transaction(
        service.db,
        operation,
    )


# -------------------------------------------------------
# Obtener detalle de un trabajo
# -------------------------------------------------------

@router.get(
    "/{job_id}",

    response_model=PrintJobDetailResponse,

    status_code=status.HTTP_200_OK,

    summary="Obtener trabajo de impresión",

    description=(
        "Devuelve el detalle de un trabajo y "
        "su instantánea original de comanda."
    ),
)
def get_print_job(

    job_id: int = Path(gt=0),

    user: User = Depends(admin_only),

    service: PrintJobService = Depends(
        get_print_job_service
    ),
):

    def operation():

        job = service.get_job(
            restaurant_id=user.restaurant_id,

            job_id=job_id,
        )

        try:

            KitchenTicketData.model_validate(
                job.payload
            )

        except ValidationError as exc:

            raise DomainError(
                "Print job contains invalid payload",

                code=ErrorCode.PRINT_JOB_INVALID_PAYLOAD,

                context={
                    "job_id": job_id,
                },

            ) from exc

        return PrintJobDetailResponse.model_validate(
            job,

            from_attributes=True,
        )

    return _execute_transaction(
        service.db,
        operation,
    )

# -------------------------------------------------------
# Consultar historial de acciones administrativas
# -------------------------------------------------------

@router.get(
    "/{job_id}/actions",

    response_model=list[PrintJobActionResponse],

    status_code=status.HTTP_200_OK,

    summary="Consultar historial administrativo",

    description=(
        "Devuelve las acciones administrativas "
        "registradas sobre el trabajo, ordenadas "
        "desde la más reciente."
    ),
)
def list_print_job_actions(

    job_id: int = Path(gt=0),

    limit: int = Query(
        default=100,
        ge=1,
        le=500,
    ),

    offset: int = Query(
        default=0,
        ge=0,
    ),

    user: User = Depends(admin_only),

    service: PrintJobAdminService = Depends(
        get_print_job_admin_service
    ),
):

    def operation():

        actions = service.list_actions(
            restaurant_id=user.restaurant_id,

            job_id=job_id,

            actor_id=user.id,

            limit=limit,

            offset=offset,
        )

        return [

            PrintJobActionResponse.model_validate(
                action,
                from_attributes=True,
            )

            for action in actions
        ]

    return _execute_transaction(
        service.db,
        operation,
    )


# -------------------------------------------------------
# Consultar estado observado
# -------------------------------------------------------

@router.get(
    "/{job_id}/action-state",

    response_model=PrintJobActionStateResponse,

    status_code=status.HTTP_200_OK,

    summary="Consultar estado administrativo",

    description=(
        "Devuelve la instantánea de concurrencia "
        "necesaria para solicitar una acción "
        "administrativa sobre el trabajo."
    ),
)
def get_print_job_action_state(

    job_id: int = Path(gt=0),

    user: User = Depends(admin_only),

    service: PrintJobAdminService = Depends(
        get_print_job_admin_service
    ),
):

    def operation():

        state = service.get_action_state(
            restaurant_id=user.restaurant_id,

            job_id=job_id,

            actor_id=user.id,
        )

        return (
            PrintJobActionStateResponse.model_validate(
                state
            )
        )

    return _execute_transaction(
        service.db,
        operation,
    )

# -------------------------------------------------------
# Descartar trabajo
# -------------------------------------------------------

@router.post(
    "/{job_id}/discard",

    response_model=PrintJobActionResponse,

    status_code=status.HTTP_200_OK,

    summary="Descartar trabajo de impresión",

    description=(
        "Descarta un trabajo no resuelto. "
        "No cancela el pedido del restaurante. "
        "No permite modificar trabajos PROCESSING."
    ),
)
def discard_print_job(

    data: PrintJobActionRequest,

    job_id: int = Path(gt=0),

    user: User = Depends(admin_only),

    service: PrintJobAdminService = Depends(
        get_print_job_admin_service
    ),
):

    return _execute_admin_action(
        service=service,

        method=service.discard_job,

        user=user,

        job_id=job_id,

        request=data,
    )


# -------------------------------------------------------
# Adelantar reintento
# -------------------------------------------------------

@router.post(
    "/{job_id}/retry-now",

    response_model=PrintJobActionResponse,

    status_code=status.HTTP_200_OK,

    summary="Adelantar reintento de impresión",

    description=(
        "Adelanta la disponibilidad de un trabajo "
        "RETRY_WAIT sin ampliar ni reiniciar su "
        "presupuesto de intentos."
    ),
)
def retry_print_job_now(

    data: PrintJobActionRequest,

    job_id: int = Path(gt=0),

    user: User = Depends(admin_only),

    service: PrintJobAdminService = Depends(
        get_print_job_admin_service
    ),
):

    return _execute_admin_action(
        service=service,

        method=service.retry_now,

        user=user,

        job_id=job_id,

        request=data,
    )


# -------------------------------------------------------
# Desbloquear trabajo
# -------------------------------------------------------

@router.post(
    "/{job_id}/unblock",

    response_model=PrintJobActionResponse,

    status_code=status.HTTP_200_OK,

    summary="Desbloquear trabajo de impresión",

    description=(
        "Devuelve un trabajo BLOCKED a la cola. "
        "Permite conservar los intentos disponibles "
        "o autorizar un nuevo presupuesto."
    ),
)
def unblock_print_job(

    data: PrintJobUnblockRequest,

    job_id: int = Path(gt=0),

    user: User = Depends(admin_only),

    service: PrintJobAdminService = Depends(
        get_print_job_admin_service
    ),
):

    return _execute_admin_action(
        service=service,

        method=service.unblock_job,

        user=user,

        job_id=job_id,

        request=data,
    )


# -------------------------------------------------------
# Autorizar nuevo ciclo de intentos
# -------------------------------------------------------

@router.post(
    "/{job_id}/retry-failed",

    response_model=PrintJobActionResponse,

    status_code=status.HTTP_200_OK,

    summary="Autorizar nuevos intentos",

    description=(
        "Devuelve un trabajo FAILED a la cola, "
        "conservando los intentos históricos "
        "y autorizando un nuevo ciclo."
    ),
)
def retry_failed_print_job(

    data: PrintJobRetryRequest,

    job_id: int = Path(gt=0),

    user: User = Depends(admin_only),

    service: PrintJobAdminService = Depends(
        get_print_job_admin_service
    ),
):

    return _execute_admin_action(
        service=service,

        method=service.retry_failed_job,

        user=user,

        job_id=job_id,

        request=data,
    )


# -------------------------------------------------------
# Confirmar entrega incierta
# -------------------------------------------------------

@router.post(
    "/{job_id}/confirm-delivery",

    response_model=PrintJobActionResponse,

    status_code=status.HTTP_200_OK,

    summary="Confirmar entrega manualmente",

    description=(
        "Resuelve un trabajo UNCERTAIN mediante "
        "confirmación administrativa de la entrega. "
        "No realiza una nueva impresión."
    ),
)
def confirm_print_job_delivery(

    data: PrintJobActionRequest,

    job_id: int = Path(gt=0),

    user: User = Depends(admin_only),

    service: PrintJobAdminService = Depends(
        get_print_job_admin_service
    ),
):

    return _execute_admin_action(
        service=service,

        method=service.confirm_delivery,

        user=user,

        job_id=job_id,

        request=data,
    )


# -------------------------------------------------------
# Autorizar reenvío de entrega incierta
# -------------------------------------------------------

@router.post(
    "/{job_id}/retry-uncertain",

    response_model=PrintJobActionResponse,

    status_code=status.HTTP_200_OK,

    summary="Autorizar reenvío incierto",

    description=(
        "Autoriza una nueva transmisión de un "
        "trabajo UNCERTAIN. Exige reconocer "
        "explícitamente el riesgo de duplicación. "
        "Conserva la posición FIFO original."
    ),
)
def retry_uncertain_print_job(

    data: PrintJobRetryUncertainRequest,

    job_id: int = Path(gt=0),

    user: User = Depends(admin_only),

    service: PrintJobAdminService = Depends(
        get_print_job_admin_service
    ),
):

    return _execute_admin_action(
        service=service,

        method=service.retry_uncertain_job,

        user=user,

        job_id=job_id,

        request=data,
    )

