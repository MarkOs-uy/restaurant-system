from ipaddress import IPv4Address
from typing import Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from .base import BaseSchema, TimestampSchema

from app.models.enums import (
    PrinterDriverType,
    PrinterConnectionType,
)


# -----------------------------------------------------------------------------
# Tipos admitidos inicialmente por el sistema de impresión.
# -----------------------------------------------------------------------------

PrinterEncoding = Literal[
    "cp437",
    "cp850",
    "cp858",
    "cp1252",
]

PrinterPaperWidth = Literal[58, 80]


# -----------------------------------------------------------------------------
# Schema base
# -----------------------------------------------------------------------------

class PrinterBase(BaseModel):

    model_config = ConfigDict(
        str_strip_whitespace=True,
        extra="forbid",
    )

    name: str = Field(
        min_length=1,
        max_length=100,
    )

    driver_type: PrinterDriverType = (
        PrinterDriverType.ESCPOS
    )

    connection_type: PrinterConnectionType = (
        PrinterConnectionType.TCP
    )

    # -------------------------------------------------------------------------
    # Configuración de conexión
    # -------------------------------------------------------------------------

    host: str | None = None

    port: int | None = Field(
        default=9100,
        ge=1,
        le=65535,
    )

    # -------------------------------------------------------------------------
    # Configuración del papel
    # -------------------------------------------------------------------------

    paper_width_mm: PrinterPaperWidth = 80

    chars_per_line: int = Field(
        default=42,
        ge=16,
        le=100,
    )

    # -------------------------------------------------------------------------
    # Configuración de caracteres
    # -------------------------------------------------------------------------

    encoding: PrinterEncoding = "cp850"

    escpos_code_page: int | None = Field(
        default=None,
        ge=0,
        le=255,
    )

    disable_multibyte_mode: bool = False

    # -------------------------------------------------------------------------
    # Capacidades y estado
    # -------------------------------------------------------------------------

    supports_cut: bool = True

    active: bool = True

    # -------------------------------------------------------------------------
    # Validar dirección IPv4
    # -------------------------------------------------------------------------

    @field_validator("host")
    @classmethod
    def validate_host(
        cls,
        value: str | None,
    ) -> str | None:

        if value is None:
            return None

        try:
            return str(IPv4Address(value))

        except ValueError as exc:
            raise ValueError(
                "Debe proporcionar una dirección IPv4 válida."
            ) from exc

    # -------------------------------------------------------------------------
    # Validar coherencia de la configuración completa
    # -------------------------------------------------------------------------

    @model_validator(mode="after")
    def validate_connection(self) -> Self:

        if self.connection_type == PrinterConnectionType.TCP:

            if not self.host:
                raise ValueError(
                    "La dirección IP es obligatoria "
                    "para impresoras TCP."
                )

            if self.port is None:
                raise ValueError(
                    "El puerto es obligatorio "
                    "para impresoras TCP."
                )

        return self


# -----------------------------------------------------------------------------
# Crear impresora
# -----------------------------------------------------------------------------

class PrinterCreate(PrinterBase):
    pass


# -----------------------------------------------------------------------------
# Actualizar impresora
#
# Todos los campos son opcionales porque la actualización será parcial.
# La configuración completa resultante se validará en PrinterService.
# -----------------------------------------------------------------------------

class PrinterUpdate(BaseModel):

    model_config = ConfigDict(
        str_strip_whitespace=True,
        extra="forbid",
    )

    name: str | None = Field(
        default=None,
        min_length=1,
        max_length=100,
    )

    driver_type: PrinterDriverType | None = None

    connection_type: PrinterConnectionType | None = None

    host: str | None = None

    port: int | None = Field(
        default=None,
        ge=1,
        le=65535,
    )

    paper_width_mm: PrinterPaperWidth | None = None

    chars_per_line: int | None = Field(
        default=None,
        ge=16,
        le=100,
    )

    encoding: PrinterEncoding | None = None

    escpos_code_page: int | None = Field(
        default=None,
        ge=0,
        le=255,
    )

    disable_multibyte_mode: bool | None = None

    supports_cut: bool | None = None

    active: bool | None = None

    @field_validator("host")
    @classmethod
    def validate_host(
        cls,
        value: str | None,
    ) -> str | None:

        return PrinterBase.validate_host(value)


# -----------------------------------------------------------------------------
# Respuesta
#
# Representa los datos persistidos. No impone las limitaciones de escritura
# de la primera versión sobre configuraciones existentes en la base de datos.
# -----------------------------------------------------------------------------

class PrinterResponse(TimestampSchema):

    id: int

    restaurant_id: int

    name: str

    driver_type: PrinterDriverType

    connection_type: PrinterConnectionType

    host: str | None

    port: int | None

    paper_width_mm: int

    chars_per_line: int

    encoding: str

    escpos_code_page: int | None

    disable_multibyte_mode: bool

    supports_cut: bool

    active: bool

# -----------------------------------------------------------------------------
# Respuesta
#
# Representa la respuesta de una impresión. 
# Se utiliza para indicar si la impresión fue enviada correctamente al driver.
# -----------------------------------------------------------------------------
class PrinterTestResponse(BaseSchema):

    printer_id: int

    status: Literal["sent"]

    message: str

    attempts: int

    physical_print_confirmed: bool = False