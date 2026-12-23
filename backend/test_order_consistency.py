"""Marcha D1.1-A — integration tests against an EMPTY restaurant_test.
Run as a standalone script. Stop the application and all workers first.
No Redis, HTTP server or printer is needed. Never run on restaurant.
"""
import argparse
import traceback
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal
from queue import Queue
from time import monotonic, sleep
from uuid import uuid4

from sqlalchemy import text, select, func, delete
import app.models  # register ORM relationships
from app.db.session import SessionLocal
from app.domain.errors.base import DomainError
from app.domain.errors.error_codes import ErrorCode
from app.domain.events.websocket import WSEvent
from app.domain.order.order_service import OrderService
from app.domain.order_item.order_item_service import OrderItemService
from app.domain.cash_register.cash_register_service import CashRegisterService
from app.domain.order.order_dispatch_service import (
    OrderDispatchService,
)

from app.models.order_dispatch import OrderDispatch
from app.models.restaurant import Restaurant
from app.models.user import User, UserRole
from app.models.table import Table
from app.models.category import Category
from app.models.production_station import ProductionStation
from app.models.product import Product
from app.models.order import Order, OrderStatus
from app.models.order_item import OrderItem, OrderItemStatus
from app.models.order_cancellation import OrderCancellation
from app.models.payment import Payment, PaymentMethod
from app.models.cash_register import CashRegister
from app.models.event_outbox import EventOutbox
from app.models.print_job import PrintJob
from app.models.print_job_action import PrintJobAction
from app.schemas.order.order_item import OrderItemCreate
from app.schemas.order.payment import PaymentCreate

D = Decimal
PREFIX = 'TEST_ORDER_CONSISTENCY_'
MODELS = (Restaurant, User, Table, Category, ProductionStation, Product, Order,
    OrderCancellation, OrderDispatch, OrderItem, Payment, CashRegister, EventOutbox, PrintJob, PrintJobAction)


def configure(db):
    name = db.execute(text('SELECT current_database()')).scalar_one()
    if name != 'restaurant_test':
        raise RuntimeError(f'Unsafe database: {name!r}; expected restaurant_test')
    db.execute(text("SET LOCAL lock_timeout = '8s'"))
    db.execute(text("SET LOCAL statement_timeout = '15s'"))


@contextmanager
def session():
    with SessionLocal() as db:
        try:
            configure(db)
            yield db
        finally:
            db.rollback()


def ensure_empty():
    with session() as db:
        counts = {m.__tablename__: db.scalar(select(func.count()).select_from(m)) for m in MODELS}
        if any(counts.values()):
            raise RuntimeError(f'Test database not empty: {counts}')


@dataclass(frozen=True)
class Fixture:
    rid: int
    name: str
    table: int
    product: int
    product2: int
    waiter: int
    kitchen: int
    admin: int
    cashier: int
    station: int


def create_fixture():
    with session() as db:
        name = PREFIX + uuid4().hex[:12]
        r = Restaurant(name=name)
        db.add(r); db.flush()
        users = [User(restaurant_id=r.id, username=role.value.lower(), role=role,
                      password_hash='not-a-login-password', active=True)
                 for role in (UserRole.WAITER, UserRole.KITCHEN, UserRole.ADMIN, UserRole.CASHIER)]
        t = Table(restaurant_id=r.id, number=1)
        c = Category(restaurant_id=r.id, name='Comidas')
        s = ProductionStation(restaurant_id=r.id, name='Cocina', active=True, printer_enabled=False)
        db.add_all([*users, t, c, s]); db.flush()
        p = Product(restaurant_id=r.id, category_id=c.id, station_id=s.id, name='Milanesa', price=D('100.00'))
        p2 = Product(restaurant_id=r.id, category_id=c.id, station_id=s.id, name='Flan', price=D('50.00'))
        db.add_all([p,p2]); db.flush()
        f = Fixture(r.id,name,t.id,p.id,p2.id,*(u.id for u in users),s.id)
        db.commit()
        return f


def cleanup(f):
    with session() as db:
        r = db.get(Restaurant, f.rid)
        if r is None or r.name != f.name or not r.name.startswith(PREFIX):
            raise RuntimeError('Cleanup refused: unexpected restaurant identity')
        for m in (PrintJobAction, PrintJob, OrderCancellation, EventOutbox, Payment, OrderItem, OrderDispatch, Order,
                  CashRegister, Product, Category, ProductionStation, Table, User):
            db.execute(delete(m).where(m.restaurant_id == f.rid))
        db.execute(delete(Restaurant).where(Restaurant.id == f.rid))
        db.commit()


def create_order(f):
    with session() as db:
        o = Order(restaurant_id=f.rid, table_id=f.table, status=OrderStatus.OPEN)
        db.add(o); db.flush(); oid=o.id; db.commit(); return oid


def add(db,f,oid,qty=1,notes=None,product=None):
    s=OrderService(db)
    return s.add_item(s.get_order(oid,f.rid), OrderItemCreate(product_id=product or f.product,quantity=qty,notes=notes))


def send(db, f, oid):
    return OrderDispatchService(db).dispatch(
        restaurant_id=f.rid,
        order_id=oid,
        actor_id=f.waiter,
        operation_id=uuid4(),
    )


def pay(db,f,oid,amount):
    s=OrderService(db)
    return s.add_payment(s.get_order(oid,f.rid),PaymentCreate(method=PaymentMethod.CASH,amount=D(amount))).id


def open_cash(f):
    with session() as db:
        return CashRegisterService(db).open_cash_register(f.rid,f.cashier,D('0')).id


def run(fn):
    with session() as db:
        return fn(db)


def expect_error(fn,code):
    try:
        run(fn)
    except DomainError as exc:
        assert exc.code == code, (exc.code,code)
    else:
        raise AssertionError(f'Expected {code}')


def seed(f,qty=1):
    oid=create_order(f)
    result=run(lambda db:add(db,f,oid,qty))
    return oid,result.items[0].id


def state(f,oid):
    return run(lambda db:OrderService(db).to_order_response(OrderService(db).get_order(oid,f.rid)))


def transition(db,f,iid,status):
    uid=f.waiter if status==OrderItemStatus.DELIVERED else f.kitchen
    return OrderItemService(db).update_status(iid,status,db.get(User,uid)).id


def deliver(f,oid,iid):
    run(lambda db:send(db,f,oid))
    for status in (OrderItemStatus.IN_PROGRESS,OrderItemStatus.READY,OrderItemStatus.DELIVERED):
        run(lambda db:transition(db,f,iid,status))


def events(f):
    return run(
        lambda db: [
            (
                e.event_type,
                e.target,
                e.target_id,
                e.payload,
                e.status,
            )
            for e in db.scalars(
                select(EventOutbox)
                .where(
                    EventOutbox.restaurant_id == f.rid
                )
                .order_by(EventOutbox.id)
            ).all()
        ]
    )


def controlled(f,oid,first,second,*,cash_id=None,expected=None):
    """Hold the real row lock, observe the contender waiting, then run first.
    Both services use their own session; first is called on the lock holder.
    """
    ready=Queue()
    def contender():
        with session() as db:
            ready.put(db.scalar(text('SELECT pg_backend_pid()')))
            try:
                return second(db)
            except DomainError as exc:
                db.rollback()
                return exc.code
    with ThreadPoolExecutor(max_workers=1) as pool:
        with session() as holder:
            if cash_id is not None:
                CashRegisterService(holder).get_cash_register_for_update(f.rid,cash_id)
            else:
                OrderService(holder).get_order_for_update(oid,f.rid)
            holder_pid=holder.scalar(text('SELECT pg_backend_pid()'))
            future=pool.submit(contender)
            pid=ready.get(timeout=5)
            deadline=monotonic()+5
            with session() as observer:
                while monotonic()<deadline:
                    blockers=observer.scalar(text('SELECT pg_blocking_pids(:pid)'),{'pid':pid})
                    if holder_pid in blockers:
                        break
                    if future.done():
                        raise AssertionError(f'Contender finished before blocking: {future.result()!r}')
                    sleep(.02)
                else:
                    raise AssertionError('Expected PostgreSQL lock wait not observed')
            first(holder)  # service commits; finally releases on failure
        result=future.result(timeout=20)
    if expected is not None:
        assert result == expected, (result,expected)
    else:
        assert not isinstance(result,ErrorCode), result
    return result


# Group 1 — ORM / state / outbox

def first_item(f):
    result=run(lambda db:OrderService(db).add_product_to_order(f.rid,f.table,OrderItemCreate(product_id=f.product,quantity=1)))
    r=state(f,result['order_id']); assert r.status==OrderStatus.OPEN and len(r.items)==1 and r.items[0].status==OrderItemStatus.PENDING


def loaded_collection(f):
    oid=create_order(f)
    with session() as db:
        s=OrderService(db); o=s.get_order(oid,f.rid); assert not o.items
        r=s.add_item(o,OrderItemCreate(product_id=f.product,quantity=1)); assert len(r.items)==1
    assert state(f,oid).status==OrderStatus.OPEN


def notes(f):
    oid=create_order(f)
    for n in (' Sin sal','Sin sal   ','Sin sal'):
        run(lambda db:add(db,f,oid,notes=n))
    r=state(f,oid); assert len(r.items)==1 and r.items[0].quantity==3 and r.items[0].notes=='Sin sal'
    for n in ('  ',None): run(lambda db:add(db,f,oid,notes=n))
    r=state(f,oid); assert len(r.items)==2 and any(i.notes is None and i.quantity==2 for i in r.items)


def ready_add(f):
    oid,iid=seed(f); deliver(f,oid,iid)
    r=run(lambda db:add(db,f,oid,product=f.product2)); assert r.status==OrderStatus.OPEN
    assert state(f,oid).status==OrderStatus.OPEN


def ready_delete(f):
    oid,iid=seed(f); deliver(f,oid,iid)
    r=run(lambda db:add(db,f,oid,product=f.product2)); pending=next(i.id for i in r.items if i.status==OrderItemStatus.PENDING)
    run(lambda db:OrderService(db).delete_order_item(f.rid,oid,pending))
    r=state(f,oid); assert r.status==OrderStatus.READY and len(r.items)==1 and r.items[0].id==iid


def last_delete(f):
    oid,iid=seed(f); run(lambda db:OrderService(db).delete_order_item(f.rid,oid,iid))
    r=state(f,oid); assert r.status==OrderStatus.CANCELLED and not r.items


def forbidden_send(f):
    oid,iid=seed(f); before=events(f)
    expect_error(lambda db:OrderItemService(db).update_status(iid,OrderItemStatus.SENT,db.get(User,f.waiter)),ErrorCode.INVALID_OPERATION)
    assert state(f,oid).items[0].status==OrderItemStatus.PENDING and events(f)==before
    run(lambda db:send(db,f,oid)); assert state(f,oid).items[0].status==OrderItemStatus.SENT


def outbox(f):
    oid,iid=seed(f); n=len(events(f))
    run(lambda db:OrderService(db).update_item_quantity(f.rid,iid,2))
    e=events(f); assert len(e)==n+3
    for role in (UserRole.ADMIN,UserRole.WAITER,UserRole.CASHIER):
        assert (WSEvent.ORDER_UPDATED,'role',role.value,{'order_id':oid},'pending') in e
    n=len(e); run(lambda db:send(db,f,oid)); e=events(f)
    assert len(e)==n+7
    assert (WSEvent.ORDER_UPDATED,'station',str(f.station),{'order_id':oid},'pending') in e


# Group 2 — financial invariants

def closed_cash(f):
    oid,_=seed(f); expect_error(lambda db:pay(db,f,oid,'10'),ErrorCode.CASH_REGISTER_NOT_OPEN)
    assert state(f,oid).total_paid==0


def valid_payment(f):
    oid,_=seed(f); open_cash(f); run(lambda db:pay(db,f,oid,'40'))
    r=state(f,oid); assert r.total_paid==D('40') and r.remaining==D('60')


def excessive_payment(f):
    oid,_=seed(f); open_cash(f); before=events(f)
    expect_error(lambda db:pay(db,f,oid,'101'),ErrorCode.PAYMENT_EXCEEDS_REMAINING)
    assert state(f,oid).total_paid==0 and events(f)==before


def discount(db,f,oid,amount):
    s=OrderService(db); return s.apply_discount(s.get_order(oid,f.rid),D(amount))


def negative_discount(f):
    oid,_=seed(f); expect_error(lambda db:discount(db,f,oid,'-1'),ErrorCode.INVALID_OPERATION)
    assert state(f,oid).discount==0


def reduce_discount(f):
    oid,iid=seed(f,2); run(lambda db:discount(db,f,oid,'150'))
    expect_error(lambda db:OrderService(db).update_item_quantity(f.rid,iid,1),ErrorCode.INVALID_OPERATION)
    assert state(f,oid).items[0].quantity==2


def delete_paid(f):
    oid,iid=seed(f); open_cash(f); run(lambda db:pay(db,f,oid,'40'))
    expect_error(lambda db:OrderService(db).delete_order_item(f.rid,oid,iid),ErrorCode.INVALID_OPERATION)
    assert state(f,oid).total_paid==40 and len(state(f,oid).items)==1


def historical_payment(f):
    oid,_=seed(f); cid=open_cash(f); pid=run(lambda db:pay(db,f,oid,'40'))
    # Deliberate historical fixture, not a legitimate close operation: normal close
    # rejects this open order. Isolate the payment's original-register guard.
    with session() as db:
        db.get(CashRegister,cid).is_open=False; db.commit()
    open_cash(f)
    expect_error(lambda db:OrderService(db).delete_payment(f.rid,pid),ErrorCode.CASH_REGISTER_NOT_OPEN)
    assert state(f,oid).total_paid==40


# Group 3 — actual concurrent transactions / isolation

def concurrent_add(f):
    oid,_=seed(f)
    controlled(f,oid,lambda db:add(db,f,oid),lambda db:add(db,f,oid))
    r=state(f,oid); assert len(r.items)==1 and r.items[0].quantity==3


def concurrent_send(f):
    oid,_=seed(f); n=len(events(f))
    controlled(f,oid,lambda db:send(db,f,oid),lambda db:send(db,f,oid),expected=ErrorCode.NOT_PENDING_ITEMS_TO_SEND)
    assert state(f,oid).items[0].status==OrderItemStatus.SENT and len(events(f))==n+7


def quantity_send(f):
    oid,iid=seed(f)
    controlled(f,oid,lambda db:send(db,f,oid),lambda db:OrderService(db).update_item_quantity(f.rid,iid,3),expected=ErrorCode.ITEM_ALREADY_SENT)
    r=state(f,oid); assert r.items[0].quantity==1 and r.items[0].status==OrderItemStatus.SENT


def delete_send(f):
    oid,iid=seed(f)
    controlled(f,oid,lambda db:send(db,f,oid),lambda db:OrderService(db).delete_order_item(f.rid,oid,iid),expected=ErrorCode.ITEM_ALREADY_SENT)
    assert state(f,oid).items[0].status==OrderItemStatus.SENT


def concurrent_status(f):
    oid,iid=seed(f); r=run(lambda db:add(db,f,oid,product=f.product2)); iid2=next(i.id for i in r.items if i.id!=iid)
    run(lambda db:send(db,f,oid))
    for i in (iid,iid2): run(lambda db:transition(db,f,i,OrderItemStatus.IN_PROGRESS))
    controlled(f,oid,lambda db:transition(db,f,iid,OrderItemStatus.READY),lambda db:transition(db,f,iid2,OrderItemStatus.READY))
    r=state(f,oid); assert r.status==OrderStatus.READY and all(i.status==OrderItemStatus.READY for i in r.items)


def concurrent_pay(f):
    oid,_=seed(f); cid=open_cash(f)
    controlled(f,oid,lambda db:pay(db,f,oid,'70'),lambda db:pay(db,f,oid,'60'),cash_id=cid,expected=ErrorCode.PAYMENT_EXCEEDS_REMAINING)
    r=state(f,oid); assert r.total_paid==70 and len(r.payments)==1 and r.remaining==30


def pay_reduce(f):
    oid,iid=seed(f,2); cid=open_cash(f)
    controlled(f,oid,lambda db:pay(db,f,oid,'150'),lambda db:OrderService(db).update_item_quantity(f.rid,iid,1),expected=ErrorCode.INVALID_OPERATION)
    r=state(f,oid); assert r.items[0].quantity==2 and r.total_paid==150


def cancel_send(f):
    oid,_=seed(f)
    def cancel(db):
        s=OrderService(db); return s.cancel_order(s.get_order(oid,f.rid),f.waiter,'Prueba',operation_id=uuid4())
    controlled(f,oid,cancel,lambda db:send(db,f,oid),expected=ErrorCode.ORDER_ALREADY_CANCELLED)
    r=state(f,oid); assert r.status==OrderStatus.CANCELLED and all(i.status==OrderItemStatus.CANCELLED for i in r.items)


def isolation(f):
    other=create_fixture()
    try:
        oid,iid=seed(f); oid2,iid2=seed(other)
        for a,b,oi,ii in ((f,other,oid2,iid2),(other,f,oid,iid)):
            expect_error(lambda db:OrderService(db).get_order_for_update(oi,a.rid),ErrorCode.ORDER_NOT_FOUND)
            expect_error(lambda db:OrderService(db).get_item_for_update(ii,a.rid),ErrorCode.ITEM_NOT_FOUND)
            expect_error(lambda db:OrderService(db).update_item_quantity(a.rid,ii,5),ErrorCode.ITEM_NOT_FOUND)
            expect_error(lambda db:OrderItemService(db).cancel_item(ii,'Prueba',db.get(User,a.waiter),operation_id=uuid4()),ErrorCode.ITEM_NOT_FOUND)
        assert state(f,oid).items[0].quantity==state(other,oid2).items[0].quantity==1
    finally:
        cleanup(other)


CASES = [
 ('Primer producto',first_item),('Colección precargada',loaded_collection),('Notas normalizadas',notes),
 ('Agregar a READY',ready_add),('Eliminar pendiente y recuperar READY',ready_delete),('Eliminar último activo',last_delete),
 ('Envío genérico prohibido',forbidden_send),('Eventos Outbox',outbox),
 ('Pago con caja cerrada',closed_cash),('Pago válido',valid_payment),('Pago excesivo',excessive_payment),
 ('Descuento negativo',negative_discount),('Reducción incompatible con descuento',reduce_discount),
 ('Eliminación incompatible con pagos',delete_paid),('Pago de caja histórica',historical_payment),
 ('Adiciones concurrentes',concurrent_add),('Envíos concurrentes',concurrent_send),('Envío contra cantidad',quantity_send),
 ('Envío contra eliminación',delete_send),('Estados concurrentes',concurrent_status),('Pagos concurrentes',concurrent_pay),
 ('Pago contra reducción',pay_reduce),('Cancelación contra envío',cancel_send),('Aislamiento multi-tenant',isolation),
]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repeat',type=int,default=1)
    args=parser.parse_args()
    if not 1<=args.repeat<=20: parser.error('--repeat must be 1..20')
    ensure_empty(); passed=failed=0
    for n in range(args.repeat):
        print(f'\nMARCHA D1.1-A — ejecución {n+1}/{args.repeat}')
        for name,case in CASES:
            ensure_empty(); f=create_fixture()
            try:
                case(f)
            except Exception:
                failed+=1; print(f'[FAIL] {name}',flush=True); traceback.print_exc()
            else:
                passed+=1; print(f'[OK] {name}',flush=True)
            finally:
                cleanup(f); ensure_empty()
    print(f'\nLIMPIEZA FINAL COMPLETADA\nTotal: {passed+failed}\nExitosas: {passed}\nFallidas: {failed}')
    return int(failed!=0)


if __name__=='__main__':
    raise SystemExit(main())
