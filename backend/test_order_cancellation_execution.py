"""D1.2-E1-C — real cancellation service and HTTP integration.
Only on EMPTY restaurant_test, workers stopped, python without -O.
No physical printer, Redis or startup lifespan.
"""
import argparse
import traceback
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4
from unittest.mock import patch

from app.domain.errors.base import DomainError
from app.domain.printing.cancellation_job_service import CancellationJobService
from app.domain.order.order_dispatch_service import OrderDispatchService
from app.models.enums import KitchenTicketType
from app.models.order import OrderStatus
from app.models.order_item import OrderItemStatus as S
from app.models.print_job import PrintJob
from app.services.event_service import EventService
from test_order_consistency import (
    create_fixture, run, session, seed, state, events, expect_error,
    OrderService, OrderItemService, User, ErrorCode, open_cash, pay,
)
from test_order_dispatch_execution import configure_station, record, send
from test_cancellation_job_registration import empty, cleanup, rows
from test_cancellation_ticket_planner import add_second
from test_order_dispatch_api import client, expect
from test_active_order_consistency import compete, order_lock

REASON = "Cambio de pedido"


def cancel(db, f, oid, operation, iid=None, reason=REASON, actor=None):
    uid = f.waiter if actor is None else actor
    if iid is None:
        svc = OrderService(db)
        return svc.cancel_order(svc.get_order(oid, f.rid), uid, reason,
                                operation_id=operation)
    return OrderItemService(db).cancel_item(
        iid, reason, db.get(User, uid), operation_id=operation)


def snapshot(f, oid):
    return record(f, oid), rows(f, oid), sorted(events(f), key=repr), state(f, oid)


def printed(f, screen=True):
    pid = configure_station(f, screen=screen, printing=True)
    oid, iid = seed(f)
    send(f, oid)
    return oid, iid, pid


def pending_whole(f):
    configure_station(f, printing=True)
    oid, iid = seed(f)
    before = len([e for e in events(f) if e[1] == "station"])
    op = uuid4()
    run(lambda db: cancel(db, f, oid, op))
    ops, jobs = rows(f, oid)
    assert len(ops) == 1 and ops[0][1:3] == (op, None)
    assert jobs == [] and state(f, oid).items[0].status == S.CANCELLED
    assert len([e for e in events(f) if e[1] == "station"]) == before


def pending_item(f):
    oid, iid = seed(f)
    before = snapshot(f, oid)
    expect_error(lambda db: cancel(db, f, oid, uuid4(), iid),
                 ErrorCode.ITEM_INVALID_TRANSITION)
    assert snapshot(f, oid) == before


def replay_current(f):
    oid, iid, _ = printed(f)
    second = add_second(f, oid)
    send(f, oid)
    op = uuid4()
    run(lambda db: cancel(db, f, oid, op, iid))
    assert state(f, oid).status != OrderStatus.CANCELLED
    # Another operation changes the order after the first cancellation.
    run(lambda db: OrderItemService(db).update_status(
        second, S.IN_PROGRESS, db.get(User, f.kitchen)))
    before = snapshot(f, oid)
    response = run(lambda db: cancel(db, f, oid, op, iid))
    assert any(i.id == second and i.status == S.IN_PROGRESS for i in response.items)
    assert snapshot(f, oid) == before


def replay_conflicts(f):
    oid, iid, _ = printed(f)
    op = uuid4()
    run(lambda db: cancel(db, f, oid, op, iid))
    before = snapshot(f, oid)
    for args in ({"iid": iid, "reason": "Distinto"},
                 {"iid": iid, "actor": f.admin}, {"iid": None}):
        expect_error(lambda db: cancel(db, f, oid, op, **args),
                     ErrorCode.ORDER_CANCELLATION_IDEMPOTENCY_CONFLICT)
    assert snapshot(f, oid) == before


def financial(f):
    oid, iid, _ = printed(f)
    open_cash(f)
    run(lambda db: pay(db, f, oid, "100"))
    before = snapshot(f, oid)
    for target in (iid, None):
        expect_error(lambda db: cancel(db, f, oid, uuid4(), target),
                     ErrorCode.INVALID_OPERATION)
        assert snapshot(f, oid) == before


def permission(f):
    oid, iid, _ = printed(f)
    before = snapshot(f, oid)
    for target in (iid, None):
        expect_error(lambda db: cancel(db, f, oid, uuid4(), target, actor=f.kitchen),
                     ErrorCode.PERMISSION_DENIED)
    assert snapshot(f, oid) == before


def registration_failure(f):
    oid, iid, _ = printed(f)
    before = snapshot(f, oid)
    original = CancellationJobService.register
    def fail_after_register(self, *args, **kwargs):
        original(self, *args, **kwargs)
        raise RuntimeError("injected after registration")
    with session() as db:
        with patch.object(CancellationJobService, "register", fail_after_register):
            try:
                cancel(db, f, oid, uuid4(), iid)
            except RuntimeError as exc:
                assert str(exc) == "injected after registration"
                assert not db.in_transaction()
            else:
                raise AssertionError("Expected rollback")
    assert snapshot(f, oid) == before


def partial_jobs_failure(f):
    oid, iid, _ = printed(f)
    configure_station(f, printing=True)
    add_second(f, oid)
    send(f, oid)
    before = snapshot(f, oid)
    with session() as db:
        actual_add = db.add
        count = 0
        def fail_second_job(obj, *args, **kwargs):
            nonlocal count
            if isinstance(obj, PrintJob) and obj.ticket_type == KitchenTicketType.CANCELLATION:
                count += 1
                if count == 2:
                    raise RuntimeError("injected second cancellation job")
            return actual_add(obj, *args, **kwargs)
        with patch.object(db, "add", side_effect=fail_second_job):
            try:
                cancel(db, f, oid, uuid4())
            except RuntimeError as exc:
                assert str(exc) == "injected second cancellation job"
                assert count == 2 and not db.in_transaction()
            else:
                raise AssertionError("Expected rollback")
    assert snapshot(f, oid) == before


def outbox_failure(f):
    oid, iid, _ = printed(f)
    before = snapshot(f, oid)
    emit = EventService.emit
    for target in (iid, None):
        def fail_after_emit(self, *args, **kwargs):
            emit(self, *args, **kwargs)
            self.db.flush()
            raise RuntimeError("injected after Outbox")
        with session() as db:
            with patch.object(EventService, "emit", fail_after_emit):
                try:
                    cancel(db, f, oid, uuid4(), target)
                except RuntimeError as exc:
                    assert str(exc) == "injected after Outbox"
                    assert not db.in_transaction()
                else:
                    raise AssertionError("Expected rollback")
        assert snapshot(f, oid) == before


def concurrent_replay(f):
    oid, iid, _ = printed(f)
    op = uuid4()
    barrier = Barrier(2, timeout=5)
    def attempt():
        with session() as db:
            barrier.wait()
            return cancel(db, f, oid, op, iid)
    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = pool.submit(attempt), pool.submit(attempt)
        assert a.result(timeout=20) == b.result(timeout=20)
    ops, jobs = rows(f, oid)
    assert len(ops) == len(jobs) == 1


def concurrent_distinct(f):
    oid, iid, _ = printed(f)
    barrier = Barrier(2, timeout=5)
    def attempt():
        with session() as db:
            barrier.wait()
            try:
                cancel(db, f, oid, uuid4(), iid)
                return "ok"
            except DomainError as exc:
                return exc.code
    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = pool.submit(attempt), pool.submit(attempt)
        results = (a.result(timeout=20), b.result(timeout=20))
    assert results.count("ok") == 1 and ErrorCode.ITEM_INVALID_TRANSITION in results
    assert all(len(x) == 1 for x in rows(f, oid))


def dispatch_then_cancel(f):
    configure_station(f, printing=True)
    oid, iid = seed(f)
    def dispatch(db):
        return OrderDispatchService(db).dispatch(
            restaurant_id=f.rid, order_id=oid, actor_id=f.waiter,
            operation_id=uuid4())
    compete(f, lambda db: order_lock(db, f, oid), dispatch,
            lambda db: cancel(db, f, oid, uuid4(), iid))
    assert all(len(x) == 1 for x in rows(f, oid))
    assert state(f, oid).status == OrderStatus.CANCELLED


def http_contract(f):
    oid, iid, _ = printed(f)
    before = snapshot(f, oid)
    item_url = f"/api/order-items/{iid}/cancel"
    order_url = f"/api/orders/{oid}/cancel"
    op = uuid4()
    body = {"operation_id": str(op), "reason": REASON}
    with client(f) as c:
        for url in (item_url, order_url):
            for bad in ({"reason": REASON}, {"operation_id": "bad", "reason": REASON},
                        {**body, "actor_id": f.admin}):
                expect(c.patch(url, json=bad), 422)
        assert snapshot(f, oid) == before
        first = expect(c.patch(item_url, json=body), 200)
        after = snapshot(f, oid)
        assert expect(c.patch(item_url, json=body), 200) == first
        expect(c.patch(item_url, json={**body, "reason": "Distinto"}), 409,
               "order_cancellation_idempotency_conflict")
        expect(c.patch(order_url, json=body), 409,
               "order_cancellation_idempotency_conflict")
        assert snapshot(f, oid) == after


def http_whole(f):
    oid, iid, _ = printed(f)
    url = f"/api/orders/{oid}/cancel"
    body = {"operation_id": str(uuid4()), "reason": REASON}
    with client(f) as c:
        first = expect(c.patch(url, json=body), 200)
        after = snapshot(f, oid)
        assert expect(c.patch(url, json=body), 200) == first
    assert snapshot(f, oid) == after
    assert all(len(x) == 1 for x in rows(f, oid))


CASES = [
    ("Cancelar orden pendiente", pending_whole),
    ("Rechazar item pendiente", pending_item),
    ("Replay devuelve estado actual", replay_current),
    ("Conflicto de identidad", replay_conflicts),
    ("Rechazo financiero", financial),
    ("Permisos en dominio", permission),
    ("Rollback después de registros", registration_failure),
    ("Rollback segundo trabajo", partial_jobs_failure),
    ("Rollback Outbox individual y completo", outbox_failure),
    ("Replay concurrente", concurrent_replay),
    ("UUID distintos concurrentes", concurrent_distinct),
    ("Despacho gana a cancelación", dispatch_then_cancel),
    ("Contrato HTTP individual y conflicto", http_contract),
    ("Contrato HTTP orden completa", http_whole),
]

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeat", type=int, default=1)
    args = parser.parse_args()
    if args.repeat < 1 or not __debug__:
        raise RuntimeError("Use --repeat >= 1 sin python -O")
    empty()
    passed = failed = 0
    for n in range(args.repeat):
        print(f"\nMARCHA D1.2-E1-C — {n+1}/{args.repeat}")
        for name, case in CASES:
            f = create_fixture()
            try:
                case(f)
            except Exception:
                failed += 1
                traceback.print_exc()
                print("[FAIL]", name)
            else:
                passed += 1
                print("[OK]", name)
            finally:
                cleanup(f)
    empty()
    print(f"Total: {passed+failed}\nExitosas: {passed}\nFallidas: {failed}")
    raise SystemExit(int(bool(failed)))
