from app.infrastructure.printing.printer_lock import (
    PrinterLock,
)


HOST = "192.168.1.151"

PORT = 9100


def main():

    printer_lock = PrinterLock.from_env()

    with printer_lock.acquire(HOST, PORT):

        print()

        print("BLOQUEO FÍSICO ADQUIRIDO")

        print(f"Destino: {HOST}:{PORT}")

        print(
            "La impresora permanecerá ocupada "
            "hasta presionar ENTER."
        )

        input()

    print("BLOQUEO FÍSICO LIBERADO")


if __name__ == "__main__":

    main()