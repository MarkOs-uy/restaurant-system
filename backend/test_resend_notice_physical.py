from app.infrastructure.printing.drivers.escpos_network_printer import (
    EscPosNetworkPrinter,
)

from app.infrastructure.printing.locked_printer_driver import (
    LockedPrinterDriver,
)

from app.infrastructure.printing.printer_lock import (
    PrinterLock,
)

from app.infrastructure.printing.network_policy import (
    PrinterNetworkPolicy,
)

from app.infrastructure.printing.print_document import (
    PrintDocument,
    PrintLine,
)

from app.infrastructure.printing.resend_notice import (
    add_authorized_resend_notice,
)

from app.infrastructure.printing.print_retry import (
    print_document_with_retry,
)


HOST = "192.168.1.151"

PORT = 9100

CHARS_PER_LINE = 48


def main():

    print()

    print("MARCHA - PRUEBA FÍSICA DE REENVÍO")

    print(f"Destino: {HOST}:{PORT}")

    confirmation = input(
        "Escribí IMPRIMIR para continuar: "
    )

    if confirmation != "IMPRIMIR":

        print("Prueba cancelada")

        return

    # Validar política de red.

    policy = PrinterNetworkPolicy.from_env()

    policy.validate(
        HOST,
        PORT,
    )

    # Construir driver físico.

    raw_driver = EscPosNetworkPrinter(
        host=HOST,
        port=PORT,
        encoding="cp850",
        escpos_code_page=2,
        supports_cut=True,
        disable_multibyte_mode=True,
    )

    # Proteger el driver con el bloqueo físico.

    driver = LockedPrinterDriver(
        driver=raw_driver,

        printer_lock=PrinterLock.from_env(),

        host=HOST,

        port=PORT,
    )

    # Construir documento de prueba.

    original = PrintDocument(
        lines=(

            PrintLine(
                text="MARCHA - PRUEBA".center(
                    CHARS_PER_LINE
                ),
                bold=True,
            ),

            PrintLine(
                text="MESA 22".center(
                    CHARS_PER_LINE
                ),
                bold=True,
            ),

            PrintLine(
                text="-" * CHARS_PER_LINE
            ),

            PrintLine(
                text="2 x Milanesa napolitana",
                bold=True,
            ),

            PrintLine(
                text="SIN SAL",
                bold=True,
            ),

            PrintLine(
                text="1 x Papas fritas",
                bold=True,
            ),

            PrintLine(
                text="-" * CHARS_PER_LINE
            ),

            PrintLine(
                text="TOTAL UNIDADES: 3"
            ),

            PrintLine(
                text="Documento de diagnóstico"
            ),
        ),
    )

    document = add_authorized_resend_notice(
        document=original,
        chars_per_line=CHARS_PER_LINE,
    )

    print()

    print(document.to_plain_text())

    attempts = print_document_with_retry(
        driver=driver,
        document=document,
        cut=True,
        max_attempts=3,
        initial_delay=1.0,
    )

    print()

    print("DATOS ENVIADOS CORRECTAMENTE")

    print(f"Intentos realizados: {attempts}")


if __name__ == "__main__":

    main()