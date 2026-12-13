import logging
import time

from collections.abc import Callable

from app.infrastructure.printing.printer_driver import (
    PrinterDriver,
)

from app.infrastructure.printing.print_document import (
    PrintDocument,
)

from app.infrastructure.printing.exceptions import (
    PrinterConnectionError,
)


logger = logging.getLogger(__name__)


# -------------------------------------------------------
# Ejecutar operación con reintentos de conexión
# -------------------------------------------------------

def _execute_with_retry(
    operation: Callable[[], None],
    max_attempts: int,
    initial_delay: float,
) -> int:

    if max_attempts < 1:
        raise ValueError(
            "max_attempts must be greater than zero"
        )

    if initial_delay < 0:
        raise ValueError(
            "initial_delay cannot be negative"
        )

    for attempt in range(1, max_attempts + 1):

        try:

            operation()

            logger.info(
                "Print data sent successfully attempt=%s",
                attempt,
            )

            return attempt

        except PrinterConnectionError:

            logger.warning(
                "Printer connection failed attempt=%s/%s",
                attempt,
                max_attempts,
            )

            if attempt == max_attempts:
                raise

            delay = initial_delay * (2 ** (attempt - 1))

            logger.info(
                "Retrying printer connection in %.1f seconds",
                delay,
            )

            time.sleep(delay)

    raise RuntimeError("Unexpected end of print retry loop")


# -------------------------------------------------------
# Imprimir texto con reintentos
# -------------------------------------------------------

def print_with_retry(
    driver: PrinterDriver,
    text: str,
    cut: bool = True,
    max_attempts: int = 3,
    initial_delay: float = 1.0,
) -> int:

    return _execute_with_retry(
        operation=lambda: driver.print_text(
            text,
            cut=cut,
        ),
        max_attempts=max_attempts,
        initial_delay=initial_delay,
    )


# -------------------------------------------------------
# Imprimir documento con reintentos
# -------------------------------------------------------

def print_document_with_retry(
    driver: PrinterDriver,
    document: PrintDocument,
    cut: bool = True,
    max_attempts: int = 3,
    initial_delay: float = 1.0,
) -> int:

    return _execute_with_retry(
        operation=lambda: driver.print_document(
            document,
            cut=cut,
        ),
        max_attempts=max_attempts,
        initial_delay=initial_delay,
    )