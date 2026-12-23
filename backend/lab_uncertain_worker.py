"""
MARCHA — Laboratorio físico de entrega incierta.

Ejecutar exclusivamente contra restaurant_print_test.
Realiza una impresión física e inyecta un fallo
después de completar el envío TCP.

No utilizar en producción.
"""

import argparse
import logging
import time

from unittest.mock import patch

from sqlalchemy import text

from app.db.session import PrintSessionLocal

from app.services.print_worker import PrintWorker

from app.infrastructure.printing.printer_factory import (
    PrinterFactory,
)

from app.infrastructure.printing.network_policy import (
    PrinterNetworkPolicy,
)

from app.infrastructure.printing.drivers.escpos_network_printer import (
    EscPosNetworkPrinter,
)

from app.infrastructure.printing.exceptions import (
    PrinterSendError,
)


EXPECTED_DATABASE = "restaurant_print_test"
EXPECTED_HOST = "192.168.1.151"
EXPECTED_PORT = 9100


def read_queue():

    with PrintSessionLocal() as db:

        database = db.execute(
            text("SELECT current_database()")
        ).scalar_one()

        if database != EXPECTED_DATABASE:
            raise RuntimeError(
                f"Base de datos incorrecta: {database}"
            )

        rows = db.execute(
            text("""
                SELECT
                    id,
                    printer_id,
                    status::text AS status,
                    attempts
                FROM print_jobs
                WHERE status NOT IN (
                    'SENT',
                    'DISCARDED',
                    'CONFIRMED'
                )
                ORDER BY id
            """)
        ).mappings().all()

        return [dict(row) for row in rows]


def run(first_id: int, second_id: int):

    queue = read_queue()

    if (
        len(queue) != 2
        or [row["id"] for row in queue]
        != [first_id, second_id]
        or any(
            row["status"] != "PENDING"
            or row["attempts"] != 0
            for row in queue
        )
        or queue[0]["printer_id"]
        != queue[1]["printer_id"]
    ):
        raise RuntimeError(
            f"Cola inicial inesperada: {queue}"
        )

    with PrintSessionLocal() as db:

        printer = db.execute(
            text("""
                SELECT host, port
                FROM printers
                WHERE id = :printer_id
            """),
            {"printer_id": queue[0]["printer_id"]},
        ).mappings().one()

        if (
            printer["host"] != EXPECTED_HOST
            or printer["port"] != EXPECTED_PORT
        ):
            raise RuntimeError(
                "Destino de impresión incorrecto"
            )

    factory = PrinterFactory(
        network_policy=PrinterNetworkPolicy.from_env(),
    )

    worker = PrintWorker(
        printer_factory=factory,
    )

    original_send = EscPosNetworkPrinter._send
    injected = False

    def send_with_failure(self, data):

        nonlocal injected

        if injected:
            raise RuntimeError(
                "La inyección ya fue realizada"
            )

        if (
            self.host != EXPECTED_HOST
            or self.port != EXPECTED_PORT
        ):
            raise RuntimeError(
                "Destino físico inesperado"
            )

        # Transmisión TCP REAL.
        original_send(self, data)

        injected = True

        print(
            "[LAB] Envío real completado. "
            "Inyectando PrinterSendError.",
            flush=True,
        )

        raise PrinterSendError(
            "LAB: simulated uncertainty after real send"
        )

    deadline = time.monotonic() + 120

    with patch.object(
        EscPosNetworkPrinter,
        "_send",
        new=send_with_failure,
    ):

        while time.monotonic() < deadline:

            queue = read_queue()

            if [row["id"] for row in queue] != [
                first_id, second_id
            ]:
                raise RuntimeError(
                    f"Cola inesperada: {queue}"
                )

            first, second = queue

            if (
                second["status"] != "PENDING"
                or second["attempts"] != 0
            ):
                raise RuntimeError(
                    f"El segundo trabajo avanzó: {second}"
                )

            if first["status"] == "UNCERTAIN":

                if not injected:
                    raise RuntimeError(
                        "UNCERTAIN sin inyección"
                    )

                print("[OK] Entrega incierta registrada")
                print("[OK] Segundo trabajo pendiente")
                return

            if first["status"] not in (
                "PENDING",
                "RETRY_WAIT",
            ):
                raise RuntimeError(
                    f"Estado inesperado: {first}"
                )

            worker.run_once()

            time.sleep(0.25)

    raise RuntimeError(
        "Tiempo de prueba agotado"
    )


if __name__ == "__main__":

    logging.basicConfig(level=logging.INFO)

    parser = argparse.ArgumentParser()
    parser.add_argument("--first", type=int, required=True)
    parser.add_argument("--second", type=int, required=True)

    args = parser.parse_args()

    run(args.first, args.second)