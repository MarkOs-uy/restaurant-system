from uuid import uuid4
from datetime import timedelta

from unittest.mock import patch

from sqlalchemy import select, func

from app.db.session import SessionLocal

from app.models.user import User, UserRole
from app.models.printer import Printer
from app.models.print_job import PrintJob
from app.models.print_job_action import PrintJobAction

from app.models.enums import (
    PrintJobStatus,
    PrintJobActionType,
)

from app.domain.errors.base import DomainError
from app.domain.errors.error_codes import ErrorCode

from app.domain.printing.print_job_admin_service import (
    PrintJobAdminService,
)

from app.schemas.print_job_action import (
    PrintJobActionRequest,
    PrintJobUnblockRequest,
    PrintJobRetryRequest,
    PrintJobRetryUncertainRequest,
    PrintJobActionResponse,
)

from test_print_queue_concurrency import (
    ConcurrencyTestRunner,
    ensure_empty_database,
    configure_transaction,
    prepare_jobs,
    claim_and_commit,
    finish_claim,
    read_job,
    cleanup_restaurant,
)

from test_print_job_model_manual import (
    create_test_restaurant,
)

from test_printer_configuration import (
    force_job_status,
)

from test_print_job_resolution_foundation import (
    read_retry_metadata,
)


WORKER_ID = "ADMIN_SERVICE_TEST_WORKER"


# -------------------------------------------------------
# Configurar usuario temporal
# -------------------------------------------------------

def configure_actor(
    data,
    active=True,
    role=UserRole.ADMIN,
):

    with SessionLocal.begin() as db:

        configure_transaction(db)

        user = db.get(
            User,
            data.user_id,
        )

        assert user is not None

        assert (
            user.restaurant_id
            == data.restaurant_id
        )

        user.active = active

        user.role = role


# -------------------------------------------------------
# Preparar estado de un trabajo temporal
# -------------------------------------------------------

def prepare_job(
    data,
    status,
    attempts=0,
    max_attempts=6,
    authorized_resend=False,
):

    job_id = prepare_jobs(data)[0]

    force_job_status(
        job_id,
        status,
    )

    with SessionLocal.begin() as db:

        configure_transaction(db)

        job = db.get(
            PrintJob,
            job_id,
        )

        job.attempts = attempts

        job.max_attempts = max_attempts

        job.authorized_resend = (
            authorized_resend
        )

        if status in (
            PrintJobStatus.FAILED,
            PrintJobStatus.BLOCKED,
            PrintJobStatus.UNCERTAIN,
            PrintJobStatus.RETRY_WAIT,
        ):

            job.last_error_code = (
                "simulated_error"
            )

            job.last_error = (
                "Simulated printer failure"
            )

    return job_id


# -------------------------------------------------------
# Construir solicitud con estado observado
# -------------------------------------------------------

def build_request(
    data,
    job_id,
    schema=PrintJobActionRequest,
    **overrides,
):

    with SessionLocal() as db:

        configure_transaction(db)

        service = PrintJobAdminService(db)

        state = service.get_action_state(
            restaurant_id=data.restaurant_id,

            job_id=job_id,

            actor_id=data.user_id,
        )

    values = {

        "operation_id": uuid4(),

        "reason": "Resolución administrativa de prueba",

        **state,
    }

    values.update(overrides)

    return schema.model_validate(
        values
    )


# -------------------------------------------------------
# Ejecutar operación y confirmar
# -------------------------------------------------------

def execute_action(
    data,
    job_id,
    method,
    request,
    actor_id=None,
):

    if actor_id is None:

        actor_id = data.user_id

    with SessionLocal.begin() as db:

        configure_transaction(db)

        service = PrintJobAdminService(db)

        action = getattr(
            service,
            method,
        )(
            restaurant_id=data.restaurant_id,

            job_id=job_id,

            actor_id=actor_id,

            request=request,
        )

        return (
            PrintJobActionResponse.model_validate(
                action,
                from_attributes=True,
            )
        )


# -------------------------------------------------------
# Esperar error de dominio
# -------------------------------------------------------

def expect_error(
    action,
    expected_code,
):

    try:

        action()

    except DomainError as exc:

        assert exc.code == expected_code, (
            f"Esperado: {expected_code}; "
            f"obtenido: {exc.code}"
        )

    else:

        raise AssertionError(
            f"No se produjo {expected_code}"
        )


# -------------------------------------------------------
# Contar acciones persistidas
# -------------------------------------------------------

def count_actions(data):

    with SessionLocal() as db:

        configure_transaction(db)

        return db.execute(
            select(func.count(PrintJobAction.id))
            .where(
                PrintJobAction.restaurant_id
                == data.restaurant_id
            )
        ).scalar_one()

def test_discard_pending(data):

    job_id = prepare_job(
        data,
        PrintJobStatus.PENDING,
    )

    request = build_request(
        data,
        job_id,
    )

    action = execute_action(
        data,
        job_id,
        "discard_job",
        request,
    )

    job = read_retry_metadata(job_id)

    assert job["status"] == PrintJobStatus.DISCARDED

    assert job["finished_at"] is not None

    assert job["attempts"] == 0

    assert action.action_type == PrintJobActionType.DISCARD

    assert action.previous_status == PrintJobStatus.PENDING

    assert action.resulting_status == PrintJobStatus.DISCARDED

    assert action.actor_id == data.user_id

    assert action.reason == request.reason

    assert count_actions(data) == 1

    assert claim_and_commit(WORKER_ID) is None

def test_discard_other_statuses(data):

    statuses = (

        PrintJobStatus.RETRY_WAIT,

        PrintJobStatus.BLOCKED,

        PrintJobStatus.FAILED,

        PrintJobStatus.UNCERTAIN,
    )

    for status in statuses:

        job_id = prepare_job(
            data,
            status,
            attempts=2,
        )

        request = build_request(
            data,
            job_id,
        )

        action = execute_action(
            data,
            job_id,
            "discard_job",
            request,
        )

        assert action.previous_status == status

        assert (
            read_job(job_id)["status"]
            == PrintJobStatus.DISCARDED
        )

        assert read_job(job_id)["attempts"] == 2

        assert (
            action.details["previous"]["last_error"]
            == "Simulated printer failure"
        )

    assert count_actions(data) == 4

def test_retry_now(data):

    job_id = prepare_job(
        data,
        PrintJobStatus.RETRY_WAIT,
        attempts=2,
    )

    before = read_retry_metadata(job_id)

    request = build_request(
        data,
        job_id,
    )

    action = execute_action(
        data,
        job_id,
        "retry_now",
        request,
    )

    after = read_retry_metadata(job_id)

    assert (
        after["status"]
        == PrintJobStatus.RETRY_WAIT
    )

    assert after["attempts"] == 2

    assert (
        after["next_attempt_at"]
        < before["next_attempt_at"]
    )

    assert (
        action.previous_status
        == action.resulting_status
        == PrintJobStatus.RETRY_WAIT
    )

    claim = claim_and_commit(WORKER_ID)

    assert claim is not None

    assert claim.job_id == job_id

    assert claim.attempt == 3

def test_unblock_preserves_budget(data):

    job_id = prepare_job(
        data,
        PrintJobStatus.BLOCKED,
        attempts=2,
        max_attempts=6,
    )

    request = build_request(
        data,
        job_id,
        schema=PrintJobUnblockRequest,
    )

    action = execute_action(
        data,
        job_id,
        "unblock_job",
        request,
    )

    job = read_retry_metadata(job_id)

    assert job["status"] == PrintJobStatus.PENDING

    assert job["attempts"] == 2

    assert job["max_attempts"] == 6

    assert job["retry_cycle_start_attempt"] == 0

    assert action.details["resulting"]["last_error"] is None

def test_unblock_with_new_budget(data):

    job_id = prepare_job(
        data,
        PrintJobStatus.BLOCKED,
        attempts=6,
        max_attempts=6,
    )

    request = build_request(
        data,
        job_id,
        schema=PrintJobUnblockRequest,
        additional_attempts=4,
    )

    execute_action(
        data,
        job_id,
        "unblock_job",
        request,
    )

    job = read_retry_metadata(job_id)

    assert job["status"] == PrintJobStatus.PENDING

    assert job["attempts"] == 6

    assert job["max_attempts"] == 10

    assert job["retry_cycle_start_attempt"] == 6

def test_retry_failed(data):

    job_id = prepare_job(
        data,
        PrintJobStatus.FAILED,
        attempts=6,
        max_attempts=6,
    )

    request = build_request(
        data,
        job_id,
        schema=PrintJobRetryRequest,
        additional_attempts=6,
    )

    action = execute_action(
        data,
        job_id,
        "retry_failed_job",
        request,
    )

    job = read_retry_metadata(job_id)

    assert job["status"] == PrintJobStatus.PENDING

    assert job["attempts"] == 6

    assert job["max_attempts"] == 12

    assert job["retry_cycle_start_attempt"] == 6

    assert job["finished_at"] is None

    assert action.previous_attempts == 6

    assert action.resulting_attempts == 6

    assert action.previous_max_attempts == 6

    assert action.resulting_max_attempts == 12

    assert (
        action.details["previous"]["last_error"]
        == "Simulated printer failure"
    )

def test_confirm_delivery(data):

    job_id = prepare_job(
        data,
        PrintJobStatus.UNCERTAIN,
        attempts=2,
    )

    request = build_request(
        data,
        job_id,
    )

    action = execute_action(
        data,
        job_id,
        "confirm_delivery",
        request,
    )

    job = read_retry_metadata(job_id)

    assert job["status"] == PrintJobStatus.CONFIRMED

    assert job["finished_at"] is not None

    assert job["sent_at"] is None

    assert job["attempts"] == 2

    assert action.previous_status == PrintJobStatus.UNCERTAIN

    assert action.resulting_status == PrintJobStatus.CONFIRMED

    assert claim_and_commit(WORKER_ID) is None

def test_retry_uncertain(data):

    job_id = prepare_job(
        data,
        PrintJobStatus.UNCERTAIN,
        attempts=2,
    )

    request = build_request(
        data,
        job_id,
        schema=PrintJobRetryUncertainRequest,

        additional_attempts=6,

        duplicate_risk_acknowledged=True,
    )

    action = execute_action(
        data,
        job_id,
        "retry_uncertain_job",
        request,
    )

    job = read_retry_metadata(job_id)

    assert job["status"] == PrintJobStatus.PENDING

    assert job["attempts"] == 2

    assert job["max_attempts"] == 8

    assert job["retry_cycle_start_attempt"] == 2

    assert job["authorized_resend"] is True

    assert (
        action.details["request"][
            "duplicate_risk_acknowledged"
        ]
        is True
    )

    claim = claim_and_commit(WORKER_ID)

    assert claim is not None

    assert claim.job_id == job_id

    assert claim.authorized_resend is True

    assert claim.attempt == 3

def test_duplicate_risk_required(data):

    job_id = prepare_job(
        data,
        PrintJobStatus.UNCERTAIN,
        attempts=2,
    )

    request = build_request(
        data,
        job_id,
        schema=PrintJobRetryUncertainRequest,
        duplicate_risk_acknowledged=False,
    )

    expect_error(
        lambda: execute_action(
            data,
            job_id,
            "retry_uncertain_job",
            request,
        ),
        ErrorCode.PRINT_JOB_DUPLICATE_RISK_NOT_ACKNOWLEDGED,
    )

    job = read_retry_metadata(job_id)

    assert job["status"] == PrintJobStatus.UNCERTAIN

    assert job["authorized_resend"] is False

    assert count_actions(data) == 0

def test_processing_is_protected(data):

    job_id = prepare_jobs(data)[0]

    claim = claim_and_commit(WORKER_ID)

    assert claim is not None

    operations = (

        (
            "discard_job",
            PrintJobActionRequest,
            {},
        ),

        (
            "retry_now",
            PrintJobActionRequest,
            {},
        ),

        (
            "unblock_job",
            PrintJobUnblockRequest,
            {},
        ),

        (
            "retry_failed_job",
            PrintJobRetryRequest,
            {},
        ),

        (
            "confirm_delivery",
            PrintJobActionRequest,
            {},
        ),

        (
            "retry_uncertain_job",
            PrintJobRetryUncertainRequest,
            {
                "duplicate_risk_acknowledged": True,
            },
        ),
    )

    for method, schema, extra in operations:

        request = build_request(
            data,
            job_id,
            schema=schema,
            **extra,
        )

        expect_error(
            lambda: execute_action(
                data,
                job_id,
                method,
                request,
            ),
            ErrorCode.PRINT_JOB_INVALID_STATUS,
        )

    job = read_job(job_id)

    assert job["status"] == PrintJobStatus.PROCESSING

    assert job["claim_token"] == claim.claim_token

    assert job["attempts"] == 1

    assert count_actions(data) == 0

    finish_claim(claim)

def test_resolved_jobs_are_protected(data):

    statuses = (

        PrintJobStatus.SENT,

        PrintJobStatus.DISCARDED,

        PrintJobStatus.CONFIRMED,
    )

    for status in statuses:

        job_id = prepare_jobs(data)[0]

        if status == PrintJobStatus.CONFIRMED:

            with SessionLocal.begin() as db:

                configure_transaction(db)

                job = db.get(PrintJob, job_id)

                job.status = PrintJobStatus.CONFIRMED

                job.finished_at = db.execute(
                    select(func.clock_timestamp())
                ).scalar_one()

        else:

            force_job_status(
                job_id,
                status,
            )

        request = build_request(
            data,
            job_id,
        )

        expect_error(
            lambda: execute_action(
                data,
                job_id,
                "discard_job",
                request,
            ),
            ErrorCode.PRINT_JOB_INVALID_STATUS,
        )

        assert (
            read_job(job_id)["status"]
            == status
        )

    assert count_actions(data) == 0

def test_unblock_without_remaining_attempts(data):

    job_id = prepare_job(
        data,
        PrintJobStatus.BLOCKED,
        attempts=6,
        max_attempts=6,
    )

    request = build_request(
        data,
        job_id,
        schema=PrintJobUnblockRequest,
    )

    expect_error(
        lambda: execute_action(
            data,
            job_id,
            "unblock_job",
            request,
        ),
        ErrorCode.PRINT_JOB_ATTEMPTS_EXHAUSTED,
    )

    assert (
        read_job(job_id)["status"]
        == PrintJobStatus.BLOCKED
    )

    assert count_actions(data) == 0

def test_inactive_printer(data):

    job_id = prepare_job(
        data,
        PrintJobStatus.FAILED,
        attempts=6,
    )

    with SessionLocal.begin() as db:

        configure_transaction(db)

        printer = db.get(
            Printer,
            data.printer_1_id,
        )

        printer.active = False

    request = build_request(
        data,
        job_id,
        schema=PrintJobRetryRequest,
    )

    expect_error(
        lambda: execute_action(
            data,
            job_id,
            "retry_failed_job",
            request,
        ),
        ErrorCode.PRINTER_INACTIVE,
    )

    assert (
        read_job(job_id)["status"]
        == PrintJobStatus.FAILED
    )

    assert count_actions(data) == 0

def test_total_attempts_limit(data):

    job_id = prepare_job(
        data,
        PrintJobStatus.FAILED,
        attempts=995,
        max_attempts=995,
    )

    request = build_request(
        data,
        job_id,
        schema=PrintJobRetryRequest,
        additional_attempts=6,
    )

    expect_error(
        lambda: execute_action(
            data,
            job_id,
            "retry_failed_job",
            request,
        ),
        ErrorCode.PRINT_JOB_ATTEMPTS_LIMIT_EXCEEDED,
    )

    job = read_retry_metadata(job_id)

    assert job["attempts"] == 995

    assert job["max_attempts"] == 995

    assert job["status"] == PrintJobStatus.FAILED

    assert count_actions(data) == 0

def test_invalid_payload(data):

    job_id = prepare_job(
        data,
        PrintJobStatus.FAILED,
        attempts=1,
    )

    with SessionLocal.begin() as db:

        configure_transaction(db)

        job = db.get(
            PrintJob,
            job_id,
        )

        job.payload = {
            "invalid": True,
        }

    request = build_request(
        data,
        job_id,
        schema=PrintJobRetryRequest,
    )

    expect_error(
        lambda: execute_action(
            data,
            job_id,
            "retry_failed_job",
            request,
        ),
        ErrorCode.PRINT_JOB_INVALID_PAYLOAD,
    )

    assert (
        read_job(job_id)["status"]
        == PrintJobStatus.FAILED
    )

    assert count_actions(data) == 0

def test_actor_authorization(data):

    job_id = prepare_jobs(data)[0]

    request = build_request(
        data,
        job_id,
    )

    configurations = (

        (False, UserRole.ADMIN),

        (True, UserRole.WAITER),

        (True, UserRole.KITCHEN),

        (True, UserRole.CASHIER),
    )

    for active, role in configurations:

        configure_actor(
            data,
            active=active,
            role=role,
        )

        expect_error(
            lambda: execute_action(
                data,
                job_id,
                "discard_job",
                request,
            ),
            ErrorCode.PERMISSION_DENIED,
        )

    assert (
        read_job(job_id)["status"]
        == PrintJobStatus.PENDING
    )

    assert count_actions(data) == 0

def test_tenant_isolation(data):

    other = None

    try:

        with SessionLocal.begin() as db:

            configure_transaction(db)

            other = create_test_restaurant(
                db,
                "CONCURRENCY",
            )

        configure_actor(other)

        first_job_id = prepare_jobs(data)[0]

        other_job_id = prepare_jobs(other)[0]

        request = build_request(
            data,
            first_job_id,
        )

        # Administrador válido intentando modificar
        # un trabajo de otro restaurante.

        expect_error(
            lambda: execute_action(
                data,
                other_job_id,
                "discard_job",
                request,
            ),
            ErrorCode.PRINT_JOB_NOT_FOUND,
        )

        # Administrador perteneciente a otro restaurante.

        expect_error(
            lambda: execute_action(
                data,
                first_job_id,
                "discard_job",
                request,
                actor_id=other.user_id,
            ),
            ErrorCode.PERMISSION_DENIED,
        )

        assert (
            read_job(first_job_id)["status"]
            == PrintJobStatus.PENDING
        )

        assert (
            read_job(other_job_id)["status"]
            == PrintJobStatus.PENDING
        )

        assert count_actions(data) == 0

        assert count_actions(other) == 0

    finally:

        if other is not None:

            cleanup_restaurant(other)

def test_idempotent_replay(data):

    job_id = prepare_job(
        data,
        PrintJobStatus.FAILED,
        attempts=6,
        max_attempts=6,
    )

    request = build_request(
        data,
        job_id,
        schema=PrintJobRetryRequest,
        additional_attempts=6,
    )

    first = execute_action(
        data,
        job_id,
        "retry_failed_job",
        request,
    )

    # El trabajador procesa la comanda antes
    # de recibir nuevamente la solicitud.

    claim = claim_and_commit(WORKER_ID)

    assert claim is not None

    finish_claim(claim)

    assert (
        read_job(job_id)["status"]
        == PrintJobStatus.SENT
    )

    second = execute_action(
        data,
        job_id,
        "retry_failed_job",
        request,
    )

    assert first.id == second.id

    assert first == second

    job = read_retry_metadata(job_id)

    assert job["status"] == PrintJobStatus.SENT

    assert job["attempts"] == 7

    assert job["max_attempts"] == 12

    assert count_actions(data) == 1

def test_idempotency_conflict(data):

    job_id = prepare_job(
        data,
        PrintJobStatus.FAILED,
        attempts=6,
    )

    request = build_request(
        data,
        job_id,
        schema=PrintJobRetryRequest,
        additional_attempts=6,
    )

    execute_action(
        data,
        job_id,
        "retry_failed_job",
        request,
    )

    different_request = request.model_copy(
        update={
            "additional_attempts": 10,
        }
    )

    expect_error(
        lambda: execute_action(
            data,
            job_id,
            "retry_failed_job",
            different_request,
        ),
        ErrorCode.PRINT_JOB_ACTION_IDEMPOTENCY_CONFLICT,
    )

    assert (
        read_retry_metadata(job_id)["max_attempts"]
        == 12
    )

    assert count_actions(data) == 1

def test_stale_observed_state(data):

    job_id = prepare_job(
        data,
        PrintJobStatus.RETRY_WAIT,
        attempts=2,
    )

    first_request = build_request(
        data,
        job_id,
    )

    second_request = build_request(
        data,
        job_id,
    )

    execute_action(
        data,
        job_id,
        "retry_now",
        first_request,
    )

    # El estado sigue siendo RETRY_WAIT y los
    # intentos no cambiaron.
    #
    # Pero ya existe una nueva acción administrativa.

    expect_error(
        lambda: execute_action(
            data,
            job_id,
            "retry_now",
            second_request,
        ),
        ErrorCode.PRINT_JOB_ACTION_STATE_CONFLICT,
    )

    assert (
        read_job(job_id)["status"]
        == PrintJobStatus.RETRY_WAIT
    )

    assert read_job(job_id)["attempts"] == 2

    assert count_actions(data) == 1

def test_transaction_rollback(data):

    job_id = prepare_job(
        data,
        PrintJobStatus.FAILED,
        attempts=6,
    )

    request = build_request(
        data,
        job_id,
        schema=PrintJobRetryRequest,
    )

    with SessionLocal() as db:

        configure_transaction(db)

        service = PrintJobAdminService(db)

        try:

            action = service.retry_failed_job(
                restaurant_id=data.restaurant_id,

                job_id=job_id,

                actor_id=data.user_id,

                request=request,
            )

            assert action.id > 0

            job = db.get(
                PrintJob,
                job_id,
            )

            assert job.status == PrintJobStatus.PENDING

            assert job.max_attempts == 12

            # Otra sesión todavía observa
            # los últimos datos confirmados.

            assert (
                read_job(job_id)["status"]
                == PrintJobStatus.FAILED
            )

            assert count_actions(data) == 0

        finally:

            db.rollback()

    job = read_retry_metadata(job_id)

    assert job["status"] == PrintJobStatus.FAILED

    assert job["attempts"] == 6

    assert job["max_attempts"] == 6

    assert count_actions(data) == 0

def test_audit_failure_rolls_back(data):

    job_id = prepare_job(
        data,
        PrintJobStatus.FAILED,
        attempts=6,
    )

    request = build_request(
        data,
        job_id,
        schema=PrintJobRetryRequest,
    )

    class SimulatedAuditFailure(RuntimeError):

        pass

    try:

        with SessionLocal.begin() as db:

            configure_transaction(db)

            service = PrintJobAdminService(db)

            def fail_audit(*args, **kwargs):

                # Forzar que la modificación del
                # trabajo llegue a PostgreSQL antes
                # de provocar el fallo de auditoría.

                db.flush()

                job = db.get(
                    PrintJob,
                    job_id,
                )

                assert (
                    job.status
                    == PrintJobStatus.PENDING
                )

                assert job.max_attempts == 12

                raise SimulatedAuditFailure(
                    "Could not persist audit action"
                )

            with patch.object(
                service,
                "_insert_action",
                side_effect=fail_audit,
            ):

                service.retry_failed_job(
                    restaurant_id=data.restaurant_id,

                    job_id=job_id,

                    actor_id=data.user_id,

                    request=request,
                )

    except SimulatedAuditFailure:

        pass

    else:

        raise AssertionError(
            "No se produjo el fallo de auditoría"
        )

    job = read_retry_metadata(job_id)

    assert job["status"] == PrintJobStatus.FAILED

    assert job["attempts"] == 6

    assert job["max_attempts"] == 6

    assert job["retry_cycle_start_attempt"] == 0

    assert count_actions(data) == 0

def test_authorized_resend_preserves_fifo(data):

    job_ids = prepare_jobs(
        data,
        quantity=3,
    )

    first_job_id = job_ids[0]

    claim = claim_and_commit(WORKER_ID)

    assert claim is not None

    assert claim.job_id == first_job_id

    # Simular un fallo incierto mediante
    # el servicio real de la cola.

    from app.domain.printing.print_queue_service import (
        PrintQueueService,
    )

    with SessionLocal.begin() as db:

        configure_transaction(db)

        queue = PrintQueueService(db)

        queue.mark_uncertain(
            claim,

            ErrorCode.PRINT_JOB_DELIVERY_UNCERTAIN.value,

            "Simulated uncertain delivery",
        )

    # UNCERTAIN bloquea los trabajos siguientes.

    assert claim_and_commit(WORKER_ID) is None

    request = build_request(
        data,
        first_job_id,
        schema=PrintJobRetryUncertainRequest,

        duplicate_risk_acknowledged=True,

        additional_attempts=6,
    )

    execute_action(
        data,
        first_job_id,
        "retry_uncertain_job",
        request,
    )

    # El trabajo original conserva su posición.

    for expected_job_id in job_ids:

        claim = claim_and_commit(WORKER_ID)

        assert claim is not None

        assert claim.job_id == expected_job_id

        if expected_job_id == first_job_id:

            assert claim.authorized_resend is True

        else:

            assert claim.authorized_resend is False

        finish_claim(claim)

    assert claim_and_commit(WORKER_ID) is None

    assert count_actions(data) == 1

def test_action_history(data):

    job_id = prepare_job(
        data,
        PrintJobStatus.RETRY_WAIT,
        attempts=2,
    )

    actions = []

    for _ in range(3):

        request = build_request(
            data,
            job_id,
        )

        action = execute_action(
            data,
            job_id,
            "retry_now",
            request,
        )

        actions.append(action)

    with SessionLocal() as db:

        configure_transaction(db)

        service = PrintJobAdminService(db)

        history = service.list_actions(
            restaurant_id=data.restaurant_id,

            job_id=job_id,

            actor_id=data.user_id,
        )

        assert len(history) == 3

        assert [
            action.id
            for action in history
        ] == [
            action.id
            for action in reversed(actions)
        ]

        page = service.list_actions(
            restaurant_id=data.restaurant_id,

            job_id=job_id,

            actor_id=data.user_id,

            limit=1,

            offset=1,
        )

        assert len(page) == 1

        assert page[0].id == actions[1].id

        state = service.get_action_state(
            restaurant_id=data.restaurant_id,

            job_id=job_id,

            actor_id=data.user_id,
        )

        assert (
            state["expected_last_action_id"]
            == actions[-1].id
        )

    assert count_actions(data) == 3

def test_failed_state_repeated(data):

    job_id = prepare_job(
        data,
        PrintJobStatus.FAILED,
        attempts=6,
    )

    old_request = build_request(
        data,
        job_id,
        schema=PrintJobRetryRequest,
    )

    new_request = build_request(
        data,
        job_id,
        schema=PrintJobRetryRequest,
        additional_attempts=1,
    )

    execute_action(
        data,
        job_id,
        "retry_failed_job",
        new_request,
    )

    claim = claim_and_commit(WORKER_ID)

    assert claim is not None

    from app.domain.printing.print_queue_service import (
        PrintQueueService,
    )

    with SessionLocal.begin() as db:

        configure_transaction(db)

        queue = PrintQueueService(db)

        status = queue.schedule_retry(
            claim,

            ErrorCode.PRINTER_CONNECTION_FAILED.value,

            "Simulated connection failure",
        )

        assert status == PrintJobStatus.FAILED

    # Volvimos a FAILED, pero es otro incidente.

    expect_error(
        lambda: execute_action(
            data,
            job_id,
            "retry_failed_job",
            old_request,
        ),
        ErrorCode.PRINT_JOB_ACTION_STATE_CONFLICT,
    )

    job = read_retry_metadata(job_id)

    assert job["status"] == PrintJobStatus.FAILED

    assert job["attempts"] == 7

    assert job["max_attempts"] == 7

    assert count_actions(data) == 1

# -------------------------------------------------------
# Preparar administrador antes de ejecutar cada prueba
# -------------------------------------------------------

def with_active_admin(test):

    def wrapped(data):

        configure_actor(
            data,
            active=True,
            role=UserRole.ADMIN,
        )

        test(data)

    return wrapped


# -------------------------------------------------------
# Programa principal
# -------------------------------------------------------

def main() -> int:

    print("=" * 65)

    print(
        "MARCHA - PRUEBAS DE RESOLUCIÓN ADMINISTRATIVA"
    )

    print("=" * 65)

    ensure_empty_database()

    runner = ConcurrencyTestRunner()

    tests = (

        (
            "Descartar trabajo pendiente",
            test_discard_pending,
        ),

        (
            "Descartar otros estados no resueltos",
            test_discard_other_statuses,
        ),

        (
            "Adelantar reintento",
            test_retry_now,
        ),

        (
            "Desbloquear conservando presupuesto",
            test_unblock_preserves_budget,
        ),

        (
            "Desbloquear con nuevo presupuesto",
            test_unblock_with_new_budget,
        ),

        (
            "Autorizar nuevo ciclo para FAILED",
            test_retry_failed,
        ),

        (
            "Confirmar entrega incierta",
            test_confirm_delivery,
        ),

        (
            "Autorizar reenvío incierto",
            test_retry_uncertain,
        ),

        (
            "Exigir aceptación de riesgo de duplicación",
            test_duplicate_risk_required,
        ),

        (
            "Proteger reservas PROCESSING",
            test_processing_is_protected,
        ),

        (
            "Proteger trabajos resueltos",
            test_resolved_jobs_are_protected,
        ),

        (
            "Rechazar desbloqueo sin presupuesto",
            test_unblock_without_remaining_attempts,
        ),

        (
            "Rechazar reintento con impresora inactiva",
            test_inactive_printer,
        ),

        (
            "Respetar límite acumulado de intentos",
            test_total_attempts_limit,
        ),

        (
            "Rechazar recuperación de payload inválido",
            test_invalid_payload,
        ),

        (
            "Validar autorización del administrador",
            test_actor_authorization,
        ),

        (
            "Aislamiento entre restaurantes",
            test_tenant_isolation,
        ),

        (
            "Idempotencia después de finalizar impresión",
            test_idempotent_replay,
        ),

        (
            "Rechazar conflicto de idempotencia",
            test_idempotency_conflict,
        ),

        (
            "Rechazar estado administrativo obsoleto",
            test_stale_observed_state,
        ),

        (
            "Rollback de modificación y auditoría",
            test_transaction_rollback,
        ),

        (
            "Fallo de auditoría revierte modificación",
            test_audit_failure_rolls_back,
        ),

        (
            "Reenvío conserva posición FIFO",
            test_authorized_resend_preserves_fifo,
        ),

        (
            "Historial administrativo y paginación",
            test_action_history,
        ),

        (
            "Rechazar autorización de incidente anterior",
            test_failed_state_repeated,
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