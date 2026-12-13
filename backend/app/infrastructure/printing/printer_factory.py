from app.models.printer import Printer

from app.models.enums import (
    PrinterDriverType,
    PrinterConnectionType,
)

from app.infrastructure.printing.printer_driver import (
    PrinterDriver,
)

from app.infrastructure.printing.network_policy import (
    PrinterNetworkPolicy,
)

from app.infrastructure.printing.printer_lock import (
    PrinterLock,
)

from app.infrastructure.printing.locked_printer_driver import (
    LockedPrinterDriver,
)

from app.infrastructure.printing.drivers.escpos_network_printer import (
    EscPosNetworkPrinter,
)

from app.infrastructure.printing.exceptions import (
    PrinterConfigurationError,
    PrinterUnsupportedDriverError,
)


class PrinterFactory:

    """
    Construye drivers de impresión protegidos
    mediante exclusión física por destino TCP.
    """

    def __init__(
        self,
        network_policy: PrinterNetworkPolicy,
        printer_lock: PrinterLock | None = None,
    ) -> None:

        self.network_policy = network_policy

        self.printer_lock = (
            printer_lock
            if printer_lock is not None
            else PrinterLock.from_env()
        )

    # ---------------------------------------------------
    # Construir driver
    # ---------------------------------------------------

    def create(
        self,
        printer: Printer,
    ) -> PrinterDriver:

        if (
            printer.driver_type
            == PrinterDriverType.ESCPOS

            and

            printer.connection_type
            == PrinterConnectionType.TCP
        ):

            if not printer.host or printer.port is None:

                raise PrinterConfigurationError(
                    "TCP printer requires host and port"
                )

            # Validar destino antes de construir el driver.

            self.network_policy.validate(
                printer.host,
                printer.port,
            )

            # Construir driver original.

            driver = EscPosNetworkPrinter(
                host=printer.host,
                port=printer.port,
                encoding=printer.encoding,
                escpos_code_page=printer.escpos_code_page,
                supports_cut=printer.supports_cut,
                disable_multibyte_mode=(
                    printer.disable_multibyte_mode
                ),
            )

            # Devolver driver protegido.

            return LockedPrinterDriver(
                driver=driver,
                printer_lock=self.printer_lock,
                host=printer.host,
                port=printer.port,
            )

        raise PrinterUnsupportedDriverError(
            "Unsupported printer driver or connection type"
        )