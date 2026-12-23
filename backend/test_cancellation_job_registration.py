"""D1.2-E1-B: persistent cancellation identity / queue, no real printers.
Only on empty restaurant_test with all workers stopped.
"""
import argparse
import traceback
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import select, delete, func
from sqlalchemy.exc import IntegrityError

from app.domain.printing.cancellation_job_service import CancellationJobService
from app.domain.printing.print_queue_service import PrintQueueService
from app.models.order_cancellation import OrderCancellation
from app.models.enums import KitchenTicketType, PrintJobStatus
from test_order_consistency import (
    session, run, create_fixture, seed, add, state, expect_error, events,
    Order, OrderItem, OrderItemStatus as S, OrderService, OrderItemService,
    User, PrintJob, ErrorCode, Restaurant, PREFIX,
)
from app.models.printer import Printer
from test_order_dispatch_execution import (
    empty as old_empty, cleanup as old_cleanup, configure_station, record, send,
)
from test_cancellation_ticket_planner import add_second

STAMP = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
REASON = "Cambio de pedido"


def empty():
    old_empty()
    with session() as db:
        assert db.scalar(select(func.count()).select_from(OrderCancellation)) == 0


def cleanup(f):
    with session() as db:
        r = db.get(Restaurant, f.rid)
        if r is None or r.name != f.name or not r.name.startswith(PREFIX):
            raise RuntimeError("Cleanup refused")
        # El hijo referencia al original; eliminar los dos en una sentencia.
        db.execute(delete(PrintJob).where(
            PrintJob.restaurant_id == f.rid,
            PrintJob.cancellation_id.is_not(None),
        ))
        db.execute(delete(OrderCancellation).where(OrderCancellation.restaurant_id == f.rid))
        db.commit()
    old_cleanup(f)


def prepare(db, f, oid, op, iid=None, reason=REASON, actor=None):
    return CancellationJobService(db).prepare(
        restaurant_id=f.rid, order_id=oid, actor_id=f.waiter if actor is None else actor,
        operation_id=op, target_item_id=iid, reason=reason,
    )


def register(db, f, oid, op, iid=None, reason=REASON, actor=None):
    # E1-C: usar la verdadera operación, no registrar dos veces.
    actor_id = f.waiter if actor is None else actor
    if iid is None:
        svc = OrderService(db)
        svc.cancel_order(svc.get_order(oid, f.rid), actor_id, reason,
                         operation_id=op)
    else:
        OrderItemService(db).cancel_item(iid, reason, db.get(User, actor_id),
                                         operation_id=op)
    return db.scalar(select(OrderCancellation.id).where(
        OrderCancellation.restaurant_id == f.rid,
        OrderCancellation.operation_id == op,
    ))


def rows(f, oid):
    def query(db):
        jobs = db.scalars(select(PrintJob).where(
            PrintJob.restaurant_id == f.rid, PrintJob.order_id == oid,
            PrintJob.cancellation_id.is_not(None),
        ).order_by(PrintJob.id)).all()
        ops = db.scalars(select(OrderCancellation).where(
            OrderCancellation.restaurant_id == f.rid, OrderCancellation.order_id == oid,
        ).order_by(OrderCancellation.id)).all()
        return [(o.id, o.operation_id, o.target_item_id, o.reason) for o in ops], [
            (j.id, j.cancellation_id, j.cancellation_of_id, j.printer_id,
             j.station_id, j.operation_id, j.status, j.ticket_type, j.payload)
            for j in jobs]
    return run(query)


def dispatch_printed(f, *, active=True):
    pid = configure_station(f, printing=True, printer_active=active)
    oid, iid = seed(f)
    send(f, oid)
    return oid, iid, pid


def digital(f):
    oid, iid = seed(f)
    send(f, oid)
    op = uuid4()
    cid = run(lambda db: register(db, f, oid, op, iid))
    assert rows(f, oid) == ([(cid, op, iid, REASON)], [])


def single(f):
    oid, iid, pid = dispatch_printed(f)
    original = record(f, oid)["jobs"][0]
    op = uuid4()
    cid = run(lambda db: register(db, f, oid, op, iid))
    ops, jobs = rows(f, oid)
    assert ops == [(cid, op, iid, REASON)]
    (j,) = jobs
    assert j[1:5] == (cid, original[0], pid, f.station)
    assert j[6:8] == (PrintJobStatus.PENDING, KitchenTicketType.CANCELLATION)
    assert j[8]["items"][0]["order_item_id"] == iid
    assert j[8]["items"][0]["cancellation_reason"] == REASON
    assert record(f, oid)["jobs"][0] == original
    assert state(f, oid).items[0].status == S.CANCELLED
    before = rows(f, oid), events(f)
    assert run(lambda db: register(db, f, oid, op, iid)) == cid
    assert (rows(f, oid), events(f)) == before
    expect_error(lambda db: prepare(db, f, oid, op, iid, "Otro motivo"),
                 ErrorCode.ORDER_CANCELLATION_IDEMPOTENCY_CONFLICT)


def multiple(f):
    oid, first, pid1 = dispatch_printed(f)
    pid2 = configure_station(f, printing=True)
    second = add_second(f, oid)
    send(f, oid)
    op = uuid4()
    cid = run(lambda db: register(db, f, oid, op))
    ops, jobs = rows(f, oid)
    assert ops == [(cid, op, None, REASON)]
    assert len(jobs) == 2 and {j[1] for j in jobs} == {cid}
    assert {j[3] for j in jobs} == {pid1, pid2}
    assert {j[4] for j in jobs} == {f.station}
    assert len({j[5] for j in jobs}) == 2
    assert {j[8]["items"][0]["order_item_id"] for j in jobs} == {first, second}


def inactive(f):
    oid, iid, pid = dispatch_printed(f)
    with session() as db:
        db.get(Printer, pid).active = False
        db.commit()
    run(lambda db: register(db, f, oid, uuid4(), iid))
    assert rows(f, oid)[1][0][6] == PrintJobStatus.BLOCKED


def rollback(f):
    oid, iid, _ = dispatch_printed(f)
    before = record(f, oid), events(f), rows(f, oid)
    with session() as db:
        prepared = prepare(db, f, oid, uuid4(), iid)
        CancellationJobService(db).register(prepared, cancelled_at=STAMP)
        db.rollback()
    assert (record(f, oid), events(f), rows(f, oid)) == before


def fifo(f):
    oid, iid, _ = dispatch_printed(f)
    original = record(f, oid)["jobs"][0][0]
    run(lambda db: register(db, f, oid, uuid4(), iid))
    child = rows(f, oid)[1][0][0]
    with session() as db:
        q = PrintQueueService(db)
        claim = q.claim_next("test-cancel-fifo")
        assert claim is not None and claim.job_id == original
        db.commit()
    with session() as db:
        q = PrintQueueService(db)
        assert q.claim_next("test-cancel-fifo") is None
        # Simulación lógica, ninguna transmisión TCP.
        q.mark_sent(claim)
        db.commit()
    with session() as db:
        q = PrintQueueService(db)
        second = q.claim_next("test-cancel-fifo")
        assert second is not None and second.job_id == child
        db.rollback()


def route_constraint(f):
    oid, iid, _ = dispatch_printed(f)
    configure_station(f, printing=True)
    add_second(f, oid)
    send(f, oid)
    original2 = record(f, oid)["jobs"][1][0]
    run(lambda db: register(db, f, oid, uuid4(), iid))
    jid = rows(f, oid)[1][0][0]
    with session() as db:
        db.get(PrintJob, jid).cancellation_of_id = original2
        try:
            db.flush()
        except IntegrityError as exc:
            assert exc.orig.diag.constraint_name == "fk_print_job_cancellation_source"
            db.rollback()
        else:
            raise AssertionError("Se aceptó una contracomanda de otra impresora")


CASES = [("Digital con identidad", digital),
         ("Individual, replay y conflicto", single),
         ("Dos originales de la misma estación", multiple),
         ("Impresora histórica inactiva", inactive),
         ("Rollback", rollback),
         ("FIFO sin impresión TCP", fifo),
         ("FK de ruta histórica", route_constraint)]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeat", type=int, default=1)
    args = parser.parse_args()
    if args.repeat < 1 or not __debug__:
        raise RuntimeError("Use --repeat >= 1 sin python -O")
    empty()
    passed = failed = 0
    for n in range(args.repeat):
        print(f"\nMARCHA D1.2-E1-B — {n+1}/{args.repeat}")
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
