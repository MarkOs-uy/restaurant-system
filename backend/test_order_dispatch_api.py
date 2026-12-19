"""D1.2-C3 — HTTP integration with real PostgreSQL, isolated principal.
Run exclusively on empty restaurant_test, all workers stopped, without -O.
The TestClient does NOT run the app lifespan. JWT issuance/verification is
not under test: only the route's waiter_or_admin dependency is overridden.
"""
import argparse
import traceback
from contextlib import contextmanager
from types import SimpleNamespace
from uuid import uuid4
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import app
from app.dependencies.roles import waiter_or_admin
from app.domain.order.order_dispatch_service import OrderDispatchService
from app.services.event_service import EventService
from app.models.order import OrderStatus
from app.models.order_item import OrderItemStatus
from app.models.user import User, UserRole
from app.models.table import Table
from app.models.enums import PrintJobStatus

from test_order_consistency import create_fixture, seed, add, run, session, events
from test_order_dispatch_execution import empty, cleanup, configure_station, record


@contextmanager
def client(f, actor=None):
    old = app.dependency_overrides.copy()
    uid = f.waiter if actor is None else actor
    app.dependency_overrides[waiter_or_admin] = lambda: SimpleNamespace(
        id=uid, restaurant_id=f.rid
    )
    c = TestClient(app, raise_server_exceptions=False)
    try:
        yield c
    finally:
        c.close()
        app.dependency_overrides.clear()
        app.dependency_overrides.update(old)


def url(oid):
    return f"/api/orders/{oid}/send-to-kitchen"


def send(c, oid, op):
    return c.post(url(oid), json={"operation_id": str(op)})


def expect(res, status, code=None):
    assert res.status_code == status, (res.status_code, res.text)
    data = res.json()
    if code is not None:
        assert data.get("error") == code, data
    return data


def snapshot(f, oid):
    return record(f, oid), events(f)


def digital(f):
    oid, _ = seed(f)
    op = uuid4()
    with client(f) as c:
        out = expect(send(c, oid, op), 200)
    assert out["id"] == oid and out["status"] == OrderStatus.SENT.value
    d = record(f, oid)
    assert len(d["dispatches"]) == 1 and d["dispatches"][0][1] == op
    assert not d["jobs"] and d["items"][0][1] == OrderItemStatus.SENT


def traditional(f):
    configure_station(f, screen=False, printing=True)
    oid, _ = seed(f)
    with client(f) as c:
        expect(send(c, oid, uuid4()), 200)
    d = record(f, oid)
    assert len(d["dispatches"]) == len(d["jobs"]) == 1
    assert d["jobs"][0][4] == PrintJobStatus.PENDING


def body_validation(f):
    oid, _ = seed(f)
    before = snapshot(f, oid)
    with client(f) as c:
        for body in ({}, {"operation_id": None}, {"operation_id": "bad"},
                     {"operation_id": str(uuid4()), "restaurant_id": f.rid},
                     {"operation_id": str(uuid4()), "actor_id": f.admin}):
            expect(c.post(url(oid), json=body), 422)
        expect(c.post(url(oid)), 422)
    assert snapshot(f, oid) == before


def replay(f):
    configure_station(f, printing=True)
    oid, _ = seed(f)
    op = uuid4()
    with client(f) as c:
        first = expect(send(c, oid, op), 200)
        before = snapshot(f, oid)
        assert expect(send(c, oid, op), 200) == first
    assert snapshot(f, oid) == before


def replay_new_items(f):
    oid, _ = seed(f)
    op = uuid4()
    with client(f) as c:
        expect(send(c, oid, op), 200)
        run(lambda db: add(db, f, oid, product=f.product2))
        before = snapshot(f, oid)
        result = expect(send(c, oid, op), 200)
        assert any(i["status"] == OrderItemStatus.PENDING.value for i in result["items"])
        assert snapshot(f, oid) == before
        expect(send(c, oid, uuid4()), 200)
    assert len(record(f, oid)["dispatches"]) == 2


def conflict_actor(f):
    oid, _ = seed(f)
    op = uuid4()
    with client(f) as c:
        expect(send(c, oid, op), 200)
    before = snapshot(f, oid)
    with client(f, f.admin) as c:
        expect(send(c, oid, op), 409, "order_dispatch_idempotency_conflict")
    assert snapshot(f, oid) == before


def conflict_order(f):
    oid, _ = seed(f)
    with session() as db:
        table = Table(restaurant_id=f.rid, number=2)
        db.add(table)
        db.flush()
        tid = table.id
        db.commit()
    from test_active_order_consistency import add as add_to_table
    oid2 = run(lambda db: add_to_table(db, f, tid))
    op = uuid4()
    with client(f) as c:
        expect(send(c, oid, op), 200)
        before = snapshot(f, oid2)
        expect(send(c, oid2, op), 409, "order_dispatch_idempotency_conflict")
    assert snapshot(f, oid2) == before


def no_pending(f):
    oid, _ = seed(f)
    with client(f) as c:
        expect(send(c, oid, uuid4()), 200)
        before = snapshot(f, oid)
        expect(send(c, oid, uuid4()), 409, "not_pending_items_to_send")
    assert snapshot(f, oid) == before


def other_tenant(f):
    other = create_fixture()
    try:
        oid, _ = seed(other)
        before = snapshot(other, oid)
        with client(f) as c:
            expect(send(c, oid, uuid4()), 404, "order_not_found")
        assert snapshot(other, oid) == before
    finally:
        cleanup(other)


def role_and_inactive(f):
    oid, _ = seed(f)
    before = snapshot(f, oid)
    # The route dependency is simulated; the domain must independently
    # recheck the persisted user's role and active flag.
    with client(f, f.kitchen) as c:
        expect(send(c, oid, uuid4()), 403, "permission_denied")
    with session() as db:
        db.get(User, f.waiter).active = False
        db.commit()
    with client(f) as c:
        expect(send(c, oid, uuid4()), 403, "user_inactive")
    assert snapshot(f, oid) == before


def advisory_timeout(f):
    configure_station(f, printing=True)
    oid, _ = seed(f)
    op = uuid4()
    before = snapshot(f, oid)
    with client(f) as c:
        with session() as holder:
            OrderDispatchService(holder)._lock_operation(f.rid, op)
            res = send(c, oid, op)
            expect(res, 503, "order_dispatch_busy")
            assert snapshot(f, oid) == before
        expect(send(c, oid, op), 200)
        after = snapshot(f, oid)
        expect(send(c, oid, op), 200)
        assert snapshot(f, oid) == after
    d = record(f, oid)
    assert len(d["dispatches"]) == len(d["jobs"]) == 1


def order_row_timeout(f):
    oid, _ = seed(f)
    op = uuid4()
    before = snapshot(f, oid)
    with client(f) as c:
        with session() as holder:
            OrderDispatchService(holder).orders.get_order_for_update(oid, f.rid)
            expect(send(c, oid, op), 503, "order_dispatch_busy")
            assert snapshot(f, oid) == before
        expect(send(c, oid, op), 200)
    assert len(record(f, oid)["dispatches"]) == 1


def rollback_http(f):
    configure_station(f, printing=True)
    oid, _ = seed(f)
    op = uuid4()
    before = snapshot(f, oid)
    orig = EventService.emit
    def fail(self, *args, **kwargs):
        orig(self, *args, **kwargs)
        self.db.flush()
        raise RuntimeError("D1.2-C3 forced transactional failure")
    with client(f) as c:
        with patch.object(EventService, "emit", fail):
            expect(send(c, oid, op), 500)
        assert snapshot(f, oid) == before
        expect(send(c, oid, op), 200)
    assert len(record(f, oid)["jobs"]) == 1


CASES = [
    ("Despacho digital HTTP", digital),
    ("Despacho tradicional HTTP", traditional),
    ("Body obligatorio y validación UUID", body_validation),
    ("Replay HTTP", replay),
    ("Replay con nuevos pendientes", replay_new_items),
    ("Conflicto de actor", conflict_actor),
    ("Conflicto de orden", conflict_order),
    ("Sin pendientes", no_pending),
    ("Aislamiento por restaurante", other_tenant),
    ("Revalidación de rol y usuario", role_and_inactive),
    ("Timeout advisory y reintento", advisory_timeout),
    ("Timeout de fila de orden y reintento", order_row_timeout),
    ("Rollback tras fallo HTTP 500", rollback_http),
]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--repeat", type=int, default=1)
    args = p.parse_args()
    if args.repeat < 1 or not __debug__:
        raise RuntimeError("Use --repeat >= 1 and do not use python -O")
    empty()
    passed = failed = 0
    for n in range(args.repeat):
        print(f"\nMARCHA D1.2-C3 — ejecución {n + 1}/{args.repeat}")
        for label, case in CASES:
            f = create_fixture()
            try:
                case(f)
            except Exception:
                failed += 1
                print(f"[FAIL] {label}", flush=True)
                traceback.print_exc()
            else:
                passed += 1
                print(f"[OK] {label}", flush=True)
            finally:
                cleanup(f)
    empty()
    print("\nLIMPIEZA FINAL COMPLETADA")
    print(f"Total: {passed+failed}\nExitosas: {passed}\nFallidas: {failed}")
    return int(bool(failed))


if __name__ == "__main__":
    raise SystemExit(main())
