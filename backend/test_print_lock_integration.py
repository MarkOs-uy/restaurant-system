from datetime import timedelta

from tempfile import TemporaryDirectory

from unittest.mock import Mock

from sqlalchemy import select, func

from app.db.session import SessionLocal

from app.models.enums import PrintJobStatus

from app.models.print_job import PrintJob

from app.models.printer import Printer

from app.domain.errors.error_codes import ErrorCode

from app.services.print_worker import PrintWorker

from app.infrastructure.printing.printer_lock import (
    PrinterLock,
)

from app.infrastructure.printing.printer_factory import (
    PrinterFactory,
)

from app.infrastructure.printing.locked_printer_driver import (
    LockedPrinterDriver,
)

from test_print_job_model_manual import (
    TestRestaurantData,
)

from test_print_queue_concurrency import (
    ConcurrencyTestRunner,
    ensure_empty_database,
    configure_transaction,
    prepare_jobs,
    read_job,
)


# -------------------------------------------------------
# Obtener destino de impresora ficticia
# -------------------------------------------------------

def get_endpoint(
    printer_id: int,
) -> tuple[str, int]:

    with SessionLocal() as db:

        configure_transaction(db)

        printer = db.get(
            Printer,
            printer_id,
        )

        assert printer is not None

        return printer.host, printer.port


# -------------------------------------------------------
# Construir trabajador con driver protegido simulado
# -------------------------------------------------------

def build_worker(
    printer_lock: PrinterLock,
):

    raw_driver = Mock()

    factory = Mock(
        spec=PrinterFactory
    )

    def create_driver(printer):

        return LockedPrinterDriver(
            driver=raw_driver,
            printer_lock=printer_lock,
            host=printer.host,
            port=printer.port,
        )

    factory.create.side_effect = create_driver

    worker = PrintWorker(
        printer_factory=factory,
        worker_id="LOCK_INTEGRATION_WORKER",
    )

    return worker, raw_driver


# -------------------------------------------------------
# Adelantar vencimiento de próximo intento
# -------------------------------------------------------

def make_job_available(
    job_id: int,
) -> None:

    with SessionLocal.begin() as db:

        configure_transaction(db)

        job = db.get(
            PrintJob,
            job_id,
        )

        now = db.execute(
            select(func.clock_timestamp())
        ).scalar_one()

        job.next_attempt_at = (
            now - timedelta(seconds=1)
        )

        db.flush()


# -------------------------------------------------------
# 1. Impresora ocupada no consume intento
# -------------------------------------------------------

def test_busy_does_not_consume_attempt(
    data: TestRestaurantData,
):

    job_id = prepare_jobs(data)[0]

    host, port = get_endpoint(
        data.printer_1_id
    )

    with TemporaryDirectory() as directory:

        printer_lock = PrinterLock(directory)

        worker, driver = build_worker(
            printer_lock
        )

        with printer_lock.acquire(host, port):

            assert worker.run_once() is True

            job = read_job(job_id)

            assert (
                job["status"]
                == PrintJobStatus.RETRY_WAIT
            )

            assert job["attempts"] == 0

            assert job["claim_token"] is None

            assert job["worker_id"] is None

            driver.print_document.assert_not_called()

            with SessionLocal() as db:

                configure_transaction(db)

                persisted = db.get(
                    PrintJob,
                    job_id,
                )

                assert (
                    persisted.last_error_code
                    == ErrorCode.PRINTER_BUSY.value
                )


# -------------------------------------------------------
# 2. Contención repetida no agota los seis intentos
# -------------------------------------------------------

def test_repeated_contention(
    data: TestRestaurantData,
):

    job_id = prepare_jobs(data)[0]

    host, port = get_endpoint(
        data.printer_1_id
    )

    with TemporaryDirectory() as directory:

        printer_lock = PrinterLock(directory)

        worker, driver = build_worker(
            printer_lock
        )

        with printer_lock.acquire(host, port):

            # Superamos deliberadamente el límite
            # de seis intentos de impresión.

            for _ in range(10):

                make_job_available(job_id)

                assert worker.run_once() is True

                job = read_job(job_id)

                assert (
                    job["status"]
                    == PrintJobStatus.RETRY_WAIT
                )

                assert job["attempts"] == 0

            driver.print_document.assert_not_called()


# -------------------------------------------------------
# 3. Imprimir después de liberar el bloqueo
# -------------------------------------------------------

def test_recovery_after_contention(
    data: TestRestaurantData,
):

    job_id = prepare_jobs(data)[0]

    host, port = get_endpoint(
        data.printer_1_id
    )

    with TemporaryDirectory() as directory:

        printer_lock = PrinterLock(directory)

        worker, driver = build_worker(
            printer_lock
        )

        with printer_lock.acquire(host, port):

            assert worker.run_once() is True

            driver.print_document.assert_not_called()

        # Simular que venció la espera de un segundo.

        make_job_available(job_id)

        assert worker.run_once() is True

        job = read_job(job_id)

        assert (
            job["status"]
            == PrintJobStatus.SENT
        )

        assert job["attempts"] == 1

        driver.print_document.assert_called_once()


# -------------------------------------------------------
# 4. Contención no bloquea otra impresora
# -------------------------------------------------------

def test_independent_printer(
    data: TestRestaurantData,
):

    first_job_id = prepare_jobs(
        data,
        printer_number=1,
    )[0]

    second_job_id = prepare_jobs(
        data,
        printer_number=2,
    )[0]

    host, port = get_endpoint(
        data.printer_1_id
    )

    with TemporaryDirectory() as directory:

        printer_lock = PrinterLock(directory)

        worker, driver = build_worker(
            printer_lock
        )

        with printer_lock.acquire(host, port):

            # Primera comanda: impresora ocupada.

            assert worker.run_once() is True

            # Asegurar que el trabajo aplazado
            # todavía no vuelva a estar disponible.

            with SessionLocal.begin() as db:

                configure_transaction(db)

                job = db.get(
                    PrintJob,
                    first_job_id,
                )

                now = db.execute(
                    select(func.clock_timestamp())
                ).scalar_one()

                job.next_attempt_at = (
                    now + timedelta(hours=1)
                )

                db.flush()

            # Segunda comanda: otra impresora.

            assert worker.run_once() is True

            first = read_job(first_job_id)

            second = read_job(second_job_id)

            assert (
                first["status"]
                == PrintJobStatus.RETRY_WAIT
            )

            assert first["attempts"] == 0

            assert (
                second["status"]
                == PrintJobStatus.SENT
            )

            assert second["attempts"] == 1

            driver.print_document.assert_called_once()


# -------------------------------------------------------
# 5. Dos registros para un mismo dispositivo físico
# -------------------------------------------------------

def test_same_physical_endpoint(
    data: TestRestaurantData,
):

    first_job_id = prepare_jobs(
        data,
        printer_number=1,
    )[0]

    second_job_id = prepare_jobs(
        data,
        printer_number=2,
    )[0]

    host, port = get_endpoint(
        data.printer_1_id
    )

    # Configurar ambos registros con el mismo destino.

    with SessionLocal.begin() as db:

        configure_transaction(db)

        second_printer = db.get(
            Printer,
            data.printer_2_id,
        )

        second_printer.host = host

        second_printer.port = port

        db.flush()

    with TemporaryDirectory() as directory:

        printer_lock = PrinterLock(directory)

        worker, driver = build_worker(
            printer_lock
        )

        with printer_lock.acquire(host, port):

            assert worker.run_once() is True

            # Evitar que el primer trabajo vuelva a
            # competir antes de comprobar el segundo.

            with SessionLocal.begin() as db:

                configure_transaction(db)

                job = db.get(
                    PrintJob,
                    first_job_id,
                )

                now = db.execute(
                    select(func.clock_timestamp())
                ).scalar_one()

                job.next_attempt_at = (
                    now + timedelta(hours=1)
                )

                db.flush()

            assert worker.run_once() is True

            first = read_job(first_job_id)

            second = read_job(second_job_id)

            assert (
                first["status"]
                == PrintJobStatus.RETRY_WAIT
            )

            assert (
                second["status"]
                == PrintJobStatus.RETRY_WAIT
            )

            assert first["attempts"] == 0

            assert second["attempts"] == 0

            driver.print_document.assert_not_called()

        # Liberar el bloqueo y procesar ambos trabajos.

        make_job_available(first_job_id)

        make_job_available(second_job_id)

        assert worker.run_once() is True

        assert worker.run_once() is True

        assert (
            read_job(first_job_id)["status"]
            == PrintJobStatus.SENT
        )

        assert (
            read_job(second_job_id)["status"]
            == PrintJobStatus.SENT
        )

        assert driver.print_document.call_count == 2


# -------------------------------------------------------
# Programa principal
# -------------------------------------------------------

def main() -> int:

    ensure_empty_database()

    runner = ConcurrencyTestRunner()

    runner.run(
        "Impresora ocupada no consume intento",
        test_busy_does_not_consume_attempt,
    )

    runner.run(
        "Contención repetida no agota intentos",
        test_repeated_contention,
    )

    runner.run(
        "Impresión después de liberar bloqueo",
        test_recovery_after_contention,
    )

    runner.run(
        "Contención no bloquea otra impresora",
        test_independent_printer,
    )

    runner.run(
        "Dos registros comparten bloqueo físico",
        test_same_physical_endpoint,
    )

    ensure_empty_database()

    print()

    print("LIMPIEZA FINAL COMPLETADA")

    runner.summary()

    return 0 if runner.failed == 0 else 1


if __name__ == "__main__":

    raise SystemExit(main())