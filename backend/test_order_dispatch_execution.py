"""MARCHA D1.2-C2 — only on EMPTY restaurant_test; no running workers.
Requires test_order_consistency.py and test_active_order_consistency.py.
Tests persistence and transactional behavior, not physical printing.
"""
import argparse
import traceback
from uuid import uuid4
from unittest.mock import patch

from sqlalchemy import select, delete, func

from app.domain.order.order_dispatch_service import OrderDispatchService
from app.domain.printing.print_job_service import PrintJobService
from app.services.event_service import EventService
from app.models.order_dispatch import OrderDispatch
from app.models.order_cancellation import OrderCancellation
from app.models.printer import Printer
from app.models.cash_movement import CashMovement
from app.models.enums import (
    PrintJobStatus, KitchenTicketType, PrinterDriverType, PrinterConnectionType,
)
from test_order_consistency import (
    session, run, ensure_empty, create_fixture, seed, add, state,
    expect_error, events, PREFIX, Restaurant, User, Table, Category,
    ProductionStation, Product, Order, OrderItem, OrderItemStatus,
    OrderStatus, Payment, CashRegister, EventOutbox, PrintJob,
    PrintJobAction, ErrorCode, WSEvent,
)
from test_active_order_consistency import compete, order_lock


def empty():
    ensure_empty()
    with session() as db:
        for model in (Printer, OrderCancellation, OrderDispatch, CashMovement):
            assert db.scalar(select(func.count()).select_from(model)) == 0, model.__tablename__


def cleanup(f):
    with session() as db:
        r = db.get(Restaurant, f.rid)
        if r is None or r.name != f.name or not r.name.startswith(PREFIX):
            raise RuntimeError("Cleanup refused: unexpected restaurant identity")
        for model in (PrintJobAction, PrintJob, OrderCancellation, EventOutbox, Payment,
                      OrderItem, OrderDispatch, Order, CashRegister,
                      Product, Category, ProductionStation, Printer, Table, User):
            db.execute(delete(model).where(model.restaurant_id == f.rid))
        db.execute(delete(Restaurant).where(Restaurant.id == f.rid))
        db.commit()


def configure_station(f, *, screen=True, printing=False, active=True,
                      printer_active=True, station_id=None, printer_id=None):
    """Direct fixture setup, not a test of the station/printer CRUD."""
    with session() as db:
        station = db.get(ProductionStation, station_id or f.station)
        if printing and printer_id is None:
            p = Printer(
                restaurant_id=f.rid, name="Printer " + uuid4().hex[:8],
                driver_type=PrinterDriverType.ESCPOS,
                connection_type=PrinterConnectionType.TCP,
                host="127.0.0.1", port=9100,
                paper_width_mm=80, chars_per_line=48,
                encoding="cp850", escpos_code_page=2,
                disable_multibyte_mode=True, supports_cut=True,
                active=printer_active,
            )
            db.add(p)
            db.flush()
            printer_id = p.id
        station.screen_enabled = screen
        station.printer_enabled = printing
        station.printer_id = printer_id if printing else None
        station.active = active
        db.commit()
        return printer_id


def second_station(f):
    with session() as db:
        s = ProductionStation(restaurant_id=f.rid, name="Bar",
                              active=True, screen_enabled=True, printer_enabled=False)
        db.add(s)
        db.flush()
        db.get(Product, f.product2).station_id = s.id
        sid = s.id
        db.commit()
        return sid


def dispatch(db, f, oid, op, actor=None):
    return OrderDispatchService(db).dispatch(
        restaurant_id=f.rid, order_id=oid,
        actor_id=f.waiter if actor is None else actor, operation_id=op,
    )


def send(f, oid, op=None, actor=None):
    op = op or uuid4()
    return run(lambda db: dispatch(db, f, oid, op, actor))


def record(f, oid):
    """Detached primitive snapshots, from a fresh session after commit."""
    def query(db):
        ds = db.scalars(select(OrderDispatch).where(
            OrderDispatch.restaurant_id == f.rid,
            OrderDispatch.order_id == oid).order_by(OrderDispatch.id)).all()
        items = db.scalars(select(OrderItem).where(
            OrderItem.restaurant_id == f.rid,
            OrderItem.order_id == oid).order_by(OrderItem.id)).all()
        jobs = db.scalars(select(PrintJob).where(
            PrintJob.restaurant_id == f.rid,
            PrintJob.order_id == oid).order_by(PrintJob.id)).all()
        return {
            "dispatches": [(d.id, d.operation_id, d.sent_by_id, d.sent_at) for d in ds],
            "items": [(i.id, i.status, i.dispatch_id, i.production_station_id,
                       i.product_name_snapshot, i.screen_enabled_snapshot,
                       i.printer_enabled_snapshot) for i in items],
            "jobs": [(j.id, j.station_id, j.printer_id, j.operation_id,
                      j.status, j.ticket_type, j.payload) for j in jobs],
        }
    return run(query)


def station_events(f, before):
    return [e for e in events(f)[before:]
            if e[1] == "station" and e[0] == WSEvent.ORDER_UPDATED]


def digital(f):
    oid, iid = seed(f)
    before = len(events(f))
    op = uuid4()
    result = send(f, oid, op)
    data = record(f, oid)
    assert result.status == OrderStatus.SENT
    assert len(data["dispatches"]) == 1 and data["dispatches"][0][1] == op
    assert data["items"] == [(iid, OrderItemStatus.SENT, data["dispatches"][0][0],
                              f.station, "Milanesa", True, False)]
    assert not data["jobs"]
    assert [e[2] for e in station_events(f, before)] == [str(f.station)]


def traditional(f):
    pid = configure_station(f, screen=False, printing=True)
    oid, iid = seed(f)
    before = len(events(f))
    op = uuid4()
    send(f, oid, op)
    data = record(f, oid)
    assert data["items"][0][-2:] == (False, True)
    assert not station_events(f, before)
    assert len(data["jobs"]) == 1
    j = data["jobs"][0]
    assert j[1:6] == (f.station, pid, op, PrintJobStatus.PENDING, KitchenTicketType.NEW_ORDER)
    payload = j[6]
    assert payload["order_id"] == oid and payload["sent_by_id"] == f.waiter
    assert payload["items"][0]["order_item_id"] == iid
    assert payload["items"][0]["product_name"] == "Milanesa"
    from datetime import datetime
    assert datetime.fromisoformat(payload["sent_at"].replace("Z", "+00:00")) == data["dispatches"][0][3]


def hybrid(f):
    configure_station(f, printing=True)
    oid, _ = seed(f)
    before = len(events(f))
    send(f, oid)
    d = record(f, oid)
    assert d["items"][0][-2:] == (True, True)
    assert len(d["jobs"]) == 1 and d["jobs"][0][4] == PrintJobStatus.PENDING
    assert [e[2] for e in station_events(f, before)] == [str(f.station)]


def inactive_printer(f):
    configure_station(f, screen=False, printing=True, printer_active=False)
    oid, _ = seed(f)
    send(f, oid)
    d = record(f, oid)
    assert d["jobs"][0][4] == PrintJobStatus.BLOCKED
    assert d["items"][0][1] == OrderItemStatus.SENT
    assert len(d["dispatches"]) == 1


def inactive_station(f):
    oid, _ = seed(f)
    configure_station(f, active=False)
    before = record(f, oid), events(f)
    expect_error(lambda db: dispatch(db, f, oid, uuid4()), ErrorCode.STATION_NOT_FOUND)
    assert (record(f, oid), events(f)) == before


def multiple_stations(f):
    sid = second_station(f)
    p = configure_station(f, printing=True)
    p2 = configure_station(f, printing=True, station_id=sid)
    oid, _ = seed(f)
    run(lambda db: add(db, f, oid, product=f.product2))
    before = len(events(f))
    op = uuid4()
    send(f, oid, op)
    d = record(f, oid)
    assert len(d["dispatches"]) == 1
    assert {(j[1], j[2], j[3]) for j in d["jobs"]} == {(f.station, p, op), (sid, p2, op)}
    assert {e[2] for e in station_events(f, before)} == {str(f.station), str(sid)}


def same_printer(f):
    sid = second_station(f)
    p = configure_station(f, printing=True)
    configure_station(f, printing=True, station_id=sid, printer_id=p)
    oid, _ = seed(f)
    run(lambda db: add(db, f, oid, product=f.product2))
    send(f, oid)
    jobs = record(f, oid)["jobs"]
    assert len(jobs) == 2 and {j[1] for j in jobs} == {f.station, sid}
    assert {j[2] for j in jobs} == {p}


def grouped_items(f):
    configure_station(f, printing=True)
    oid, _ = seed(f, qty=2)
    run(lambda db: add(db, f, oid, qty=3, notes="Sin azúcar", product=f.product2))
    send(f, oid)
    jobs = record(f, oid)["jobs"]
    assert len(jobs) == 1
    payload = jobs[0][6]["items"]
    assert [(i["product_name"], i["quantity"], i["notes"]) for i in payload] == [
        ("Milanesa", 2, None), ("Flan", 3, "Sin azúcar")]


def addition(f):
    configure_station(f, printing=True)
    oid, _ = seed(f)
    send(f, oid)
    run(lambda db: add(db, f, oid, product=f.product2))
    send(f, oid)
    d = record(f, oid)
    assert len(d["dispatches"]) == 2
    assert [j[5] for j in d["jobs"]] == [KitchenTicketType.NEW_ORDER, KitchenTicketType.ADDITION]
    assert len(d["jobs"][1][6]["items"]) == 1
    assert d["items"][0][2] != d["items"][1][2]


def new_station_addition(f):
    sid = second_station(f)
    configure_station(f, printing=True)
    configure_station(f, printing=True, station_id=sid)
    oid, _ = seed(f)
    send(f, oid)
    run(lambda db: add(db, f, oid, product=f.product2))
    send(f, oid)
    jobs = record(f, oid)["jobs"]
    assert [j[5] for j in jobs] == [KitchenTicketType.NEW_ORDER, KitchenTicketType.NEW_ORDER]


def replay(f):
    configure_station(f, printing=True)
    oid, _ = seed(f)
    op = uuid4()
    send(f, oid, op)
    run(lambda db: add(db, f, oid, product=f.product2))
    before = record(f, oid), events(f)
    result = send(f, oid, op)
    assert (record(f, oid), events(f)) == before
    assert any(i.status == OrderItemStatus.PENDING for i in result.items)


def replay_other_actor(f):
    oid, _ = seed(f)
    op = uuid4()
    send(f, oid, op)
    before = record(f, oid), events(f)
    expect_error(lambda db: dispatch(db, f, oid, op, f.admin),
                 ErrorCode.ORDER_DISPATCH_IDEMPOTENCY_CONFLICT)
    assert (record(f, oid), events(f)) == before


def no_pending(f):
    oid, _ = seed(f)
    send(f, oid)
    before = record(f, oid), events(f)
    expect_error(lambda db: dispatch(db, f, oid, uuid4()), ErrorCode.NOT_PENDING_ITEMS_TO_SEND)
    assert (record(f, oid), events(f)) == before


def historical_snapshot(f):
    configure_station(f, printing=True)
    oid, iid = seed(f)
    send(f, oid)
    before = record(f, oid)
    sid = second_station(f)
    with session() as db:
        p = db.get(Product, f.product)
        p.name = "Milanesa nueva"
        p.station_id = sid
        db.commit()
    assert record(f, oid) == before
    assert next(i for i in state(f, oid).items if i.id == iid).product_name == "Milanesa"
    run(lambda db: add(db, f, oid))
    send(f, oid)
    d = record(f, oid)
    assert d["items"][1][3:5] == (sid, "Milanesa nueva")
    assert len(d["jobs"]) == 1  # second station is digital


def digital_then_hybrid(f):
    oid, _ = seed(f)
    send(f, oid)
    configure_station(f, printing=True)
    run(lambda db: add(db, f, oid, product=f.product2))
    send(f, oid)
    d = record(f, oid)
    assert d["items"][0][-2:] == (True, False)
    assert d["items"][1][-2:] == (True, True)
    assert len(d["jobs"]) == 1 and d["jobs"][0][5] == KitchenTicketType.ADDITION


def rollback_after_first_job(f):
    sid = second_station(f)
    configure_station(f, printing=True)
    configure_station(f, printing=True, station_id=sid)
    oid, _ = seed(f)
    run(lambda db: add(db, f, oid, product=f.product2))
    before = record(f, oid), events(f)
    op = uuid4()
    real = PrintJobService.enqueue
    calls = 0
    def fail(self, *args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("D1.2-C2 injected enqueue failure")
        return real(self, *args, **kwargs)
    with session() as db:
        with patch.object(PrintJobService, "enqueue", fail):
            try:
                dispatch(db, f, oid, op)
            except RuntimeError as exc:
                assert str(exc) == "D1.2-C2 injected enqueue failure"
            else:
                raise AssertionError("Expected injected failure")
        assert not db.in_transaction(), "Service must roll back"
    assert calls == 2 and (record(f, oid), events(f)) == before
    send(f, oid, op)
    assert len(record(f, oid)["jobs"]) == 2


def rollback_outbox(f):
    configure_station(f, printing=True)
    oid, _ = seed(f)
    before = record(f, oid), events(f)
    real = EventService.emit
    calls = 0
    def fail(self, *args, **kwargs):
        nonlocal calls
        calls += 1
        real(self, *args, **kwargs)
        if calls == 2:
            self.db.flush()
            raise RuntimeError("D1.2-C2 injected outbox failure")
    with session() as db:
        with patch.object(EventService, "emit", fail):
            try:
                dispatch(db, f, oid, uuid4())
            except RuntimeError as exc:
                assert str(exc) == "D1.2-C2 injected outbox failure"
            else:
                raise AssertionError("Expected injected failure")
        assert not db.in_transaction()
    assert (record(f, oid), events(f)) == before


def concurrent_replay(f):
    configure_station(f, printing=True)
    oid, _ = seed(f)
    op = uuid4()
    compete(f, lambda db: OrderDispatchService(db)._lock_operation(restaurant_id=f.rid, operation_id=op),
            lambda db: dispatch(db, f, oid, op),
            lambda db: dispatch(db, f, oid, op))
    d = record(f, oid)
    assert len(d["dispatches"]) == len(d["jobs"]) == 1


def concurrent_different_operations(f):
    configure_station(f, printing=True)
    oid, _ = seed(f)
    a, b = uuid4(), uuid4()
    # Hold the first operation AND the order in canonical order.
    def lock(db):
        OrderDispatchService(db)._lock_operation(restaurant_id=f.rid, operation_id=a)
        order_lock(db, f, oid)
    compete(f, lock, lambda db: dispatch(db, f, oid, a),
            lambda db: dispatch(db, f, oid, b),
            expected_error=ErrorCode.NOT_PENDING_ITEMS_TO_SEND)
    d = record(f, oid)
    assert len(d["dispatches"]) == len(d["jobs"]) == 1


def product_change_before_dispatch(f):
    oid, _ = seed(f)
    sid = second_station(f)
    def lock(db):
        db.query(Product).filter(Product.id == f.product).with_for_update(of=Product).one()
    def change(db):
        p = db.get(Product, f.product)
        p.name = "Nombre definitivo"
        p.station_id = sid
        db.commit()
    compete(f, lock, change, lambda db: dispatch(db, f, oid, uuid4()))
    assert record(f, oid)["items"][0][3:5] == (sid, "Nombre definitivo")


CASES = [
    ("Digital", digital), ("Tradicional", traditional), ("Híbrida", hybrid),
    ("Impresora inactiva", inactive_printer), ("Estación inactiva", inactive_station),
    ("Varias estaciones", multiple_stations), ("Impresora compartida", same_printer),
    ("Agrupar ítems", grouped_items), ("Adición", addition),
    ("Primera comanda de otra estación", new_station_addition),
    ("Replay con nuevos pendientes", replay), ("Replay de otro actor", replay_other_actor),
    ("UUID nuevo sin pendientes", no_pending), ("Instantánea histórica", historical_snapshot),
    ("Digital a híbrida entre envíos", digital_then_hybrid),
    ("Rollback después del primer trabajo", rollback_after_first_job),
    ("Rollback Outbox", rollback_outbox),
    ("Replay concurrente", concurrent_replay),
    ("Despachos concurrentes con UUID distintos", concurrent_different_operations),
    ("Cambio de producto antes del despacho", product_change_before_dispatch),
]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeat", type=int, default=1)
    args = parser.parse_args()
    if args.repeat < 1 or not __debug__:
        raise RuntimeError("Use --repeat >= 1 and do not use python -O")
    empty()
    passed = failed = 0
    for n in range(args.repeat):
        print(f"\nMARCHA D1.2-C2 — ejecución {n + 1}/{args.repeat}")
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
    print(f"Total: {passed + failed}\nExitosas: {passed}\nFallidas: {failed}")
    return int(bool(failed))


if __name__ == "__main__":
    raise SystemExit(main())
