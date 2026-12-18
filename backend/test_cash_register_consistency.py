"""Marcha D1.1-C: PostgreSQL integration tests on EMPTY restaurant_test.
Requires both prior test scripts in the same directory. Stop all app workers.
"""
import argparse
import traceback
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from sqlalchemy import text, delete
from sqlalchemy.exc import IntegrityError
from pydantic import ValidationError
from test_order_consistency import (
    D, session, run, create_fixture, cleanup as cleanup_base, expect_error,
    seed, deliver, pay, state, events, OrderService, ErrorCode, CashRegisterService,
    CashRegister, Payment, PaymentMethod, PaymentCreate, Order, OrderStatus,
)
from test_active_order_consistency import empty, compete, add, active, new_table, close, direct
from app.domain.cash_register.cash_register_lock import acquire_cash_register_lifecycle_lock
from app.domain.cash_register.cash_movement_service import CashMovementService
from app.models.cash_movement import CashMovement, CashMovementType
from app.schemas.cash_register import CashRegisterOpen, CashRegisterClose, CashMovementCreate
from app.schemas.order.order_item import OrderItemCreate

INDEX = 'uq_open_cash_register_per_restaurant'
IN = CashMovementType.CASH_IN
OUT = CashMovementType.CASH_OUT


def cleanup(f):
    with session() as db:
        from app.models.restaurant import Restaurant
        r = db.get(Restaurant, f.rid)
        assert r is not None and r.name == f.name and r.name.startswith('TEST_ORDER_CONSISTENCY_')
        db.execute(delete(CashMovement).where(CashMovement.cash_register_id.in_(
            db.query(CashRegister.id).filter(CashRegister.restaurant_id == f.rid).statement)))
        db.commit()
    cleanup_base(f)


def verify_index():
    with session() as db:
        row = db.execute(text('''SELECT i.indisunique, i.indisvalid, i.indisready,
            pg_get_indexdef(i.indexrelid), pg_get_expr(i.indpred,i.indrelid)
            FROM pg_index i JOIN pg_class c ON c.oid=i.indexrelid
            WHERE i.indrelid='cash_registers'::regclass AND c.relname=:name'''), {'name':INDEX}).one_or_none()
        assert row and all(row[:3]) and row[4], 'Missing or invalid partial unique index'
        print('Index:', row[3])


def op(db,f,amount='0'):
    return CashRegisterService(db).open_cash_register(f.rid,f.cashier,D(amount)).id


def shut(db,f,amount='0'):
    return CashRegisterService(db).close_cash_register(f.rid,f.cashier,CashRegisterClose(counted_cash=D(amount)))


def move(db,f,amount='10',kind=IN,reason=' Prueba de caja '):
    return CashMovementService(db).create_cash_movement(f.rid,f.cashier,
        CashMovementCreate(type=kind,amount=D(amount),reason=reason)).id


def remove(db,f,mid):
    return CashMovementService(db).delete_cash_movement(f.rid,mid)


def registers(f):
    return run(lambda db:[(r.id,r.is_open) for r in db.query(CashRegister).filter(CashRegister.restaurant_id==f.rid).order_by(CashRegister.id)])


def snapshot(cid):
    return run(lambda db:{k:getattr(db.get(CashRegister,cid),k) for k in (
        'is_open','opening_amount','closing_amount','expected_cash','counted_cash','difference','total_sales','payments_snapshot')})


def movements(cid):
    return run(lambda db:[(m.id,m.type,m.amount,m.reason) for m in db.query(CashMovement).filter(CashMovement.cash_register_id==cid).order_by(CashMovement.id)])


def lifecycle(db,f,exclusive=True):
    acquire_cash_register_lifecycle_lock(db,f.rid,exclusive=exclusive)


def cashlock(db,f,cid):
    CashRegisterService(db).get_cash_register_for_update(f.rid,cid)


def pydantic_reject(cls, **kwargs):
    try: cls(**kwargs)
    except ValidationError: return
    raise AssertionError(f'{cls.__name__} accepted invalid input {kwargs!r}')


def opening(f):
    cid=run(lambda db:op(db,f,'123.45'))
    assert registers(f)==[(cid,True)] and snapshot(cid)['opening_amount']==D('123.45')
    r=run(lambda db:CashRegisterService(db).get_current_cash_register(f.rid))
    assert r.transactions_count==r.orders_count==0 and r.total_sales==0


def duplicate_open(f):
    cid=run(lambda db:op(db,f)); expect_error(lambda db:op(db,f),ErrorCode.CASH_REGISTER_ALREADY_OPEN)
    assert registers(f)==[(cid,True)]


def reopen(f):
    a=run(lambda db:op(db,f)); run(lambda db:shut(db,f)); b=run(lambda db:op(db,f))
    assert a!=b and registers(f)==[(a,False),(b,True)]


def direct_duplicate(f):
    cid=run(lambda db:op(db,f))
    try:
        with session() as db:
            db.add(CashRegister(restaurant_id=f.rid,opened_by_id=f.cashier,opening_amount=D(0),is_open=True)); db.flush()
    except IntegrityError as exc:
        assert exc.orig.pgcode=='23505' and exc.orig.diag.constraint_name==INDEX
    else: raise AssertionError('Expected index violation')
    assert registers(f)==[(cid,True)]


def concurrent_open(f):
    cid,_=compete(f,lambda db:lifecycle(db,f),lambda db:op(db,f),lambda db:op(db,f),expected_error=ErrorCode.CASH_REGISTER_ALREADY_OPEN)
    assert registers(f)==[(cid,True)]


def independent_restaurants(f):
    other=create_fixture()
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            with session() as holder:
                lifecycle(holder,f)
                cid=pool.submit(lambda:run(lambda db:op(db,other))).result(timeout=5)
                assert registers(other)==[(cid,True)] and not registers(f)
        assert run(lambda db:op(db,f))!=cid
    finally: cleanup(other)


def invalid_payment(f,value):
    cid=run(lambda db:op(db,f)); oid,_=seed(f); before=events(f)
    data=dict(method=PaymentMethod.CASH,amount=D(value))
    pydantic_reject(PaymentCreate,**data)
    def call(db):
        svc=OrderService(db); return svc.add_payment(svc.get_order(oid,f.rid),PaymentCreate.model_construct(**data))
    expect_error(call,ErrorCode.INVALID_OPERATION)
    assert state(f,oid).total_paid==0 and events(f)==before and snapshot(cid)['is_open']


def invalid_open(f):
    for value in ('-1','0.001','100000000','NaN','Infinity'):
        pydantic_reject(CashRegisterOpen,opening_amount=D(value))
        expect_error(lambda db:op(db,f,value),ErrorCode.INVALID_OPERATION)
    assert not registers(f)


def zero_open(f):
    cid=run(lambda db:op(db,f,'0')); assert snapshot(cid)['opening_amount']==0


def invalid_count(f):
    cid=run(lambda db:op(db,f))
    for value in ('-1','0.001','100000000','NaN','Infinity'):
        pydantic_reject(CashRegisterClose,counted_cash=D(value))
        expect_error(lambda db:CashRegisterService(db).close_cash_register(f.rid,f.cashier,
            CashRegisterClose.model_construct(counted_cash=D(value))),ErrorCode.CASH_REGISTER_INVALID_COUNT)
    assert snapshot(cid)['is_open']


def invalid_move(f):
    cid=run(lambda db:op(db,f)); before=events(f)
    for value in ('0','-1','0.001','100000000','NaN','Infinity'):
        data=dict(type=IN,amount=D(value),reason='test')
        pydantic_reject(CashMovementCreate,**data)
        expect_error(lambda db:CashMovementService(db).create_cash_movement(f.rid,f.cashier,
            CashMovementCreate.model_construct(**data)),ErrorCode.INVALID_OPERATION)
    expect_error(lambda db:CashMovementService(db).create_cash_movement(f.rid,f.cashier,
        CashMovementCreate.model_construct(type='bad',amount=D(1),reason='test')),ErrorCode.INVALID_OPERATION)
    assert not movements(cid) and events(f)==before


def invalid_reason(f,reason):
    cid=run(lambda db:op(db,f)); before=events(f)
    if len(reason)==0 or len(reason)>255:
        pydantic_reject(CashMovementCreate,type=IN,amount=D(1),reason=reason)
    expect_error(lambda db:CashMovementService(db).create_cash_movement(f.rid,f.cashier,
        CashMovementCreate.model_construct(type=IN,amount=D(1),reason=reason)),ErrorCode.INVALID_OPERATION)
    assert not movements(cid) and events(f)==before


def create_movement(f,kind):
    cid=run(lambda db:op(db,f,'100')); mid=run(lambda db:move(db,f,'12.34',kind))
    assert movements(cid)==[(mid,kind,D('12.34'),'Prueba de caja')]
    dashboard=run(lambda db:CashRegisterService(db).get_dashboard(f.rid))
    assert dashboard.expected_cash==D('100')+(D('12.34') if kind==IN else -D('12.34'))
    assert any(e[3].get('movement',{}).get('id')==mid for e in events(f))


def delete_valid(f):
    cid=run(lambda db:op(db,f)); mid=run(lambda db:move(db,f)); run(lambda db:remove(db,f,mid))
    assert not movements(cid)
    assert any(e[3].get('movement_id')==mid for e in events(f))


def delete_historical(f):
    cid=run(lambda db:op(db,f)); mid=run(lambda db:move(db,f)); run(lambda db:shut(db,f,'10')); run(lambda db:op(db,f))
    before=events(f); old=snapshot(cid)
    expect_error(lambda db:remove(db,f,mid),ErrorCode.CASH_REGISTER_NOT_OPEN)
    assert movements(cid)[0][0]==mid and snapshot(cid)==old and events(f)==before


def isolation(f):
    other=create_fixture()
    try:
        cid=run(lambda db:op(db,f)); mid=run(lambda db:move(db,f)); run(lambda db:op(db,other))
        expect_error(lambda db:remove(db,other,mid),ErrorCode.CASH_MOVEMENT_NOT_FOUND)
        assert movements(cid)[0][0]==mid
    finally: cleanup(other)


def order_first(f):
    cid=run(lambda db:op(db,f))
    oid,_=compete(f,lambda db:lifecycle(db,f,False),lambda db:add(db,f),lambda db:shut(db,f),expected_error=ErrorCode.CASH_REGISTER_PENDING_ORDERS)
    assert active(f)==[oid] and snapshot(cid)['is_open']


def close_first_order(f):
    cid=run(lambda db:op(db,f))
    _,oid=compete(f,lambda db:lifecycle(db,f),lambda db:shut(db,f),lambda db:add(db,f))
    assert active(f)==[oid] and not snapshot(cid)['is_open']


def move_first(f):
    cid=run(lambda db:op(db,f,'100'))
    mid,r=compete(f,lambda db:cashlock(db,f,cid),lambda db:move(db,f),lambda db:shut(db,f,'110'))
    assert movements(cid)[0][0]==mid and r.expected_cash==110 and snapshot(cid)['difference']==0


def close_first_move(f):
    cid=run(lambda db:op(db,f,'100'))
    def lock(db): lifecycle(db,f); cashlock(db,f,cid)
    compete(f,lock,lambda db:shut(db,f,'100'),lambda db:move(db,f),expected_error=ErrorCode.CASH_REGISTER_NOT_OPEN)
    assert not movements(cid) and snapshot(cid)['expected_cash']==100


def delete_first(f):
    cid=run(lambda db:op(db,f,'100')); mid=run(lambda db:move(db,f))
    _,r=compete(f,lambda db:cashlock(db,f,cid),lambda db:remove(db,f,mid),lambda db:shut(db,f,'100'))
    assert not movements(cid) and r.expected_cash==100 and snapshot(cid)['difference']==0


def close_first_delete(f):
    cid=run(lambda db:op(db,f,'100')); mid=run(lambda db:move(db,f))
    def lock(db): lifecycle(db,f); cashlock(db,f,cid)
    compete(f,lock,lambda db:shut(db,f,'110'),lambda db:remove(db,f,mid),expected_error=ErrorCode.CASH_REGISTER_NOT_OPEN)
    assert movements(cid)[0][0]==mid and snapshot(cid)['expected_cash']==110


def pay_vs_close(f):
    cid=run(lambda db:op(db,f)); oid,iid=seed(f); deliver(f,oid,iid)
    compete(f,lambda db:cashlock(db,f,cid),lambda db:pay(db,f,oid,'100'),lambda db:shut(db,f,'100'),expected_error=ErrorCode.CASH_REGISTER_PENDING_ORDERS)
    assert state(f,oid).total_paid==100 and snapshot(cid)['is_open']
    run(lambda db:close(db,f,oid)); run(lambda db:shut(db,f,'100'))
    assert snapshot(cid)['total_sales']==100 and snapshot(cid)['difference']==0


def rollback_lock(f):
    def rollback(db): db.rollback()
    _,cid=compete(f,lambda db:lifecycle(db,f),rollback,lambda db:op(db,f))
    assert registers(f)==[(cid,True)]


def shared_compatible(f):
    table2=new_table(f)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with session() as db:
            lifecycle(db,f,False)
            oid=pool.submit(lambda:run(lambda d:add(d,f,table2))).result(timeout=5)
            assert active(f,table2)==[oid]
            first=add(db,f)
    assert first!=oid and active(f)==[first]


def sale(db,f,oid,method,amount):
    s=OrderService(db); return s.add_payment(s.get_order(oid,f.rid),PaymentCreate(method=method,amount=D(amount))).id


def financial_fixture(f):
    cid=run(lambda db:op(db,f,'1000')); oid,iid=seed(f,qty=3); deliver(f,oid,iid)
    for method,amount in [(PaymentMethod.CASH,'125.25'),(PaymentMethod.CARD,'100'),(PaymentMethod.TRANSFER,'74.75')]:
        run(lambda db:sale(db,f,oid,method,amount))
    run(lambda db:close(db,f,oid)); run(lambda db:move(db,f,'50.50')); run(lambda db:move(db,f,'20.25',OUT))
    return cid


def financial_result(f,kind):
    cid=financial_fixture(f)
    counted={'expected':'1155.50','methods':'1155.50','short':'1150.50','over':'1160.50','snapshot':'1155.50'}[kind]
    r=run(lambda db:shut(db,f,counted)); s=snapshot(cid)
    assert r.total_sales==300 and r.expected_cash==D('1155.50') and r.closing_amount==D('1330.25')
    assert r.orders_count==1 and r.transactions_count==3 and r.average_ticket==300
    assert r.cash_in==D('50.50') and r.cash_out==D('20.25')
    assert r.difference==D(counted)-D('1155.50') and s['difference']==r.difference
    assert not s['is_open'] and s['total_sales']==r.total_sales and s['closing_amount']==r.closing_amount and s['expected_cash']==r.expected_cash
    expected={m.value:D(0) for m in PaymentMethod}; expected.update(CASH=D('125.25'),CARD=D('100'),TRANSFER=D('74.75'))
    assert r.by_method==expected
    assert {k:D(str(v)) for k,v in s['payments_snapshot'].items()}==expected


def storage_limit(f):
    cid=run(lambda db:op(db,f,'99999999.99')); run(lambda db:move(db,f,'0.01'))
    before=snapshot(cid)
    expect_error(lambda db:shut(db,f,'99999999.99'),ErrorCode.INVALID_OPERATION)
    assert snapshot(cid)==before and before['is_open']
    # recover by removing the movement; then close at the exact storage boundary
    run(lambda db:remove(db,f,movements(cid)[0][0])); r=run(lambda db:shut(db,f,'99999999.99'))
    assert r.expected_cash==D('99999999.99') and not snapshot(cid)['is_open']


def response_rollback(f):
    cid=run(lambda db:op(db,f,'100')); before=snapshot(cid)
    class InjectedFailure(Exception): pass
    try:
        with patch('app.domain.cash_register.cash_register_service.CashRegisterCloseOut',side_effect=InjectedFailure('intentional')):
            run(lambda db:shut(db,f,'100'))
    except InjectedFailure: pass
    else: raise AssertionError('Expected response construction failure')
    assert snapshot(cid)==before and before['is_open']
    run(lambda db:shut(db,f,'100')); assert not snapshot(cid)['is_open']

def create_draft(f):
    with session() as db:
        oid = direct(
            db,
            f,
            OrderStatus.DRAFT,
        )
        db.commit()
        return oid

def add_to_draft(db, f, oid):
    service = OrderService(db)
    order = service.get_order(oid, f.rid,)
    return service.add_item(
        order,
        OrderItemCreate(
            product_id=f.product,
            quantity=1,
        ),
    )

def draft_before_cash_close(f):
    cid = run(
        lambda db: op(db, f)
    )
    oid = create_draft(f)
    assert (state(f, oid).status == OrderStatus.DRAFT)
    compete(
        f,
        lambda db: lifecycle(db, f, False),
        lambda db: add_to_draft(db, f, oid),
        lambda db: shut(db, f),
        expected_error=(
            ErrorCode.CASH_REGISTER_PENDING_ORDERS
        ),
    )
    assert (state(f, oid).status == OrderStatus.OPEN)
    assert len(state(f, oid).items) == 1
    assert snapshot(cid)["is_open"]

def cash_close_before_draft(f):
    cid = run(
        lambda db: op(db, f)
    )
    oid = create_draft(f)
    assert (
        state(f, oid).status
        == OrderStatus.DRAFT
    )
    compete(
        f,
        lambda db: lifecycle(db, f),
        lambda db: shut(db, f),
        lambda db: add_to_draft(db, f, oid),
    )
    assert not snapshot(cid)["is_open"]
    assert (
        state(f, oid).status
        == OrderStatus.OPEN
    )
    assert len(state(f, oid).items) == 1

CASES=[('Apertura válida',opening),('Segunda apertura',duplicate_open),('Reapertura',reopen),('Índice directo',direct_duplicate),('Apertura concurrente',concurrent_open),('Restaurantes independientes',independent_restaurants),
 ('Pago cero',lambda f:invalid_payment(f,'0')),('Pago negativo',lambda f:invalid_payment(f,'-1')),('Pago precisión',lambda f:invalid_payment(f,'0.001')),('Pago rango',lambda f:invalid_payment(f,'100000000')),('Pago no finito',lambda f:invalid_payment(f,'NaN')),
 ('Apertura inválida',invalid_open),('Apertura cero',zero_open),('Conteo inválido',invalid_count),('Movimiento inválido',invalid_move),('Motivo vacío',lambda f:invalid_reason(f,'   ')),('Motivo largo',lambda f:invalid_reason(f,'x'*256)),
 ('Ingreso',lambda f:create_movement(f,IN)),('Retiro',lambda f:create_movement(f,OUT)),('Eliminar movimiento',delete_valid),('Movimiento histórico',delete_historical),('Aislamiento',isolation),
 ('Orden antes de cierre',order_first),('Cierre antes de orden',close_first_order),('Movimiento antes de cierre',move_first),('Cierre antes de movimiento',close_first_move),('Eliminar antes de cierre',delete_first),('Cierre antes de eliminar',close_first_delete),('Pago contra cierre',pay_vs_close),('Rollback advisory',rollback_lock),('Shared compatibles',shared_compatible),
 ('Efectivo esperado',lambda f:financial_result(f,'expected')),('Métodos',lambda f:financial_result(f,'methods')),('Faltante',lambda f:financial_result(f,'short')),('Sobrante',lambda f:financial_result(f,'over')),('Snapshot',lambda f:financial_result(f,'snapshot')),('Límite almacenamiento',storage_limit),('Rollback respuesta',response_rollback),
 ("Activar borrador antes de cierre", draft_before_cash_close,),
 ("Cierre antes de activar borrador", cash_close_before_draft,),]

def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('--repeat',type=int,default=1); args=p.parse_args()
    if not __debug__ or not 1<=args.repeat<=20: p.error('Assertions required; repeat 1..20')
    empty(); verify_index(); passed=failed=0
    for n in range(args.repeat):
        print(f'\nMARCHA D1.1-C — ejecución {n+1}/{args.repeat}')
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
