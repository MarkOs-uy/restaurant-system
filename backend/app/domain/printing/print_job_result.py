from dataclasses import dataclass

from app.models.enums import PrintJobStatus


@dataclass(frozen=True, slots=True)
class PrintJobResult:

    status: PrintJobStatus

    error_code: str | None = None

    error_message: str | None = None