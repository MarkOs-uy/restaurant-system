"""MARCHA D1.2-E1-A: resolver original histórico, no encolar ni imprimir.

Sólo restaurant_test vacía y workers detenidos. Reutiliza fixtures D1.2-C2.
"""
import argparse
import traceback
from datetime import datetime, timezone


from app.domain.printing.cancellation_ticket_planner import CancellationTicketPlanner
from app.models.enums import KitchenTicketType
from test_order_consistency import (
    session, run, create_fixture, seed, add, expect_error, events,
    Order, OrderItem, OrderItemStatus as S, OrderStatus, OrderService,
    User, Product, ProductionStation, PrintJob, ErrorCode,
)
from test_order_dispatch_execution import (
    empty, cleanup, configure_station, second_station, record, send,
)

STAMP = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)


def resolve(db, f, oid, ids, actor_id=None, reason="  Cambio de pedido  "):
    order = OrderService(db).get_order_for_update(
        order_id=oid, restaurant_id=f.rid,
    )
    actor = db.get(User, f.waiter if actor_id is None else actor_id)
    return CancellationTicketPlanner(db).plan(
        order=order, actor=actor, item_ids=ids,
        reason=reason, cancelled_at=STAMP,
    )


def plan(f, oid, ids, **kwargs):
    before = (record(f, oid), events(f))
    result = run(lambda db: resolve(db, f, oid, ids, **kwargs))
    assert (record(f, oid), events(f)) == before, "El plan no puede escribir"
    return result


def add_second(f, oid):
    response = run(lambda db: add(db, f, oid, qty=3, notes="Sin azúcar", product=f.product2))
    return next(i.id for i in response.items if i.product_name == "Flan")


def pending(f):
    configure_station(f, printing=True)
    oid, iid = seed(f)
    assert plan(f, oid, [iid]) == ()


def digital(f):
    configure_station(f, printing=False)
    oid, iid = seed(f)
    send(f, oid)
    configure_station(f, printing=True)
    assert plan(f, oid, [iid]) == ()


def print_mode(f, screen):
    pid = configure_station(f, screen=screen, printing=True)
    oid, iid = seed(f, qty=2)
    send(f, oid)
    job = record(f, oid)["jobs"][0]
    (p,) = plan(f, oid, [iid])
    assert (p.original_job_id, p.printer_id) == (job[0], pid)
    assert p.ticket.ticket_type == KitchenTicketType.CANCELLATION
    assert p.ticket.sent_at == STAMP and p.ticket.sent_by_id == f.waiter
    assert len(p.ticket.items) == 1
    i = p.ticket.items[0]
    assert (i.order_item_id, i.product_name, i.quantity, i.cancellation_reason) == (
        iid, "Milanesa", 2, "Cambio de pedido")


def blocked_original(f):
    pid = configure_station(f, printing=True, printer_active=False)
    oid, iid = seed(f)
    send(f, oid)
    (p,) = plan(f, oid, [iid])
    assert p.printer_id == pid
    # Preparar no significa que el destino esté disponible ni que pueda
    # imprimirse: esa decisión pertenece a la futura cola de cancelación.


def partial_and_grouped(f):
    configure_station(f, printing=True)
    oid, first = seed(f, qty=2)
    second = add_second(f, oid)
    send(f, oid)
    (partial,) = plan(f, oid, [second])
    assert len(partial.ticket.items) == 1
    assert partial.ticket.items[0].notes == "Sin azúcar"
    (both,) = plan(f, oid, [second, first])
    assert {i.order_item_id for i in both.ticket.items} == {first, second}


def two_stations(f):
    sid = second_station(f)
    pid = configure_station(f, printing=True)
    configure_station(f, printing=True, station_id=sid, printer_id=pid)
    oid, first = seed(f)
    second = add_second(f, oid)
    send(f, oid)
    plans = plan(f, oid, [first, second])
    assert len(plans) == 2
    assert {p.printer_id for p in plans} == {pid}
    assert {p.ticket.station_id for p in plans} == {f.station, sid}
    assert {tuple(i.order_item_id for i in p.ticket.items) for p in plans} == {(first,), (second,)}


def changed_printer(f):
    pid1 = configure_station(f, printing=True)
    oid, first = seed(f)
    send(f, oid)
    pid2 = configure_station(f, printing=True)
    assert pid1 != pid2
    second = add_second(f, oid)
    send(f, oid)
    configure_station(f, printing=False, active=False)
    plans = plan(f, oid, [first, second])
    assert len(plans) == 2
    assert {p.ticket.station_id for p in plans} == {f.station}
    assert {p.printer_id: p.ticket.items[0].order_item_id for p in plans} == {
        pid1: first, pid2: second}


def addition_same_printer(f):
    pid = configure_station(f, printing=True)
    oid, first = seed(f)
    send(f, oid)
    second = add_second(f, oid)
    send(f, oid)
    plans = plan(f, oid, [first, second])
    assert len(plans) == 2 and {p.printer_id for p in plans} == {pid}
    assert len({p.original_job_id for p in plans}) == 2


def historical_names(f):
    pid = configure_station(f, printing=True)
    oid, iid = seed(f)
    send(f, oid)
    sid = second_station(f)
    with session() as db:
        product = db.get(Product, f.product)
        product.name = "Producto nuevo"
        product.station_id = sid
        db.get(ProductionStation, f.station).name = "Estación renombrada"
        db.commit()
    (p,) = plan(f, oid, [iid], actor_id=f.admin)
    assert p.printer_id == pid
    assert p.ticket.station_name == "Cocina"
    assert p.ticket.items[0].product_name == "Milanesa"
    assert p.ticket.sent_by_id == f.admin


def legacy(f):
    configure_station(f, printing=True)
    oid, iid = seed(f)
    with session() as db:
        db.get(OrderItem, iid).status = S.SENT
        db.get(Order, oid).status = OrderStatus.SENT
        db.commit()
    assert plan(f, oid, [iid]) == ()


def mixed_pending(f):
    configure_station(f, printing=True)
    oid, first = seed(f)
    send(f, oid)
    second = add_second(f, oid)
    (p,) = plan(f, oid, [first, second])
    assert [i.order_item_id for i in p.ticket.items] == [first]


def missing_original(f):
    configure_station(f, printing=True)
    oid, iid = seed(f)
    send(f, oid)
    jid = record(f, oid)["jobs"][0][0]
    with session() as db:
        db.delete(db.get(PrintJob, jid))
        db.commit()
    expect_error(lambda db: resolve(db, f, oid, [iid]), ErrorCode.PRINT_JOB_INVALID_PAYLOAD)


def wrong_original_payload(f):
    configure_station(f, printing=True)
    oid, iid = seed(f)
    send(f, oid)
    jid = record(f, oid)["jobs"][0][0]
    with session() as db:
        j = db.get(PrintJob, jid)
        payload = dict(j.payload)
        payload["items"] = [{**payload["items"][0], "quantity": 999}]
        j.payload = payload
        db.commit()
    expect_error(lambda db: resolve(db, f, oid, [iid]), ErrorCode.PRINT_JOB_INVALID_PAYLOAD)


def bad_selection(f):
    configure_station(f, printing=True)
    oid, iid = seed(f)
    send(f, oid)
    expect_error(lambda db: resolve(db, f, oid, [iid, iid]), ErrorCode.INVALID_OPERATION)
    expect_error(lambda db: resolve(db, f, oid, [iid], reason="  "), ErrorCode.INVALID_OPERATION)
    expect_error(lambda db: resolve(db, f, oid, [iid], actor_id=f.kitchen), ErrorCode.PERMISSION_DENIED)
    expect_error(lambda db: resolve(db, f, oid, [iid], actor_id=f.cashier), ErrorCode.PERMISSION_DENIED)


def isolation(f):
    configure_station(f, printing=True)
    oid, iid = seed(f)
    send(f, oid)
    other = create_fixture()
    try:
        oid2, iid2 = seed(other)
        expect_error(lambda db: resolve(db, f, oid, [iid2]), ErrorCode.ITEM_NOT_IN_ORDER)
        expect_error(lambda db: resolve(db, f, oid, [iid], actor_id=other.waiter), ErrorCode.PERMISSION_DENIED)
        assert plan(other, oid2, [iid2]) == ()
    finally:
        cleanup(other)


CASES = [
    ("Pendiente", pending),
    ("Digital tras habilitar impresión", digital),
    ("Tradicional", lambda f: print_mode(f, False)),
    ("Híbrida", lambda f: print_mode(f, True)),
    ("Original bloqueado", blocked_original),
    ("Parcial / agrupar por original", partial_and_grouped),
    ("Estaciones distintas con impresora compartida", two_stations),
    ("Misma estación con dos destinos históricos", changed_printer),
    ("Adición con la misma impresora", addition_same_printer),
    ("Catálogo y actor históricos", historical_names),
    ("Histórico sin despacho", legacy),
    ("Mezcla despachado y pendiente", mixed_pending),
    ("Original ausente", missing_original),
    ("Payload original incoherente", wrong_original_payload),
    ("Selección y roles inválidos", bad_selection),
    ("Aislamiento", isolation),
]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeat", type=int, default=1)
    args = parser.parse_args()
    if args.repeat < 1 or not __debug__:
        raise RuntimeError("Use --repeat >= 1 y no use python -O")
    empty()
    passed = failed = 0
    for n in range(args.repeat):
        print(f"\nMARCHA D1.2-E1-A — ejecución {n+1}/{args.repeat}")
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
