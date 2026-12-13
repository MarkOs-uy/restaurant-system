from typing import Protocol

from app.infrastructure.printing.print_document import (
    PrintDocument,
)


class PrinterDriver(Protocol):

    """
    Contrato común para los drivers de impresión.
    """

    def print_text(
        self,
        text: str,
        cut: bool = True,
    ) -> None:
        ...

    def print_document(
        self,
        document: PrintDocument,
        cut: bool = True,
    ) -> None:
        ...