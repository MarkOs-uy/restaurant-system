import time

from sqlalchemy import select

from threading import Thread

from app.db.session import SessionLocal

from app.models.enums import PrintJobStatus

from app.models.printer import Printer

from app.models.print_job import PrintJob

from app.services.print_worker import PrintWorker

from app.infrastructure.printing.printer_factory import (
    PrinterFactory,
)

from app.infrastructure.printing.network_policy import (
    PrinterNetworkPolicy,
)

from test_print_queue_concurrency import (
    ensure_empty_database,
    ensure_test_database,
    prepare_restaurant,
    prepare_jobs,
    cleanup_restaurant,
    configure_transaction,
)


PRINTER_HOST = "192.168.1.151"

PRINTER_PORT = 9100

TEST_TIMEOUT = 90


# -------------------------------------------------------
# Consultar estado real del trabajo
# -------------------------------------------------------

def get_job_info(job_id: int):

    with SessionLocal() as db:

        ensure_test_database(db)

        job = db.execute(
            select(PrintJob).where(
                PrintJob.id == job_id
            )
        ).scalar_one()

        return {
            "status": job.status,
            "attempts": job.attempts,
            "next_attempt_at": job.next_attempt_at,
            "last_error_code": job.last_error_code,
            "last_error": job.last_error,
        }


# -------------------------------------------------------
# Programa principal
# -------------------------------------------------------

def main() -> int:

    ensure_empty_database()

    print()

    print(
        "MARCHA - PRUEBA FÍSICA DE PRINTWORKER"
    )

    print(
        f"Destino: {PRINTER_HOST}:{PRINTER_PORT}"
    )

    print()

    confirmation = input(
        "Se enviará una comanda REAL. "
        "Escribí IMPRIMIR para continuar: "
    )

    if confirmation != "IMPRIMIR":

        print("Prueba cancelada")

        return 0

    # Validar configuración de red antes de
    # crear los registros temporales.

    policy = PrinterNetworkPolicy.from_env()

    policy.validate(
        PRINTER_HOST,
        PRINTER_PORT,
    )

    factory = PrinterFactory(
        network_policy=policy
    )

    data = prepare_restaurant()

    successful = False

    worker = None

    thread = None

    try:

        # ------------------------------------------------
        # Configurar impresora física
        # ------------------------------------------------

        with SessionLocal.begin() as db:

            configure_transaction(db)

            printer = db.get(
                Printer,
                data.printer_1_id,
            )

            printer.host = PRINTER_HOST

            printer.port = PRINTER_PORT

            printer.active = True

            db.flush()

        # ------------------------------------------------
        # Crear trabajo confirmado
        # ------------------------------------------------

        job_id = prepare_jobs(data)[0]

        print()

        print(
            f"Trabajo creado: {job_id}"
        )

        print("Estado inicial: PENDING")

        # ------------------------------------------------
        # Crear trabajador real
        # ------------------------------------------------

        worker = PrintWorker(
            printer_factory=factory,
            worker_id="PHYSICAL_TEST_WORKER",
        )

        thread = Thread(
            target=worker.run,
            name="PhysicalAutonomousWorker",
            daemon=False,
        )

        thread.start()

        started = time.monotonic()

        previous_info = None

        # ------------------------------------------------
        # Procesar hasta obtener un resultado definitivo
        # ------------------------------------------------

        while (
            time.monotonic() - started
            < TEST_TIMEOUT
        ):

            info = get_job_info(job_id)

            if info != previous_info:

                print(
                    f"Estado: {info['status'].value} "
                    f"| Intentos: {info['attempts']}"
                )

                if info["last_error"]:

                    print(
                        "Último error:",
                        info["last_error"],
                    )

                previous_info = info

            if info["status"] == PrintJobStatus.SENT:

                successful = True

                print()

                print(
                    "DATOS ENVIADOS CORRECTAMENTE"
                )

                print(
                    "Intentos realizados:",
                    info["attempts"],
                )

                print(
                    "Tiempo transcurrido:",
                    round(
                        time.monotonic() - started,
                        2,
                    ),
                    "segundos",
                )

                break

            if info["status"] in (
                PrintJobStatus.FAILED,
                PrintJobStatus.BLOCKED,
                PrintJobStatus.UNCERTAIN,
                PrintJobStatus.DISCARDED,
            ):

                print()

                print(
                    "La prueba terminó sin "
                    "un envío confirmado por el driver."
                )

                break

            time.sleep(0.5)

    finally:

        if worker is not None:

            worker.stop()

        if (
            thread is not None
            and thread.ident is not None
        ):

            thread.join(timeout=30)

            if thread.is_alive():

                raise RuntimeError(
                    "El trabajador continúa activo. "
                    "No se eliminarán los registros "
                    "temporales."
                )

        if worker is not None:

            print()

            print(
                "Estado final del trabajador:",
                worker.monitor.snapshot(False)["phase"],
            )

        if successful:

            cleanup_restaurant(data)

            ensure_empty_database()

            print()

            print(
                "LIMPIEZA FINAL COMPLETADA"
            )

        else:

            # Conservar información para investigar
            # el fallo desde DBeaver.

            print()

            print(
                "Se conservaron los registros "
                "temporales para diagnóstico."
            )

            print(
                "Restaurante:",
                data.restaurant_id,
            )

            print(
                "Nombre:",
                data.restaurant_name,
            )

    return 0 if successful else 1


if __name__ == "__main__":

    raise SystemExit(main())