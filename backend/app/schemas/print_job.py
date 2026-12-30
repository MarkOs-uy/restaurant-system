from datetime import datetime
from uuid import UUID

from .base import BaseSchema

from app.models.enums import (
    KitchenTicketType,
    PrintJobStatus,
)

from app.schemas.kitchen_ticket import (
    KitchenTicketData,
)


# -------------------------------------------------------
# Resumen de un trabajo de impresión
# -------------------------------------------------------

class PrintJobResponse(BaseSchema):

    id: int

    restaurant_id: int

    printer_id: int

    station_id: int

    order_id: int

    operation_id: UUID

    requested_by_id: int

    ticket_type: KitchenTicketType

    status: PrintJobStatus

    attempts: int

    max_attempts: int

    retry_cycle_start_attempt: int

    authorized_resend: bool

    next_attempt_at: datetime

    created_at: datetime

    started_at: datetime | None

    sent_at: datetime | None

    finished_at: datetime | None

    last_error_code: str | None

    last_error: str | None

    reprint_of_id: int | None


# -------------------------------------------------------
# Detalle completo de un trabajo de impresión
# -------------------------------------------------------

class PrintJobDetailResponse(PrintJobResponse):

    payload: KitchenTicketData

# -------------------------------------------------------
# Resumen de trabajos que requieren atención administrativa
# -------------------------------------------------------

class PrintJobAttentionSummaryResponse(BaseSchema):

    blocked: int

    failed: int

    uncertain: int

    total: int