from dataclasses import dataclass
from uuid import UUID

from app.schemas.kitchen_ticket import (
    KitchenTicketData,
)


@dataclass(frozen=True, slots=True)
class PrintJobClaim:

    job_id: int

    restaurant_id: int

    printer_id: int

    station_id: int

    order_id: int

    worker_id: str

    claim_token: UUID

    attempt: int

    max_attempts: int

    ticket: KitchenTicketData

    reprint: bool

    authorized_resend: bool = False