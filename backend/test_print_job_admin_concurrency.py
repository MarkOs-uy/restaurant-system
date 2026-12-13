"""Marcha C2: concurrencia administrativa con PostgreSQL real.
Ejecutar exclusivamente contra restaurant_test, sin backend/worker autónomo.
No realiza impresiones físicas. No ejecutar con python -O.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from queue import Queue
from time import monotonic, sleep
from uuid import uuid4

from sqlalchemy import select, text
from app.db.session import SessionLocal
from app.models.user import User, UserRole
from app.models.enums import PrintJobStatus as S
from app.domain.errors.base import DomainError
from app.domain.errors.error_codes import ErrorCode as E
from app.domain.printing.print_job_admin_service import PrintJobAdminService
from app.domain.printing.print_queue_service import PrintQueueService
from app.schemas.print_job_action import (
    PrintJobRetryRequest, PrintJobRetryUncertainRequest, PrintJobActionResponse,
)
from test_print_queue_concurrency import (
    ConcurrencyTestRunner, configure_transaction, ensure_empty_database,
    prepare_jobs, claim_and_commit, finish_claim, read_job, cleanup_restaurant,
)
from test_print_job_admin_service import (
    prepare_job, build_request, execute_action, configure_actor,
    count_actions, with_active_admin, read_retry_metadata,
)
from test_print_job_model_manual import create_test_restaurant

TIMEOUT = 15
WORKER = 'C2_TEST_WORKER'
STATE = E.PRINT_JOB_ACTION_STATE_CONFLICT
IDEMPOTENCY = E.PRINT_JOB_ACTION_IDEMPOTENCY_CONFLICT


def invoke(db, data, job_id, method, request, actor_id=None):
    action = getattr(PrintJobAdminService(db), method)(
        restaurant_id=data.restaurant_id, job_id=job_id,
        actor_id=data.user_id if actor_id is None else actor_id,
        request=request,
    )
    return PrintJobActionResponse.model_validate(action, from_attributes=True)


def outcome(operation):
    # Capturar errores solamente DESPUÉS de salir de la transacción.
    try:
        return ('ok', operation())
    except DomainError as exc:
        return ('error', exc.code)


def compete(*operations):
    barrier = Barrier(len(operations))

    def run(operation):
        def transaction():
            with SessionLocal.begin() as db:
                configure_transaction(db)
                barrier.wait(timeout=TIMEOUT)
                return operation(db)
        return outcome(transaction)

    with ThreadPoolExecutor(max_workers=len(operations)) as executor:
        futures = [executor.submit(run, op) for op in operations]
        return [f.result(timeout=TIMEOUT) for f in futures]


def winner(results, expected_error):
    successes = [value for kind, value in results if kind == 'ok']
    errors = [value for kind, value in results if kind == 'error']
    assert len(successes) == 1, results
    assert errors == [expected_error], results
    return successes[0]


def pid(db):
    return db.execute(text('SELECT pg_backend_pid()')).scalar_one()


def wait_blocked(waiter_pid, holder_pid):
    # El sondeo observa el bloqueo real; sleep solo limita la frecuencia.
    deadline = monotonic() + 3
    with SessionLocal() as observer:
        configure_transaction(observer)
        while monotonic() < deadline:
            blockers = observer.execute(
                text('SELECT pg_blocking_pids(:pid)'), {'pid': waiter_pid}
            ).scalar_one()
            if holder_pid in blockers:
                return
            sleep(0.02)
    raise AssertionError(f'No se observó bloqueo {waiter_pid} -> {holder_pid}')


def controlled(first, second, *, rollback=False):
    """first(db) conserva bloqueos; second(db) debe esperar efectivamente."""
    ready = Queue()

    def contender():
        def transaction():
            with SessionLocal.begin() as db:
                configure_transaction(db)
                ready.put(pid(db))
                return second(db)
        return outcome(transaction)

    # Cerrar la sesión titular ANTES de esperar al executor, incluso si falla
    # una aserción. Evita esperar un hilo bloqueado por nuestra propia sesión.
    with ThreadPoolExecutor(max_workers=1) as executor:
        with SessionLocal() as db:
            configure_transaction(db)
            holder_pid = pid(db)
            first_result = first(db)
            db.flush()
            future = executor.submit(contender)
            try:
                wait_blocked(ready.get(timeout=TIMEOUT), holder_pid)
                if rollback:
                    db.rollback()
                else:
                    db.commit()
            finally:
                db.rollback()
        result = future.result(timeout=TIMEOUT)
    return first_result, result


def new_admin(data):
    with SessionLocal.begin() as db:
        configure_transaction(db)
        user = User(restaurant_id=data.restaurant_id,
                    username=f'C2_ADMIN_{uuid4().hex}',
                    password_hash='test-only-not-a-real-hash',
                    active=True, role=UserRole.ADMIN)
        db.add(user)
        db.flush()
        return user.id


def retry_fixture(data):
    job = prepare_job(data, S.FAILED, attempts=6)
    req = build_request(data, job, schema=PrintJobRetryRequest,
                        additional_attempts=6)
    return job, req


def test_identical(data):
    job, req = retry_fixture(data)
    # Forzar espera sobre el advisory lock de una operación no confirmada.
    first, second = controlled(
        lambda db: invoke(db, data, job, 'retry_failed_job', req),
        lambda db: invoke(db, data, job, 'retry_failed_job', req),
    )
    assert second == ('ok', first), second
    assert count_actions(data) == 1
    meta = read_retry_metadata(job)
    assert (meta['status'], meta['attempts'], meta['max_attempts']) == (S.PENDING, 6, 12)


def test_different_parameters(data):
    job, req = retry_fixture(data)
    other = req.model_copy(update={'additional_attempts': 10})
    action = winner(compete(
        lambda db: invoke(db, data, job, 'retry_failed_job', req),
        lambda db: invoke(db, data, job, 'retry_failed_job', other),
    ), IDEMPOTENCY)
    assert action.resulting_max_attempts in (12, 16)
    assert read_retry_metadata(job)['max_attempts'] == action.resulting_max_attempts
    assert count_actions(data) == 1


def test_same_uuid_different_printers(data):
    a = prepare_jobs(data, printer_number=1)[0]
    b = prepare_jobs(data, printer_number=2)[0]
    assert read_job(a)['printer_id'] != read_job(b)['printer_id']
    ra = build_request(data, a)
    rb = build_request(data, b, operation_id=ra.operation_id)
    first, result = controlled(
        lambda db: invoke(db, data, a, 'discard_job', ra),
        lambda db: invoke(db, data, b, 'discard_job', rb),
    )
    assert result == ('error', IDEMPOTENCY), result
    assert first.print_job_id == a
    assert read_job(a)['status'] == S.DISCARDED
    assert read_job(b)['status'] == S.PENDING
    assert count_actions(data) == 1


def test_confirm_vs_resend(data):
    job = prepare_job(data, S.UNCERTAIN, attempts=2)
    admin_b = new_admin(data)
    a = build_request(data, job)
    b = build_request(data, job, schema=PrintJobRetryUncertainRequest,
                      duplicate_risk_acknowledged=True, additional_attempts=6)
    action = winner(compete(
        lambda db: invoke(db, data, job, 'confirm_delivery', a),
        lambda db: invoke(db, data, job, 'retry_uncertain_job', b, admin_b),
    ), STATE)
    meta = read_retry_metadata(job)
    assert meta['status'] == action.resulting_status
    assert meta['attempts'] == 2
    assert meta['sent_at'] is None
    if meta['status'] == S.CONFIRMED:
        assert action.actor_id == data.user_id
        assert meta['max_attempts'] == 6
        assert meta['authorized_resend'] is False
        assert meta['finished_at'] is not None
    else:
        assert meta['status'] == S.PENDING
        assert action.actor_id == admin_b
        assert meta['max_attempts'] == 8
        assert meta['authorized_resend'] is True
        assert meta['retry_cycle_start_attempt'] == 2
    assert count_actions(data) == 1
    print(f'        Ganó {action.action_type.value}')


def test_two_admins_discard(data):
    job = prepare_jobs(data)[0]
    admin_b = new_admin(data)
    a, b = build_request(data, job), build_request(data, job)
    action = winner(compete(
        lambda db: invoke(db, data, job, 'discard_job', a),
        lambda db: invoke(db, data, job, 'discard_job', b, admin_b),
    ), STATE)
    assert action.actor_id in (data.user_id, admin_b)
    assert read_job(job)['status'] == S.DISCARDED
    assert count_actions(data) == 1


def test_discard_before_claim(data):
    job = prepare_jobs(data)[0]
    req = build_request(data, job)
    with SessionLocal.begin() as db:
        configure_transaction(db)
        invoke(db, data, job, 'discard_job', req)
        # SKIP LOCKED debe devolver None incluso antes del commit.
        with ThreadPoolExecutor(max_workers=1) as executor:
            assert executor.submit(claim_and_commit, WORKER).result(timeout=TIMEOUT) is None
        assert read_job(job)['status'] == S.PENDING
    assert claim_and_commit(WORKER) is None
    assert read_job(job)['status'] == S.DISCARDED
    assert count_actions(data) == 1


def test_claim_before_discard(data):
    job = prepare_jobs(data)[0]
    req = build_request(data, job)
    claim, result = controlled(
        lambda db: PrintQueueService(db).claim_next(WORKER),
        lambda db: invoke(db, data, job, 'discard_job', req),
    )
    assert claim is not None and claim.job_id == job
    assert result == ('error', STATE), result
    persisted = read_job(job)
    assert persisted['status'] == S.PROCESSING
    assert persisted['claim_token'] == claim.claim_token
    assert persisted['attempts'] == 1
    assert count_actions(data) == 0
    finish_claim(claim)


def test_finish_vs_admin(data):
    job = prepare_jobs(data)[0]
    claim = claim_and_commit(WORKER)
    assert claim is not None and claim.job_id == job
    req = build_request(data, job)
    _, result = controlled(
        lambda db: PrintQueueService(db).mark_sent(claim),
        lambda db: invoke(db, data, job, 'discard_job', req),
    )
    assert result == ('error', STATE), result
    persisted = read_job(job)
    assert persisted['status'] == S.SENT
    assert persisted['sent_at'] is not None
    assert persisted['claim_token'] is None
    assert count_actions(data) == 0


def authorization_race(data, field, invalid_value):
    # Probar los dos órdenes: revocación primero y acción primero.
    job = prepare_jobs(data)[0]
    req = build_request(data, job)

    def revoke(db):
        user = db.get(User, data.user_id)
        assert user.restaurant_id == data.restaurant_id
        setattr(user, field, invalid_value)
        db.flush()

    _, denied = controlled(revoke,
        lambda db: invoke(db, data, job, 'discard_job', req))
    assert denied == ('error', E.PERMISSION_DENIED), denied
    assert read_job(job)['status'] == S.PENDING
    assert count_actions(data) == 0
    configure_actor(data)
    action, revoked = controlled(
        lambda db: invoke(db, data, job, 'discard_job', req), revoke)
    assert revoked == ('ok', None), revoked
    assert action.resulting_status == S.DISCARDED
    assert read_job(job)['status'] == S.DISCARDED
    assert count_actions(data) == 1
    with SessionLocal() as db:
        configure_transaction(db)
        assert getattr(db.get(User, data.user_id), field) == invalid_value
    # Incluso el replay exige autorización vigente.
    result = outcome(lambda: execute_action(data, job, 'discard_job', req))
    assert result == ('error', E.PERMISSION_DENIED), result
    assert count_actions(data) == 1


def test_deactivation(data):
    authorization_race(data, 'active', False)


def test_role_change(data):
    authorization_race(data, 'role', UserRole.WAITER)


def test_concurrent_rollback(data):
    job, req = retry_fixture(data)
    first, second = controlled(
        lambda db: invoke(db, data, job, 'retry_failed_job', req),
        lambda db: invoke(db, data, job, 'retry_failed_job', req),
        rollback=True,
    )
    assert second[0] == 'ok', second
    assert second[1].id != first.id
    assert second[1].operation_id == first.operation_id
    assert count_actions(data) == 1
    meta = read_retry_metadata(job)
    assert (meta['status'], meta['attempts'], meta['max_attempts']) == (S.PENDING, 6, 12)
    assert execute_action(data, job, 'retry_failed_job', req).id == second[1].id


def test_independent_printers(data):
    a = prepare_jobs(data, printer_number=1)[0]
    b = prepare_jobs(data, printer_number=2)[0]
    assert read_job(a)['printer_id'] != read_job(b)['printer_id']
    ra, rb = build_request(data, a), build_request(data, b)
    with SessionLocal.begin() as db:
        configure_transaction(db)
        invoke(db, data, a, 'discard_job', ra)
        with ThreadPoolExecutor(max_workers=1) as executor:
            result = executor.submit(execute_action, data, b, 'discard_job', rb).result(timeout=TIMEOUT)
        assert result.print_job_id == b
        assert read_job(a)['status'] == S.PENDING
        assert read_job(b)['status'] == S.DISCARDED
        assert count_actions(data) == 1
    assert read_job(a)['status'] == S.DISCARDED
    assert count_actions(data) == 2


def test_independent_tenants(data):
    other = None
    try:
        with SessionLocal.begin() as db:
            configure_transaction(db)
            other = create_test_restaurant(db, 'CONCURRENCY')
        configure_actor(other)
        a, b = prepare_jobs(data)[0], prepare_jobs(other)[0]
        ra = build_request(data, a)
        rb = build_request(other, b, operation_id=ra.operation_id)
        with SessionLocal.begin() as db:
            configure_transaction(db)
            invoke(db, data, a, 'discard_job', ra)
            with ThreadPoolExecutor(max_workers=1) as executor:
                result = executor.submit(execute_action, other, b, 'discard_job', rb).result(timeout=TIMEOUT)
            assert result.restaurant_id == other.restaurant_id
            assert read_job(a)['status'] == S.PENDING
            assert read_job(b)['status'] == S.DISCARDED
            assert count_actions(other) == 1
        assert count_actions(data) == 1
        assert read_job(a)['status'] == S.DISCARDED
    finally:
        if other is not None:
            cleanup_restaurant(other)


def test_http_advisory_timeout(data):
    # Importar FastAPI solo para esta prueba; ejecutar dentro de Docker.
    from test_print_jobs_api import api_client, build_body, expect_error, expect_status, BASE_URL
    job, _ = retry_fixture(data)
    with api_client(data) as client:
        body = build_body(client, job, additional_attempts=6)
        from uuid import UUID
        url = f'{BASE_URL}/{job}/retry-failed'
        with SessionLocal.begin() as db:
            configure_transaction(db)
            PrintJobAdminService(db)._lock_operation(data.restaurant_id, UUID(body['operation_id']))
            # Solo advisory lock: no se bloquea Printer ni PrintJob.
            expect_error(client.post(url, json=body), 503, 'print_job_action_busy')
            assert read_job(job)['status'] == S.FAILED
            assert count_actions(data) == 0
        result = expect_status(client.post(url, json=body), 200)
        assert result['resulting_max_attempts'] == 12
        assert expect_status(client.post(url, json=body), 200) == result
    assert count_actions(data) == 1


TESTS = (
    ('Solicitudes idénticas simultáneas', test_identical),
    ('Mismo UUID, diferentes parámetros', test_different_parameters),
    ('Mismo UUID, diferentes impresoras', test_same_uuid_different_printers),
    ('Confirmar contra reenviar', test_confirm_vs_resend),
    ('Dos administradores descartan', test_two_admins_discard),
    ('Descarte antes de reserva', test_discard_before_claim),
    ('Reserva antes de descarte', test_claim_before_discard),
    ('Finalización contra administrador', test_finish_vs_admin),
    ('Desactivación concurrente', test_deactivation),
    ('Cambio de rol concurrente', test_role_change),
    ('Rollback concurrente', test_concurrent_rollback),
    ('Impresoras independientes', test_independent_printers),
    ('UUID independiente por restaurante', test_independent_tenants),
    ('Timeout HTTP del advisory lock', test_http_advisory_timeout),
)


def main():
    if not __debug__:
        raise RuntimeError('No ejecutar con python -O')
    parser = argparse.ArgumentParser()
    parser.add_argument('--repeat', type=int, default=1)
    args = parser.parse_args()
    if not 1 <= args.repeat <= 20:
        parser.error('--repeat debe estar entre 1 y 20')
    ensure_empty_database()
    runner = ConcurrencyTestRunner()
    for iteration in range(1, args.repeat + 1):
        print(f'\nMARCHA C2 — ejecución {iteration}/{args.repeat}')
        for name, test in TESTS:
            runner.run(name, with_active_admin(test))
        ensure_empty_database()
        if runner.failed:
            break
    print('\nLIMPIEZA FINAL COMPLETADA')
    runner.summary()
    return 0 if runner.failed == 0 else 1


if __name__ == '__main__':
    raise SystemExit(main())
