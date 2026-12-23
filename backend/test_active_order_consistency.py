"""Marcha D1.1-B. Run only on empty restaurant_test, with all workers stopped.
Requires test_order_consistency.py (D1.1-A) in the same directory.
"""
import argparse
import traceback

from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from time import monotonic, sleep
from uuid import uuid4

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from test_order_consistency import (
    D, Order, OrderStatus, OrderItemStatus, Table, OrderService,
    OrderItemCreate, DomainError, ErrorCode, WSEvent, session, run,
    ensure_empty, create_fixture, cleanup, state, events, expect_error,
    seed, deliver, open_cash, pay,
)
from app.domain.table.table_service import TableService
from app.domain.order.constants import ACTIVE_ORDER_STATUSES
from app.schemas.table import TableUpdate
from app.models.printer import Printer
from app.models.cash_movement import CashMovement


def empty():
    ensure_empty()
    with session() as db:
        for model in (Printer, CashMovement):
            assert db.query(model).count() == 0, model.__tablename__


def verify_index():
    with session() as db:
        row = db.execute(text('''SELECT i.indisunique, i.indisvalid, i.indisready,
            pg_get_indexdef(i.indexrelid), pg_get_expr(i.indpred,i.indrelid)
            FROM pg_index i JOIN pg_class c ON c.oid=i.indexrelid
            WHERE i.indrelid='orders'::regclass AND c.relname='uq_active_order_per_table' ''')).one_or_none()
        assert row and all(row[:3]) and row[4], 'Missing or invalid unique partial index'
        print('Index:', row[3])


def add(db, f, table=None, product=None):
    return OrderService(db).add_product_to_order(f.rid, table or f.table,
        OrderItemCreate(product_id=product or f.product, quantity=1))['order_id']


def deactivate(db,f):
    TableService(db).deactivate_table(f.rid,f.table)
    return 'deactivated'


def activate(db,f):
    TableService(db).activate_table(f.rid,f.table)


def active(f, table=None):
    return run(lambda db: list(db.scalars(select(Order.id).where(
        Order.restaurant_id==f.rid, Order.table_id==(table or f.table),
        Order.status.in_(ACTIVE_ORDER_STATUSES))).all()))


def is_active(f):
    return run(lambda db: db.get(Table,f.table).active)


def new_table(f):
    with session() as db:
        t=Table(restaurant_id=f.rid,number=2); db.add(t); db.flush(); tid=t.id; db.commit(); return tid


def cancel(db,f,oid):
    s=OrderService(db); return s.cancel_order(s.get_order(oid,f.rid),f.waiter,'Prueba D1.1-B', operation_id=uuid4())


def close(db,f,oid):
    s=OrderService(db); return s.close_order(s.get_order(oid,f.rid))


def ready_paid(f):
    oid,iid=seed(f); deliver(f,oid,iid); open_cash(f); run(lambda db:pay(db,f,oid,'100')); return oid


def direct(db,f,status,table=None):
    o=Order(restaurant_id=f.rid,table_id=table or f.table,status=status)
    db.add(o); db.flush(); return o.id


def duplicate_error(fn):
    try:
        run(fn)
    except IntegrityError as exc:
        orig=exc.orig
        assert getattr(orig,'pgcode',None)=='23505', repr(orig)
        assert orig.diag.constraint_name=='uq_active_order_per_table', orig.diag.constraint_name
    else:
        raise AssertionError('Expected unique partial index violation')


def compete(f, lock, first, second, *, expected_error=None):
    """Observe contender blocked by holder before running first on holder."""
    ready=Queue()
    def contender():
        with session() as db:
            ready.put(db.scalar(text('SELECT pg_backend_pid()')))
            try:
                return ('ok',second(db))
            except DomainError as exc:
                db.rollback(); return ('error',exc.code)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with session() as holder:
            lock(holder)
            hp=holder.scalar(text('SELECT pg_backend_pid()'))
            future=pool.submit(contender)
            pid=ready.get(timeout=5)
            with session() as observer:
                deadline=monotonic()+5
                while monotonic()<deadline:
                    blockers=observer.scalar(text('SELECT pg_blocking_pids(:pid)'),{'pid':pid})
                    if hp in blockers: break
                    if future.done(): raise AssertionError(f'Contender did not wait: {future.result()!r}')
                    sleep(.02)
                else: raise AssertionError('Expected lock wait not observed')
            a=first(holder)
        kind,b=future.result(timeout=20)
    if expected_error is None: assert kind=='ok', (kind,b)
    else: assert (kind,b)==('error',expected_error), (kind,b,expected_error)
    return a,b


def table_lock(db,f):
    return db.query(Table).filter(Table.id==f.table,Table.restaurant_id==f.rid).with_for_update(of=Table).one()


def order_lock(db,f,oid):
    return OrderService(db).get_order_for_update(oid,f.rid)


# Business rules

def first_order(f):
    oid=run(lambda db:add(db,f)); assert active(f)==[oid]
    r=state(f,oid); assert r.status==OrderStatus.OPEN and len(r.items)==1


def existing_order(f):
    a=run(lambda db:add(db,f)); b=run(lambda db:add(db,f,product=f.product2))
    assert a==b and active(f)==[a] and len(state(f,a).items)==2


def after_close(f):
    a=ready_paid(f); run(lambda db:close(db,f,a)); b=run(lambda db:add(db,f))
    assert a!=b and active(f)==[b] and state(f,a).status==OrderStatus.CLOSED


def after_cancel(f):
    a=run(lambda db:add(db,f)); run(lambda db:cancel(db,f,a)); b=run(lambda db:add(db,f))
    assert a!=b and active(f)==[b] and state(f,a).status==OrderStatus.CANCELLED


def inactive_reject(f):
    run(lambda db:deactivate(db,f)); before=events(f)
    expect_error(lambda db:add(db,f),ErrorCode.INVALID_OPERATION)
    assert not active(f) and not is_active(f) and events(f)==before


def active_reject(f):
    oid=run(lambda db:add(db,f)); before=events(f)
    expect_error(lambda db:deactivate(db,f),ErrorCode.TABLE_HAS_ACTIVE_ORDER)
    # The generic update must not provide a bypass.
    expect_error(lambda db:TableService(db).update_table(f.rid,f.table,TableUpdate(active=False)),ErrorCode.INVALID_OPERATION)
    assert is_active(f) and active(f)==[oid] and events(f)==before


def empty_deactivate(f):
    run(lambda db:deactivate(db,f)); assert not is_active(f) and not active(f)
    assert (WSEvent.TABLE_DEACTIVATED,'broadcast',None,{'table_id':f.table},'pending') in events(f)


def reactivate(f):
    run(lambda db:deactivate(db,f)); run(lambda db:activate(db,f)); oid=run(lambda db:add(db,f))
    assert is_active(f) and active(f)==[oid]


# Database constraints

def duplicate_active(f):
    oid=run(lambda db:add(db,f))
    for status in ACTIVE_ORDER_STATUSES:
        duplicate_error(lambda db:direct(db,f,status))
    assert active(f)==[oid]


def historical(f):
    with session() as db:
        for status in (OrderStatus.CLOSED,OrderStatus.CANCELLED,OrderStatus.CLOSED): direct(db,f,status)
        db.commit()
    oid=run(lambda db:add(db,f)); assert active(f)==[oid]
    assert run(lambda db:db.query(Order).filter(Order.restaurant_id==f.rid).count())==4


def distinct_tables(f):
    t2=new_table(f); a=run(lambda db:add(db,f)); b=run(lambda db:add(db,f,t2))
    assert a!=b and active(f)==[a] and active(f,t2)==[b]


def historical_reopen(f):
    with session() as db:
        old=direct(db,f,OrderStatus.CANCELLED); db.commit()
    oid=run(lambda db:add(db,f))
    def reopen(db):
        db.get(Order,old).status=OrderStatus.OPEN; db.flush()
    duplicate_error(reopen)
    assert active(f)==[oid] and state(f,old).status==OrderStatus.CANCELLED


# Real concurrency

def first_race(f):
    a,b=compete(f,lambda db:table_lock(db,f),lambda db:add(db,f),lambda db:add(db,f))
    assert a==b and active(f)==[a]
    r=state(f,a); assert len(r.items)==1 and r.items[0].quantity==2


def different_products(f):
    a,b=compete(f,lambda db:table_lock(db,f),lambda db:add(db,f),lambda db:add(db,f,product=f.product2))
    assert a==b and active(f)==[a] and len(state(f,a).items)==2


def create_wins(f):
    a,_=compete(f,lambda db:table_lock(db,f),lambda db:add(db,f),lambda db:deactivate(db,f),expected_error=ErrorCode.TABLE_HAS_ACTIVE_ORDER)
    assert is_active(f) and active(f)==[a]


def deactivate_wins(f):
    compete(f,lambda db:table_lock(db,f),lambda db:deactivate(db,f),lambda db:add(db,f),expected_error=ErrorCode.INVALID_OPERATION)
    assert not is_active(f) and not active(f)


def close_wins(f):
    oid=ready_paid(f)
    _,b=compete(f,lambda db:order_lock(db,f,oid),lambda db:close(db,f,oid),lambda db:add(db,f,product=f.product2))
    assert b!=oid and active(f)==[b] and state(f,oid).status==OrderStatus.CLOSED
    assert len(state(f,b).items)==1


def add_wins(f):
    oid=ready_paid(f)
    # Hold table AND order in the normal acquisition order; close waits on order.
    def lock(db):
        table_lock(db,f); order_lock(db,f,oid)
    a,_=compete(f,lock,lambda db:add(db,f,product=f.product2),lambda db:close(db,f,oid),expected_error=ErrorCode.ORDER_HAS_REMAINING_BALANCE)
    r=state(f,oid); assert a==oid and active(f)==[oid] and r.remaining==D('50') and len(r.items)==2


def rollback_creation(f):
    def rollback(db):
        direct(db,f,OrderStatus.OPEN); db.rollback(); return 'rolled back'
    _,oid=compete(f,lambda db:table_lock(db,f),rollback,lambda db:add(db,f))
    assert active(f)==[oid] and run(lambda db:db.query(Order).filter(Order.restaurant_id==f.rid).count())==1


def independent_tables(f):
    t2=new_table(f)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with session() as holder:
            table_lock(holder,f)
            future=pool.submit(lambda:run(lambda db:add(db,f,t2)))
            oid=future.result(timeout=5)  # must finish while first table is locked
            assert active(f,t2)==[oid] and not active(f)


# Isolation and atomicity

def isolation(f):
    other=create_fixture()
    try:
        for a,b in ((f,other),(other,f)):
            expect_error(lambda db:add(db,a,b.table),ErrorCode.TABLE_NOT_FOUND)
            expect_error(lambda db:TableService(db).deactivate_table(a.rid,b.table),ErrorCode.TABLE_NOT_FOUND)
        assert not active(f) and not active(other) and is_active(f) and is_active(other)
    finally: cleanup(other)


def failed_first_item(f):
    # Invalid quantity fails after creating/flushing an order in the service.
    expect_error(lambda db:OrderService(db).add_product_to_order(f.rid,f.table,
        OrderItemCreate(product_id=f.product,quantity=0)),ErrorCode.INVALID_OPERATION)
    assert run(lambda db:db.query(Order).filter(Order.restaurant_id==f.rid).count())==0
    assert not events(f)
    oid=run(lambda db:add(db,f)); assert active(f)==[oid]


def rollback_outbox(f):
    # Inject a failure AFTER the real event has been queued and flushed,
    # BEFORE the service's commit. Patch only this service instance's emitter.
    from unittest.mock import patch
    from app.services.event_service import EventService
    original=EventService.emit
    class InjectedFailure(Exception): pass
    def failing_emit(self,*args,**kwargs):
        original(self,*args,**kwargs)
        self.db.flush()
        raise InjectedFailure('intentional rollback')
    try:
        with patch.object(EventService,'emit',failing_emit):
            run(lambda db:add(db,f))
    except InjectedFailure: pass
    else: raise AssertionError('Injected failure was not triggered')
    assert not events(f) and not active(f)
    assert run(lambda db:db.query(Order).filter(Order.restaurant_id==f.rid).count())==0
    oid=run(lambda db:add(db,f)); assert active(f)==[oid] and events(f)


CASES=[('Primera orden',first_order),('Orden existente',existing_order),('Nueva tras cierre',after_close),
 ('Nueva tras cancelación',after_cancel),('Mesa inactiva',inactive_reject),('Desactivación con orden activa y PATCH genérico',active_reject),
 ('Desactivación sin orden',empty_deactivate),('Reactivación',reactivate),('Índice: duplicados activos',duplicate_active),
 ('Índice: históricos múltiples',historical),('Índice: mesas distintas',distinct_tables),('Índice: reapertura histórica',historical_reopen),
 ('Creación concurrente',first_race),('Productos diferentes concurrentes',different_products),('Creación gana',create_wins),
 ('Desactivación gana',deactivate_wins),('Cierre gana',close_wins),('Agregado gana',add_wins),('Rollback de creación',rollback_creation),
 ('Mesas independientes',independent_tables),('Aislamiento multi-tenant',isolation),('Primer producto fallido',failed_first_item),
 ('Rollback de Outbox',rollback_outbox)]


def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('--repeat',type=int,default=1); args=p.parse_args()
    if not 1<=args.repeat<=20: p.error('--repeat must be 1..20')
    if not __debug__: p.error('Do not run with -O: assertions are required')
    empty(); verify_index(); passed=failed=0
    for n in range(args.repeat):
        print(f'\nMARCHA D1.1-B — ejecución {n+1}/{args.repeat}')
        for name,case in CASES:
            empty(); f=create_fixture()
            try: case(f)
            except Exception:
                failed+=1; print(f'[FAIL] {name}',flush=True); traceback.print_exc()
            else:
                passed+=1; print(f'[OK] {name}',flush=True)
            finally: cleanup(f); empty()
    print(f'\nLIMPIEZA FINAL COMPLETADA\nTotal: {passed+failed}\nExitosas: {passed}\nFallidas: {failed}')
    return int(failed!=0)


if __name__=='__main__': raise SystemExit(main())
