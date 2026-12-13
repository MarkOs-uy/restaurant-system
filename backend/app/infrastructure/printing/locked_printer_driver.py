from app.infrastructure.printing.printer_driver import (
    PrinterDriver,
)

from app.infrastructure.printing.printer_lock import (
    PrinterLock,
)

from app.infrastructure.printing.print_document import (
    PrintDocument,
)


class LockedPrinterDriver:

    """
    Decorador que garantiza acceso exclusivo
    al destino físico durante cada operación
    de impresión.
    """

    def __init__(
        self,
        driver: PrinterDriver,
        printer_lock: PrinterLock,
        host: str,
        port: int,
    ) -> None:

        self.driver = driver

        self.printer_lock = printer_lock

        self.host = host

        self.port = port

    # ---------------------------------------------------
    # Imprimir texto
    # ---------------------------------------------------

    def print_text(
        self,
        text: str,
        cut: bool = True,
    ) -> None:

        with self.printer_lock.acquire(
            host=self.host,
            port=self.port,
        ):

            self.driver.print_text(
                text,
                cut=cut,
            )

    # ---------------------------------------------------
    # Imprimir documento
    # ---------------------------------------------------

    def print_document(
        self,
        document: PrintDocument,
        cut: bool = True,
    ) -> None:

        with self.printer_lock.acquire(
            host=self.host,
            port=self.port,
        ):

            self.driver.print_document(
                document,
                cut=cut,
            )