from pydantic import Field, ConfigDict

from .base import BaseSchema


# -------------------------------------------------------
# Crear estación
# -------------------------------------------------------

class StationCreate(BaseSchema):

    model_config = ConfigDict(
        extra="forbid"
    )

    name: str

    printer_id: int | None = Field(
        default=None,
        gt=0
    )

    printer_enabled: bool = False


# -------------------------------------------------------
# Actualizar estación
# -------------------------------------------------------

class StationUpdate(BaseSchema):

    model_config = ConfigDict(
        extra="forbid"
    )

    name: str | None = None

    printer_id: int | None = Field(
        default=None,
        gt=0
    )

    printer_enabled: bool | None = None


# -------------------------------------------------------
# Referencia simplificada a una estación
# -------------------------------------------------------

class StationRef(BaseSchema):

    id: int

    name: str


# -------------------------------------------------------
# Respuesta completa
# -------------------------------------------------------

class StationResponse(BaseSchema):

    id: int

    name: str

    active: bool

    printer_id: int | None

    printer_enabled: bool