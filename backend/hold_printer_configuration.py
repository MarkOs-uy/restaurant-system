import argparse

from app.infrastructure.printing.printer_lock import (
    PrinterLock,
)


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "printer_id",
        type=int,
    )

    args = parser.parse_args()

    if args.printer_id <= 0:

        parser.error(
            "printer_id debe ser positivo"
        )

    lock = PrinterLock.from_env()

    with lock.acquire_configuration(
        args.printer_id
    ):

        print()

        print(
            "BLOQUEO DE CONFIGURACIÓN ADQUIRIDO"
        )

        print(
            f"Impresora: {args.printer_id}"
        )

        print(
            "Presioná ENTER para liberar."
        )

        input()

    print(
        "BLOQUEO DE CONFIGURACIÓN LIBERADO"
    )


if __name__ == "__main__":

    main()