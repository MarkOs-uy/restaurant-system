from datetime import datetime
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    AwareDatetime,
)

from app.models.enums import (
    PrintJobStatus,
    PrintJobActionType,
)

from app.schemas.base import BaseSchema


# -------------------------------------------------------
# Solicitud administrativa común
# -------------------------------------------------------

class PrintJobActionRequest(BaseModel):

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    operation_id: UUID

    reason: str = Field(
        min_length=1,
        max_length=1000,
    )

    expected_status: PrintJobStatus

    expected_attempts: int = Field(
        ge=0,
        strict=True,
    )

    expected_started_at: AwareDatetime | None

    expected_last_action_id: int | None = Field(
        gt=0,
    )


# -------------------------------------------------------
# Solicitud de desbloqueo
# -------------------------------------------------------

class PrintJobUnblockRequest(
    PrintJobActionRequest
):

    additional_attempts: int | None = Field(
        default=None,
        ge=1,
        le=20,
        strict=True,
    )


# -------------------------------------------------------
# Autorización de nuevo ciclo
# -------------------------------------------------------

class PrintJobRetryRequest(
    PrintJobActionRequest
):

    additional_attempts: int = Field(
        default=6,
        ge=1,
        le=20,
        strict=True,
    )


# -------------------------------------------------------
# Autorización de reenvío incierto
# -------------------------------------------------------

class PrintJobRetryUncertainRequest(
    PrintJobRetryRequest
):

    duplicate_risk_acknowledged: bool = Field(
        strict=True,
    )


# -------------------------------------------------------
# Respuesta de auditoría
# -------------------------------------------------------

class PrintJobActionResponse(BaseSchema):

    id: int

    restaurant_id: int

    print_job_id: int

    actor_id: int

    operation_id: UUID

    action_type: PrintJobActionType

    previous_status: PrintJobStatus

    resulting_status: PrintJobStatus

    reason: str

    previous_attempts: int

    resulting_attempts: int

    previous_max_attempts: int

    resulting_max_attempts: int

    related_job_id: int | None

    details: dict

    created_at: datetime

# -------------------------------------------------------
# Estado observado para una operación administrativa
# -------------------------------------------------------

class PrintJobActionStateResponse(BaseModel):

    expected_status: PrintJobStatus

    expected_attempts: int

    expected_started_at: AwareDatetime | None

    expected_last_action_id: int | None

