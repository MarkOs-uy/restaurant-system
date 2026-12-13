from uuid import uuid4

from datetime import timedelta

from contextlib import contextmanager

from unittest.mock import patch

from fastapi import Depends
from fastapi.testclient import TestClient

from sqlalchemy import select, func
from sqlalchemy.orm import Session

from app.main import app

from app.db.session import SessionLocal, get_db

from app.dependencies.roles import admin_only

from app.models.user import User
from app.models.printer import Printer
from app.models.print_job import PrintJob

from app.models.enums import PrintJobStatus

from app.domain.printing.print_job_admin_service import (
    PrintJobAdminService,
)

from test_print_queue_concurrency import (
    ConcurrencyTestRunner,
    ensure_empty_database,
    configure_transaction,
    prepare_jobs,
    claim_and_commit,
    read_job,
    cleanup_restaurant,
)

from test_print_job_admin_service import (
    prepare_job,
    configure_actor,
    count_actions,
    with_active_admin,
)

from test_print_job_model_manual import (
    create_test_restaurant,
)


BASE_URL = "/api/print-jobs"


# -------------------------------------------------------
# Cliente HTTP para un restaurante temporal
# -------------------------------------------------------

@contextmanager
def api_client(data):

    """
    Utiliza el router real y PostgreSQL real.

    Sustituye exclusivamente la autenticación
    por una identidad de pruebas.

    No ejecuta el lifespan de FastAPI.
    """

    def test_db():

        with SessionLocal() as db:

            configure_transaction(db)

            yield db

    def test_admin(
        db: Session = Depends(get_db),
    ):

        user = db.get(
            User,
            data.user_id,
        )

        assert user is not None

        assert (
            user.restaurant_id
            == data.restaurant_id
        )

        return user

    original_overrides = (
        app.dependency_overrides.copy()
    )

    app.dependency_overrides[get_db] = test_db

    app.dependency_overrides[admin_only] = test_admin

    client = TestClient(
        app,
        raise_server_exceptions=False,
    )

    try:

        yield client

    finally:

        client.close()

        app.dependency_overrides.clear()

        app.dependency_overrides.update(
            original_overrides
        )


# -------------------------------------------------------
# Comprobar código HTTP
# -------------------------------------------------------

def expect_status(response, expected):

    assert response.status_code == expected, (

        f"HTTP esperado: {expected}; "

        f"obtenido: {response.status_code}; "

        f"respuesta: {response.text}"
    )

    return response.json()


# -------------------------------------------------------
# Construir solicitud utilizando la API real
# -------------------------------------------------------

def build_body(
    client,
    job_id,
    **overrides,
):

    response = client.get(
        f"{BASE_URL}/{job_id}/action-state"
    )

    state = expect_status(
        response,
        200,
    )

    body = {

        "operation_id": str(uuid4()),

        "reason": "Resolución mediante API de prueba",

        **state,
    }

    body.update(overrides)

    return body


# -------------------------------------------------------
# Comprobar error de dominio HTTP
# -------------------------------------------------------

def expect_error(
    response,
    http_status,
    error_code,
):

    body = expect_status(
        response,
        http_status,
    )

    assert body["error"] == error_code, body

    return body

def test_empty_list(data):

    with api_client(data) as client:

        response = client.get(
            f"{BASE_URL}/"
        )

        assert expect_status(
            response,
            200,
        ) == []

def test_list_filters(data):

    job_ids = prepare_jobs(
        data,
        quantity=2,
    )

    failed_id = prepare_job(
        data,
        PrintJobStatus.FAILED,
        attempts=6,
    )

    with api_client(data) as client:

        response = client.get(
            f"{BASE_URL}/",

            params={
                "status": "PENDING",
            },
        )

        jobs = expect_status(
            response,
            200,
        )

        assert [
            job["id"]
            for job in jobs
        ] == list(reversed(job_ids))

        response = client.get(
            f"{BASE_URL}/",

            params={
                "status": "FAILED",
            },
        )

        jobs = expect_status(
            response,
            200,
        )

        assert len(jobs) == 1

        assert jobs[0]["id"] == failed_id

        response = client.get(
            f"{BASE_URL}/",

            params={
                "printer_id": data.printer_1_id,

                "station_id": data.kitchen_id,

                "order_id": data.order_id,

                "limit": 1,

                "offset": 1,
            },
        )

        jobs = expect_status(
            response,
            200,
        )

        assert len(jobs) == 1

        assert jobs[0]["id"] == job_ids[-1]

        assert "payload" not in jobs[0]

        assert "claim_token" not in jobs[0]

        assert "worker_id" not in jobs[0]

def test_job_detail(data):

    job_id = prepare_jobs(data)[0]

    with api_client(data) as client:

        response = client.get(
            f"{BASE_URL}/{job_id}"
        )

        job = expect_status(
            response,
            200,
        )

        assert job["id"] == job_id

        assert job["status"] == "PENDING"

        assert job["payload"]["order_id"] == (
            data.order_id
        )

        assert job["authorized_resend"] is False

        assert job["retry_cycle_start_attempt"] == 0

        assert "claim_token" not in job

        assert "worker_id" not in job

def test_invalid_parameters(data):

    with api_client(data) as client:

        for params in (

            {"limit": 0},

            {"limit": 501},

            {"offset": -1},

            {"printer_id": 0},

            {"station_id": -1},

            {"order_id": 0},

            {"status": "UNKNOWN"},

        ):

            response = client.get(
                f"{BASE_URL}/",

                params=params,
            )

            expect_status(
                response,
                422,
            )

        expect_status(
            client.get(f"{BASE_URL}/0"),
            422,
        )

def test_missing_job(data):

    missing_id = 2147483647

    with api_client(data) as client:

        for suffix in (

            "",

            "/actions",

            "/action-state",
        ):

            response = client.get(
                f"{BASE_URL}/{missing_id}{suffix}"
            )

            expect_error(
                response,

                404,

                "print_job_not_found",
            )

def test_invalid_payload_detail(data):

    job_id = prepare_job(
        data,

        PrintJobStatus.FAILED,

        attempts=1,
    )

    with SessionLocal.begin() as db:

        configure_transaction(db)

        job = db.get(PrintJob, job_id)

        job.payload = {
            "invalid": True,
        }

    with api_client(data) as client:

        response = client.get(
            f"{BASE_URL}/{job_id}"
        )

        expect_error(
            response,

            409,

            "print_job_invalid_payload",
        )

        response = client.get(
            f"{BASE_URL}/"
        )

        jobs = expect_status(
            response,
            200,
        )

        assert jobs[0]["id"] == job_id

        body = build_body(
            client,
            job_id,
        )

        response = client.post(
            f"{BASE_URL}/{job_id}/discard",

            json=body,
        )

        expect_status(
            response,
            200,
        )

    assert (
        read_job(job_id)["status"]
        == PrintJobStatus.DISCARDED
    )

def test_all_administrative_routes(data):

    scenarios = (

        (
            PrintJobStatus.PENDING,

            "discard",

            "DISCARDED",

            {},
        ),

        (
            PrintJobStatus.RETRY_WAIT,

            "retry-now",

            "RETRY_WAIT",

            {},
        ),

        (
            PrintJobStatus.BLOCKED,

            "unblock",

            "PENDING",

            {},
        ),

        (
            PrintJobStatus.FAILED,

            "retry-failed",

            "PENDING",

            {
                "additional_attempts": 6,
            },
        ),

        (
            PrintJobStatus.UNCERTAIN,

            "confirm-delivery",

            "CONFIRMED",

            {},
        ),

        (
            PrintJobStatus.UNCERTAIN,

            "retry-uncertain",

            "PENDING",

            {
                "additional_attempts": 6,

                "duplicate_risk_acknowledged": True,
            },
        ),
    )

    with api_client(data) as client:

        for (
            initial_status,

            route,

            resulting_status,

            extra,
        ) in scenarios:

            job_id = prepare_job(
                data,

                initial_status,

                attempts=(
                    0
                    if initial_status
                    == PrintJobStatus.PENDING
                    else 2
                ),
            )

            body = build_body(
                client,

                job_id,

                **extra,
            )

            response = client.post(
                f"{BASE_URL}/{job_id}/{route}",

                json=body,
            )

            action = expect_status(
                response,
                200,
            )

            assert action["print_job_id"] == job_id

            assert action["actor_id"] == data.user_id

            assert (
                action["resulting_status"]
                == resulting_status
            )

            # Otra sesión debe poder observar
            # la modificación ya confirmada.

            job = read_job(job_id)

            assert (
                job["status"].value
                == resulting_status
            )

            response = client.get(
                f"{BASE_URL}/{job_id}/actions"
            )

            history = expect_status(
                response,
                200,
            )

            assert len(history) == 1

            assert history[0]["id"] == action["id"]

            print(f"        {route}: HTTP 200")

    assert count_actions(data) == 6

def test_idempotent_http_replay(data):

    job_id = prepare_job(
        data,

        PrintJobStatus.FAILED,

        attempts=6,
    )

    with api_client(data) as client:

        body = build_body(
            client,

            job_id,

            additional_attempts=6,
        )

        url = (
            f"{BASE_URL}/{job_id}/retry-failed"
        )

        first = expect_status(
            client.post(url, json=body),
            200,
        )

        second = expect_status(
            client.post(url, json=body),
            200,
        )

        assert first == second

        assert first["resulting_max_attempts"] == 12

    assert count_actions(data) == 1

def test_http_conflicts(data):

    job_id = prepare_job(
        data,

        PrintJobStatus.FAILED,

        attempts=6,
    )

    with api_client(data) as client:

        original = build_body(
            client,

            job_id,

            additional_attempts=6,
        )

        url = (
            f"{BASE_URL}/{job_id}/retry-failed"
        )

        expect_status(
            client.post(url, json=original),
            200,
        )

        different = {

            **original,

            "additional_attempts": 10,
        }

        expect_error(

            client.post(
                url,
                json=different,
            ),

            409,

            "print_job_action_idempotency_conflict",
        )

        stale = {

            **original,

            "operation_id": str(uuid4()),
        }

        expect_error(

            client.post(
                url,
                json=stale,
            ),

            409,

            "print_job_action_state_conflict",
        )

    assert count_actions(data) == 1

def test_processing_protection(data):

    job_id = prepare_jobs(data)[0]

    claim = claim_and_commit(
        "API_TEST_WORKER"
    )

    assert claim is not None

    assert claim.job_id == job_id

    with api_client(data) as client:

        body = build_body(
            client,
            job_id,
        )

        response = client.post(

            f"{BASE_URL}/{job_id}/discard",

            json=body,
        )

        expect_error(

            response,

            409,

            "print_job_invalid_status",
        )

    job = read_job(job_id)

    assert (
        job["status"]
        == PrintJobStatus.PROCESSING
    )

    assert job["claim_token"] == claim.claim_token

    assert count_actions(data) == 0

def test_invalid_action_body(data):

    job_id = prepare_job(
        data,

        PrintJobStatus.UNCERTAIN,

        attempts=2,
    )

    with api_client(data) as client:

        url = (
            f"{BASE_URL}/{job_id}/retry-uncertain"
        )

        body = build_body(
            client,
            job_id,
        )

        # Falta el reconocimiento obligatorio.

        expect_status(
            client.post(url, json=body),
            422,
        )

        body["duplicate_risk_acknowledged"] = False

        expect_error(

            client.post(url, json=body),

            400,

            "print_job_duplicate_risk_not_acknowledged",
        )

        body["duplicate_risk_acknowledged"] = True

        body["reason"] = "   "

        expect_status(
            client.post(url, json=body),
            422,
        )

        body["reason"] = "Motivo válido"

        body["restaurant_id"] = 999

        expect_status(
            client.post(url, json=body),
            422,
        )

    assert count_actions(data) == 0

    assert (
        read_job(job_id)["status"]
        == PrintJobStatus.UNCERTAIN
    )

def test_http_tenant_isolation(data):

    other = None

    try:

        with SessionLocal.begin() as db:

            configure_transaction(db)

            other = create_test_restaurant(
                db,
                "CONCURRENCY",
            )

        own_job = prepare_jobs(data)[0]

        other_job = prepare_jobs(other)[0]

        with api_client(data) as client:

            jobs = expect_status(

                client.get(f"{BASE_URL}/"),

                200,
            )

            assert [
                job["id"]
                for job in jobs
            ] == [own_job]

            for suffix in (

                "",

                "/actions",

                "/action-state",
            ):

                expect_error(

                    client.get(
                        f"{BASE_URL}/{other_job}{suffix}"
                    ),

                    404,

                    "print_job_not_found",
                )

            body = build_body(
                client,
                own_job,
            )

            expect_error(

                client.post(

                    f"{BASE_URL}/{other_job}/discard",

                    json=body,
                ),

                404,

                "print_job_not_found",
            )

        assert count_actions(data) == 0

        assert count_actions(other) == 0

        assert (
            read_job(other_job)["status"]
            == PrintJobStatus.PENDING
        )

    finally:

        if other is not None:

            cleanup_restaurant(other)

def test_real_audit_constraint_failure(data):

    job_id = prepare_job(
        data,

        PrintJobStatus.FAILED,

        attempts=6,
    )

    original_insert = (
        PrintJobAdminService._insert_action
    )

    def invalid_audit(
        service,
        *args,
        **kwargs,
    ):

        # Primero enviar a PostgreSQL
        # la modificación del trabajo.

        service.db.flush()

        # Insertar la auditoría y provocar
        # una violación real de su CHECK.

        action = original_insert(
            service,

            *args,

            **kwargs,
        )

        action.reason = ""

        service.db.flush()

        return action

    with api_client(data) as client:

        body = build_body(
            client,

            job_id,

            additional_attempts=6,
        )

        url = (
            f"{BASE_URL}/{job_id}/retry-failed"
        )

        with patch.object(

            PrintJobAdminService,

            "_insert_action",

            invalid_audit,
        ):

            response = client.post(
                url,
                json=body,
            )

            expect_error(

                response,

                500,

                "internal_error",
            )

        assert (
            read_job(job_id)["status"]
            == PrintJobStatus.FAILED
        )

        assert count_actions(data) == 0

        # La misma solicitud podrá ejecutarse
        # después de desaparecer el fallo.

        action = expect_status(
            client.post(url, json=body),
            200,
        )

        assert (
            action["resulting_max_attempts"]
            == 12
        )

    assert count_actions(data) == 1

def test_http_lock_timeout(data):

    job_id = prepare_job(
        data,

        PrintJobStatus.FAILED,

        attempts=6,
    )

    with api_client(data) as client:

        body = build_body(
            client,

            job_id,

            additional_attempts=6,
        )

        url = (
            f"{BASE_URL}/{job_id}/retry-failed"
        )

        # Sesión independiente que mantiene
        # bloqueada la impresora.

        with SessionLocal.begin() as blocking_db:

            configure_transaction(
                blocking_db
            )

            printer = blocking_db.execute(

                select(Printer)

                .where(

                    Printer.id == data.printer_1_id,

                    Printer.restaurant_id
                    == data.restaurant_id,
                )

                .with_for_update()

            ).scalar_one()

            assert printer is not None

            response = client.post(
                url,
                json=body,
            )

            expect_error(

                response,

                503,

                "print_job_action_busy",
            )

            assert count_actions(data) == 0

            assert (
                read_job(job_id)["status"]
                == PrintJobStatus.FAILED
            )

        # El bloqueo se ha liberado.
        # Repetimos la misma solicitud.

        expect_status(
            client.post(url, json=body),
            200,
        )

    assert count_actions(data) == 1

def main() -> int:

    print("=" * 65)

    print("MARCHA - PRUEBAS HTTP DE IMPRESIÓN")

    print("=" * 65)

    ensure_empty_database()

    runner = ConcurrencyTestRunner()

    tests = (

        (
            "Listado vacío",
            test_empty_list,
        ),

        (
            "Listado, filtros y paginación",
            test_list_filters,
        ),

        (
            "Detalle de trabajo",
            test_job_detail,
        ),

        (
            "Validación de parámetros HTTP",
            test_invalid_parameters,
        ),

        (
            "Trabajos inexistentes",
            test_missing_job,
        ),

        (
            "Detalle de payload incompatible",
            test_invalid_payload_detail,
        ),

        (
            "Seis operaciones administrativas HTTP",
            test_all_administrative_routes,
        ),

        (
            "Repetición idempotente mediante HTTP",
            test_idempotent_http_replay,
        ),

        (
            "Conflictos HTTP 409",
            test_http_conflicts,
        ),

        (
            "Protección HTTP de PROCESSING",
            test_processing_protection,
        ),

        (
            "Validación del cuerpo de solicitud",
            test_invalid_action_body,
        ),

        (
            "Aislamiento HTTP entre restaurantes",
            test_http_tenant_isolation,
        ),

        (
            "Fallo real de restricción de auditoría",
            test_real_audit_constraint_failure,
        ),

        (
            "Timeout real de bloqueo HTTP",
            test_http_lock_timeout,
        ),
    )

    for name, test in tests:

        runner.run(
            name,

            with_active_admin(test),
        )

    ensure_empty_database()

    print()

    print("LIMPIEZA FINAL COMPLETADA")

    runner.summary()

    return 0 if runner.failed == 0 else 1


if __name__ == "__main__":

    raise SystemExit(main())