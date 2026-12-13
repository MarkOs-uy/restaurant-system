import subprocess

import sys

from pathlib import Path

from app.models.enums import PrintJobStatus

from test_print_job_model_manual import (
    TestRestaurantData,
)

from test_print_queue_concurrency import (
    ConcurrencyTestRunner,
    ensure_empty_database,
    prepare_jobs,
    read_job,
    claim_and_commit,
)


BACKEND_DIR = Path(__file__).resolve().parent

CRASH_EXIT_CODE = 99

CRASH_WORKER_ID = "CRASH_TEST_WORKER"


# -------------------------------------------------------
# Código ejecutado por el proceso hijo
# -------------------------------------------------------

CHILD_CODE = """
import os

import app.models

from app.db.session import SessionLocal

from app.domain.printing.print_queue_service import (
    PrintQueueService,
)

from test_print_queue_concurrency import (
    configure_transaction,
)

with SessionLocal.begin() as db:

    configure_transaction(db)

    queue = PrintQueueService(db)

    claim = queue.claim_next(
        worker_id="CRASH_TEST_WORKER"
    )

    if claim is None:

        raise RuntimeError(
            "No se obtuvo una reserva"
        )

# La reserva ya está confirmada.

print(
    f"Reserva confirmada: {claim.job_id}",
    flush=True,
)

# Terminar abruptamente el proceso sin ejecutar
# procedimientos normales de limpieza de Python.

os._exit(99)
"""


# -------------------------------------------------------
# Prueba de caída y recuperación
# -------------------------------------------------------

def test_worker_crash(
    data: TestRestaurantData,
):

    job_id = prepare_jobs(data)[0]

    # ---------------------------------------------------
    # Ejecutar proceso independiente
    # ---------------------------------------------------

    crashed = subprocess.run(
        [
            sys.executable,
            "-c",
            CHILD_CODE,
        ],
        cwd=BACKEND_DIR,
        capture_output=True,
        text=True,
        timeout=30,
    )

    print(crashed.stdout)

    assert (
        crashed.returncode
        == CRASH_EXIT_CODE
    ), (
        f"Código inesperado: "
        f"{crashed.returncode}. "
        f"stderr: {crashed.stderr}"
    )

    # subprocess.run ya esperó la finalización
    # del proceso hijo.

    # ---------------------------------------------------
    # Verificar persistencia de la reserva
    # ---------------------------------------------------

    job = read_job(job_id)

    assert (
        job["status"]
        == PrintJobStatus.PROCESSING
    )

    assert job["worker_id"] == CRASH_WORKER_ID

    assert job["claim_token"] is not None

    assert job["attempts"] == 1

    # Otro trabajador no debe recuperar
    # automáticamente la reserva.

    assert (
        claim_and_commit("ANOTHER_WORKER")
        is None
    )

    print(
        "        Reserva sobrevive a la caída"
    )

    # ---------------------------------------------------
    # Probar herramienta en modo inspección
    # ---------------------------------------------------

    inspection = subprocess.run(
        [
            sys.executable,
            "recover_print_jobs.py",
        ],
        cwd=BACKEND_DIR,
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert inspection.returncode == 0, (
        inspection.stderr
    )

    assert (
        "MODO INSPECCIÓN"
        in inspection.stdout
    )

    job = read_job(job_id)

    assert (
        job["status"]
        == PrintJobStatus.PROCESSING
    )

    print(
        "        Inspección no modifica reserva"
    )

    # ---------------------------------------------------
    # Ejecutar recuperación explícita
    #
    # Es seguro aquí porque el único propietario
    # de la reserva ya terminó y no existe
    # ningún trabajador automático activo.
    # ---------------------------------------------------

    recovery = subprocess.run(
        [
            sys.executable,
            "recover_print_jobs.py",
            "--apply",
            "--restaurant-id",
            str(data.restaurant_id),
        ],
        cwd=BACKEND_DIR,

        input="RECUPERAR restaurant_test\n",

        capture_output=True,
        text=True,
        timeout=30,
    )

    print(recovery.stdout)

    assert recovery.returncode == 0, (
        recovery.stderr
    )

    # ---------------------------------------------------
    # Verificar resultado persistido
    # ---------------------------------------------------

    job = read_job(job_id)

    assert (
        job["status"]
        == PrintJobStatus.UNCERTAIN
    )

    assert job["attempts"] == 1

    assert job["worker_id"] is None

    assert job["claim_token"] is None

    assert job["sent_at"] is None

    # El trabajo no puede volver a reservarse.

    assert (
        claim_and_commit("ANOTHER_WORKER")
        is None
    )

    print(
        "        Trabajo recuperado "
        "sin reintento automático"
    )


# -------------------------------------------------------
# Programa principal
# -------------------------------------------------------

def main() -> int:

    ensure_empty_database()

    runner = ConcurrencyTestRunner()

    runner.run(
        "Caída abrupta y recuperación segura",
        test_worker_crash,
    )

    ensure_empty_database()

    runner.summary()

    return 0 if runner.failed == 0 else 1


if __name__ == "__main__":

    raise SystemExit(main())