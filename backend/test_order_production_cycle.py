"""MARCHA D1.2-D1. Run only on EMPTY restaurant_test with workers stopped."""
import argparse
import traceback

from uuid import uuid4
from sqlalchemy import select
from test_order_consistency import (
    session, run, create_fixture, seed, add, state, expect_error,
    Order, OrderItem, OrderItemStatus as S, OrderStatus, User, UserRole,
    Product, EventOutbox, ErrorCode, WSEvent, OrderService, OrderItemService,
    open_cash, pay,
)
from test_order_dispatch_execution import (
    empty, cleanup, configure_station, second_station, record, send,
)
from test_active_order_consistency import compete, order_lock
from app.domain.kitchen.kitchen_service import KitchenService


def item(f, oid, iid):
    return next(i for i in state(f, oid).items if i.id == iid)


def change(db, f, iid, status, actor=None):
    uid = actor if actor is not None else (
        f.waiter if status == S.DELIVERED else f.kitchen
    )
    return OrderItemService(db).update_status(iid, status, db.get(User, uid)).id


def move(f, iid, status, actor=None):
    return run(lambda db: change(db, f, iid, status, actor))


def reject(f, iid, status, code, actor=None):
    expect_error(lambda db: change(db, f, iid, status, actor), code)


def cancel(db, f, iid):
    return OrderItemService(db).cancel_item(iid, "Prueba", db.get(User, f.waiter),operation_id=uuid4())


def cancel_order(db, f, oid):
    svc = OrderService(db)
    return svc.cancel_order(svc.get_order(oid, f.rid), f.waiter, "Prueba", operation_id=uuid4())


def queue(f, sid=None):
    return run(lambda db: KitchenService(db).get_station_items(
        f.station if sid is None else sid, db.get(User, f.kitchen)))


def outbox(f):
    return run(lambda db: [
        (e.event_type, e.target, e.target_id, e.payload)
        for e in db.scalars(select(EventOutbox)
            .where(EventOutbox.restaurant_id == f.rid)
            .order_by(EventOutbox.id)).all()
    ])


def station_events(f, before):
    return [e for e in outbox(f)[before:] if e[1] == "station"]


def dispatched(f, mode):
    configure_station(f, screen=mode != "TRADITIONAL", printing=mode != "DIGITAL")
    oid, iid = seed(f)
    send(f, oid)
    return oid, iid


def pending(f):
    oid, iid = seed(f)
    i = item(f, oid, iid)
    assert i.production_mode is None and not i.can_mark_delivered
    assert not queue(f)
    reject(f, iid, S.DELIVERED, ErrorCode.ITEM_INVALID_TRANSITION)


def digital(f):
    oid, iid = dispatched(f, "DIGITAL")
    assert item(f, oid, iid).production_mode == "DIGITAL"
    assert not item(f, oid, iid).can_mark_delivered
    assert [i.item_id for i in queue(f)] == [iid]
    reject(f, iid, S.DELIVERED, ErrorCode.ITEM_INVALID_TRANSITION)
    move(f, iid, S.IN_PROGRESS)
    assert queue(f)[0].status == S.IN_PROGRESS
    move(f, iid, S.READY)
    assert not queue(f) and item(f, oid, iid).can_mark_delivered
    move(f, iid, S.DELIVERED)
    assert not item(f, oid, iid).can_mark_delivered
    assert state(f, oid).status == OrderStatus.READY


def traditional(f):
    oid, iid = dispatched(f, "TRADITIONAL")
    assert item(f, oid, iid).production_mode == "TRADITIONAL"
    assert item(f, oid, iid).can_mark_delivered and not queue(f)
    jobs = record(f, oid)["jobs"]
    assert len(jobs) == 1
    before = len(outbox(f))
    move(f, iid, S.DELIVERED)
    emitted = outbox(f)[before:]
    assert not station_events(f, before)
    assert not any(e[0] == WSEvent.ITEM_READY for e in emitted)
    assert any(e[0] == WSEvent.ITEM_STATUS_CHANGED and e[2] == UserRole.WAITER.value for e in emitted)
    assert item(f, oid, iid).status == S.DELIVERED
    assert state(f, oid).status == OrderStatus.READY
    assert record(f, oid)["jobs"] == jobs


def traditional_kitchen(f):
    oid, iid = dispatched(f, "TRADITIONAL")
    before = outbox(f)
    for target in (S.IN_PROGRESS, S.READY):
        reject(f, iid, target, ErrorCode.ITEM_INVALID_TRANSITION, f.kitchen)
    assert item(f, oid, iid).status == S.SENT and outbox(f) == before


def roles(f):
    oid, iid = dispatched(f, "TRADITIONAL")
    for actor in (f.kitchen, f.admin, f.cashier):
        reject(f, iid, S.DELIVERED, ErrorCode.ITEM_STATUS_ROLE_FORBIDDEN, actor)
    assert item(f, oid, iid).status == S.SENT


def hybrid(f):
    oid, iid = dispatched(f, "HYBRID")
    assert item(f, oid, iid).production_mode == "HYBRID"
    assert [i.item_id for i in queue(f)] == [iid]
    reject(f, iid, S.DELIVERED, ErrorCode.ITEM_INVALID_TRANSITION)
    jobs = record(f, oid)["jobs"]
    for target in (S.IN_PROGRESS, S.READY, S.DELIVERED):
        move(f, iid, target)
    assert item(f, oid, iid).status == S.DELIVERED
    assert record(f, oid)["jobs"] == jobs


def digital_to_traditional(f):
    oid, iid = dispatched(f, "DIGITAL")
    configure_station(f, screen=False, printing=True)
    result = run(lambda db: add(db, f, oid, product=f.product2))
    iid2 = next(i.id for i in result.items if i.id != iid)
    send(f, oid)
    assert item(f, oid, iid).production_mode == "DIGITAL"
    assert item(f, oid, iid2).production_mode == "TRADITIONAL"
    assert [i.item_id for i in queue(f)] == [iid]
    reject(f, iid, S.DELIVERED, ErrorCode.ITEM_INVALID_TRANSITION)
    move(f, iid2, S.DELIVERED)
    assert state(f, oid).status == OrderStatus.SENT
    move(f, iid, S.IN_PROGRESS)
    move(f, iid, S.READY)
    move(f, iid, S.DELIVERED)
    assert state(f, oid).status == OrderStatus.READY


def traditional_to_digital(f):
    oid, iid = dispatched(f, "TRADITIONAL")
    configure_station(f, screen=True, printing=False)
    assert not queue(f)
    assert item(f, oid, iid).production_mode == "TRADITIONAL"
    move(f, iid, S.DELIVERED)


def catalog_change(f):
    oid, iid = dispatched(f, "DIGITAL")
    sid = second_station(f)
    with session() as db:
        p = db.get(Product, f.product)
        p.station_id = sid
        p.name = "Nombre nuevo"
        db.commit()
    assert not queue(f, sid)
    assert queue(f)[0].product_name == "Milanesa"
    assert item(f, oid, iid).product_name == "Milanesa"
    before = len(outbox(f))
    move(f, iid, S.IN_PROGRESS)
    es = station_events(f, before)
    assert len(es) == 1 and es[0][2] == str(f.station)
    assert es[0][3]["product"] == "Milanesa"
    before = len(outbox(f))
    move(f, iid, S.READY)
    ready = [e for e in outbox(f)[before:] if e[0] == WSEvent.ITEM_READY]
    assert len(ready) == 1 and ready[0][3]["product"] == "Milanesa"


def inactive_station(f):
    oid, iid = dispatched(f, "DIGITAL")
    configure_station(f, active=False)
    assert [i.item_id for i in queue(f)] == [iid]
    move(f, iid, S.IN_PROGRESS)
    move(f, iid, S.READY)


def legacy(f):
    oid, iid = seed(f)
    with session() as db:
        db.get(OrderItem, iid).status = S.SENT
        db.get(Order, oid).status = OrderStatus.SENT
        db.commit()
    configure_station(f, screen=False, printing=True)
    assert item(f, oid, iid).production_mode is None
    assert not item(f, oid, iid).can_mark_delivered
    assert [i.item_id for i in queue(f)] == [iid]
    reject(f, iid, S.DELIVERED, ErrorCode.ITEM_INVALID_TRANSITION)
    for target in (S.IN_PROGRESS, S.READY, S.DELIVERED):
        move(f, iid, target)


def historical_in_progress(f):
    oid, iid = dispatched(f, "TRADITIONAL")
    with session() as db:
        db.get(OrderItem, iid).status = S.IN_PROGRESS
        db.get(Order, oid).status = OrderStatus.IN_PROGRESS
        db.commit()
    assert item(f, oid, iid).can_mark_delivered and not queue(f)
    reject(f, iid, S.READY, ErrorCode.ITEM_INVALID_TRANSITION)
    move(f, iid, S.DELIVERED)


def cancellation_digital(f):
    oid, iid = dispatched(f, "DIGITAL")
    sid = second_station(f)
    with session() as db:
        p = db.get(Product, f.product)
        p.station_id = sid
        p.name = "Nombre nuevo"
        db.commit()
    before = len(outbox(f))
    run(lambda db: cancel(db, f, iid))
    es = station_events(f, before)
    assert len(es) == 1 and es[0][2] == str(f.station)
    assert es[0][3]["product"] == "Milanesa"
    assert state(f, oid).status == OrderStatus.CANCELLED
    assert not queue(f)


def cancellation_traditional(f):
    oid, iid = dispatched(f, "TRADITIONAL")
    before = len(outbox(f))
    run(lambda db: cancel(db, f, iid))
    assert not station_events(f, before)
    assert item(f, oid, iid).status == S.CANCELLED
    assert not item(f, oid, iid).can_mark_delivered


def whole_cancel(f):
    oid, iid = dispatched(f, "DIGITAL")
    sid = second_station(f)
    configure_station(f, station_id=sid, screen=False, printing=True)
    run(lambda db: add(db, f, oid, product=f.product2))
    send(f, oid)
    with session() as db:
        db.get(Product, f.product).station_id = sid
        db.commit()
    before = len(outbox(f))
    run(lambda db: cancel_order(db, f, oid))
    assert {e[2] for e in station_events(f, before)} == {str(f.station)}
    assert state(f, oid).status == OrderStatus.CANCELLED


def duplicate_delivery(f):
    oid, iid = dispatched(f, "TRADITIONAL")
    before = len(outbox(f))
    compete(f, lambda db: order_lock(db, f, oid),
            lambda db: change(db, f, iid, S.DELIVERED),
            lambda db: change(db, f, iid, S.DELIVERED),
            expected_error=ErrorCode.ITEM_INVALID_TRANSITION)
    assert item(f, oid, iid).status == S.DELIVERED
    es = [e for e in outbox(f)[before:] if e[0] == WSEvent.ITEM_STATUS_CHANGED]
    assert len(es) == 2  # ADMIN + WAITER, once each


def delivery_then_cancel(f):
    oid, iid = dispatched(f, "TRADITIONAL")
    compete(f, lambda db: order_lock(db, f, oid),
            lambda db: change(db, f, iid, S.DELIVERED),
            lambda db: cancel(db, f, iid),
            expected_error=ErrorCode.ITEM_INVALID_TRANSITION)
    assert item(f, oid, iid).status == S.DELIVERED


def isolation(f):
    oid, iid = dispatched(f, "TRADITIONAL")
    other = create_fixture()
    try:
        assert not queue(other, f.station)
        reject(other, iid, S.DELIVERED, ErrorCode.ITEM_NOT_FOUND)
        assert item(f, oid, iid).status == S.SENT
        # Also test an actually visible item from the other restaurant.
        oid2, iid2 = dispatched(other, "DIGITAL")
        assert queue(other)[0].item_id == iid2
        assert not queue(f, other.station)
    finally:
        cleanup(other)


def financial_close(f):
    oid, iid = dispatched(f, "TRADITIONAL")
    open_cash(f)
    run(lambda db: pay(db, f, oid, "100"))
    def close(db):
        svc = OrderService(db)
        return svc.close_order(svc.get_order(oid, f.rid))
    expect_error(close, ErrorCode.ORDER_ITEMS_NOT_DELIVERED)
    move(f, iid, S.DELIVERED)
    assert run(close).status == OrderStatus.CLOSED


CASES = [
    ("Pendiente", pending),
    ("Digital", digital),
    ("Tradicional", traditional),
    ("Tradicional sin estados de cocina", traditional_kitchen),
    ("Permisos de entrega", roles),
    ("Híbrida", hybrid),
    ("Digital a tradicional", digital_to_traditional),
    ("Tradicional a digital", traditional_to_digital),
    ("Cambio de catálogo y eventos históricos", catalog_change),
    ("Estación desactivada con trabajo previo", inactive_station),
    ("Histórico sin despacho", legacy),
    ("Recuperar tradicional IN_PROGRESS previo", historical_in_progress),
    ("Cancelar digital", cancellation_digital),
    ("Cancelar tradicional", cancellation_traditional),
    ("Cancelar orden mixta", whole_cancel),
    ("Entrega concurrente duplicada", duplicate_delivery),
    ("Entrega contra cancelación", delivery_then_cancel),
    ("Aislamiento", isolation),
    ("Cierre pagado exige entrega", financial_close),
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
        print(f"\nMARCHA D1.2-D1 — ejecución {n+1}/{args.repeat}")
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
    print(f"\nLIMPIEZA FINAL COMPLETADA\nTotal: {passed+failed}\nExitosas: {passed}\nFallidas: {failed}")
    return int(bool(failed))


if __name__ == "__main__":
    raise SystemExit(main())
