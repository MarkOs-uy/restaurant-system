
"""
MARCHA D1.2-A — Pruebas de integridad de OrderDispatch.

Ejecutar exclusivamente sobre restaurant_test.
Requiere test_order_consistency.py.
"""

import argparse
import traceback

from types import SimpleNamespace
from uuid import uuid4

from sqlalchemy import select, func, delete
from sqlalchemy.exc import IntegrityError

from app.models.order_dispatch import OrderDispatch
from app.models.order import Order, OrderStatus
from app.models.order_item import OrderItem, OrderItemStatus
from app.models.restaurant import Restaurant
from app.models.table import Table

from test_order_consistency import (
    D,
    session,
    create_fixture,
    cleanup as cleanup_base,
    ensure_empty,
)


# =======================================================
# Seguridad y limpieza
# =======================================================

def empty():

    ensure_empty()

    with session() as db:

        count = db.scalar(
            select(func.count())
            .select_from(OrderDispatch)
        )

        assert count == 0, (
            "order_dispatches is not empty"
        )


def cleanup(f):

    with session() as db:

        restaurant = db.get(
            Restaurant,
            f.rid,
        )

        assert restaurant is not None

        assert restaurant.name == f.name

        assert restaurant.name.startswith(
            "TEST_ORDER_CONSISTENCY_"
        )

        db.execute(
            delete(OrderItem).where(
                OrderItem.restaurant_id == f.rid
            )
        )

        db.execute(
            delete(OrderDispatch).where(
                OrderDispatch.restaurant_id == f.rid
            )
        )

        db.commit()

    cleanup_base(f)


# =======================================================
# Preparación de datos
# =======================================================

def make_order(db, f, table_id=None):

    order = Order(
        restaurant_id=f.rid,
        table_id=table_id or f.table,
        status=OrderStatus.OPEN,
    )

    db.add(order)

    db.flush()

    return order.id


def prepare_context(db, f, other):

    table = Table(
        restaurant_id=f.rid,
        number=2,
    )

    db.add(table)
    db.flush()

    oid = make_order(db, f)

    oid2 = make_order(
        db,
        f,
        table_id=table.id,
    )

    other_oid = make_order(
        db,
        other,
    )

    item = OrderItem(
        restaurant_id=f.rid,
        order_id=oid,
        product_id=f.product,
        quantity=1,
        unit_price=D("100.00"),
        status=OrderItemStatus.PENDING,
    )

    db.add(item)
    db.flush()

    return SimpleNamespace(
        f=f,
        other=other,
        oid=oid,
        oid2=oid2,
        other_oid=other_oid,
        iid=item.id,
    )


def make_dispatch(db, c, **overrides):

    data = {
        "restaurant_id": c.f.rid,
        "order_id": c.oid,
        "operation_id": uuid4(),
        "sent_by_id": c.f.waiter,
    }

    data.update(overrides)

    dispatch = OrderDispatch(**data)

    db.add(dispatch)

    db.flush()

    return dispatch


def apply_snapshot(db, c, **overrides):

    dispatch = make_dispatch(db, c)

    item = db.get(
        OrderItem,
        c.iid,
    )

    data = {
        "dispatch_id": dispatch.id,
        "production_station_id": c.f.station,
        "product_name_snapshot": "Milanesa",
        "screen_enabled_snapshot": True,
        "printer_enabled_snapshot": False,
        "status": OrderItemStatus.SENT,
    }

    data.update(overrides)

    for field, value in data.items():
        setattr(item, field, value)

    db.flush()

    return item


# =======================================================
# Verificar una violación real de PostgreSQL
# =======================================================

def expect_violation(
    db,
    operation,
    constraint,
    pgcode,
):

    try:

        with db.begin_nested():

            operation()

    except IntegrityError as exc:

        assert exc.orig.pgcode == pgcode, (
            exc.orig.pgcode,
            pgcode,
        )

        assert (
            exc.orig.diag.constraint_name
            == constraint
        ), (
            exc.orig.diag.constraint_name,
            constraint,
        )

    else:

        raise AssertionError(
            f"Expected violation: {constraint}"
        )


# =======================================================
# Pruebas de OrderDispatch
# =======================================================

def valid_dispatch(db, c):

    dispatch = make_dispatch(db, c)

    assert dispatch.id > 0
    assert dispatch.restaurant_id == c.f.rid
    assert dispatch.order_id == c.oid
    assert dispatch.sent_by_id == c.f.waiter
    assert dispatch.sent_at is not None
    assert dispatch.sent_at.utcoffset() is not None


def persisted_uuid(db, c):

    operation_id = uuid4()

    dispatch = make_dispatch(
        db,
        c,
        operation_id=operation_id,
    )

    dispatch_id = dispatch.id

    db.commit()

    # Una sesión independiente debe observar
    # el despacho ya confirmado.

    with session() as reader:

        recovered = reader.get(
            OrderDispatch,
            dispatch_id,
        )

        assert recovered is not None

        assert (
            recovered.operation_id
            == operation_id
        )

        assert recovered.order_id == c.oid


def second_dispatch(db, c):

    first = make_dispatch(db, c)

    second = make_dispatch(db, c)

    assert first.id != second.id

    assert (
        first.operation_id
        != second.operation_id
    )

    assert first.order_id == second.order_id


def duplicate_operation(db, c, another_order=False):

    operation_id = uuid4()

    make_dispatch(
        db,
        c,
        operation_id=operation_id,
    )

    expect_violation(
        db,
        lambda: make_dispatch(
            db,
            c,
            operation_id=operation_id,
            order_id=(
                c.oid2 if another_order
                else c.oid
            ),
        ),
        "uq_order_dispatch_operation",
        "23505",
    )


def independent_operation(db, c):

    operation_id = uuid4()

    first = make_dispatch(
        db,
        c,
        operation_id=operation_id,
    )

    second = make_dispatch(
        db,
        c,
        restaurant_id=c.other.rid,
        order_id=c.other_oid,
        sent_by_id=c.other.waiter,
        operation_id=operation_id,
    )

    assert first.id != second.id

    assert (
        first.operation_id
        == second.operation_id
    )


def foreign_order(db, c):

    expect_violation(
        db,
        lambda: make_dispatch(
            db,
            c,
            order_id=c.other_oid,
        ),
        "fk_order_dispatch_order_per_restaurant",
        "23503",
    )


def foreign_user(db, c):

    expect_violation(
        db,
        lambda: make_dispatch(
            db,
            c,
            sent_by_id=c.other.waiter,
        ),
        "fk_order_dispatch_user_per_restaurant",
        "23503",
    )


# =======================================================
# Pruebas de vinculación histórica
# =======================================================

def valid_item_dispatch(db, c):

    item = apply_snapshot(db, c)

    dispatch = db.get(
        OrderDispatch,
        item.dispatch_id,
    )

    assert dispatch is not None

    assert dispatch.order_id == item.order_id

    assert (
        dispatch.restaurant_id
        == item.restaurant_id
    )

    assert item.production_station_id == c.f.station

    assert item.product_name_snapshot == "Milanesa"


def wrong_order_dispatch(db, c):

    other_dispatch = make_dispatch(
        db,
        c,
        order_id=c.oid2,
    )

    expect_violation(
        db,
        lambda: apply_snapshot(
            db,
            c,
            dispatch_id=other_dispatch.id,
        ),
        "fk_order_item_dispatch_per_order",
        "23503",
    )


def foreign_restaurant_dispatch(db, c):

    other_dispatch = make_dispatch(
        db,
        c,
        restaurant_id=c.other.rid,
        order_id=c.other_oid,
        sent_by_id=c.other.waiter,
    )

    expect_violation(
        db,
        lambda: apply_snapshot(
            db,
            c,
            dispatch_id=other_dispatch.id,
        ),
        "fk_order_item_dispatch_per_order",
        "23503",
    )


def foreign_station(db, c):

    expect_violation(
        db,
        lambda: apply_snapshot(
            db,
            c,
            production_station_id=c.other.station,
        ),
        "fk_order_item_station_per_restaurant",
        "23503",
    )


def incomplete_snapshot(db, c):

    for field in (
        "dispatch_id",
        "production_station_id",
        "product_name_snapshot",
        "screen_enabled_snapshot",
        "printer_enabled_snapshot",
    ):

        overrides = {
            "screen_enabled_snapshot": True,
            "printer_enabled_snapshot": True,
        }

        overrides[field] = None

        expect_violation(
            db,
            lambda overrides=overrides: apply_snapshot(
                db,
                c,
                **overrides,
            ),
            "ck_order_item_dispatch_snapshot",
            "23514",
        )


def empty_product_name(db, c):

    for name in ("", "   "):

        expect_violation(
            db,
            lambda name=name: apply_snapshot(
                db,
                c,
                product_name_snapshot=name,
            ),
            "ck_order_item_snapshot_product_name",
            "23514",
        )


def pending_dispatched(db, c):

    expect_violation(
        db,
        lambda: apply_snapshot(
            db,
            c,
            status=OrderItemStatus.PENDING,
        ),
        "ck_order_item_dispatched_status",
        "23514",
    )


# =======================================================
# Modalidades de producción
# =======================================================

def production_mode(db, c, screen, printer):

    item = apply_snapshot(
        db,
        c,
        screen_enabled_snapshot=screen,
        printer_enabled_snapshot=printer,
    )

    assert item.screen_enabled_snapshot is screen

    assert item.printer_enabled_snapshot is printer

    assert item.dispatch_id is not None


def missing_channel(db, c):

    expect_violation(
        db,
        lambda: apply_snapshot(
            db,
            c,
            screen_enabled_snapshot=False,
            printer_enabled_snapshot=False,
        ),
        "ck_order_item_dispatch_channel",
        "23514",
    )


def legacy_item(db, c):

    item = db.get(
        OrderItem,
        c.iid,
    )

    item.status = OrderItemStatus.SENT

    db.flush()

    assert item.dispatch_id is None

    assert item.production_station_id is None

    assert item.product_name_snapshot is None

    assert item.screen_enabled_snapshot is None

    assert item.printer_enabled_snapshot is None


# =======================================================
# Rollback transaccional
# =======================================================

def dispatch_rollback(db, c):

    # Confirmar la situación inicial:
    # existe la orden, pero no el despacho.

    db.commit()

    operation_id = uuid4()

    dispatch = make_dispatch(
        db,
        c,
        operation_id=operation_id,
    )

    item = db.get(
        OrderItem,
        c.iid,
    )

    item.dispatch_id = dispatch.id
    item.production_station_id = c.f.station
    item.product_name_snapshot = "Milanesa"
    item.screen_enabled_snapshot = True
    item.printer_enabled_snapshot = False
    item.status = OrderItemStatus.SENT

    db.flush()

    db.rollback()

    with session() as reader:

        recovered = reader.scalar(
            select(OrderDispatch)
            .where(
                OrderDispatch.restaurant_id
                == c.f.rid,
                OrderDispatch.operation_id
                == operation_id,
            )
        )

        assert recovered is None

        recovered_item = reader.get(
            OrderItem,
            c.iid,
        )

        assert recovered_item is not None

        assert (
            recovered_item.status
            == OrderItemStatus.PENDING
        )

        assert recovered_item.dispatch_id is None

        assert recovered_item.production_station_id is None

        assert recovered_item.product_name_snapshot is None

        assert recovered_item.screen_enabled_snapshot is None

        assert recovered_item.printer_enabled_snapshot is None


# =======================================================
# Casos de prueba
# =======================================================

CASES = (

    ("Despacho válido", valid_dispatch),

    ("UUID persistido", persisted_uuid),

    ("Segundo despacho", second_dispatch),

    (
        "UUID duplicado en misma orden",
        duplicate_operation,
    ),

    (
        "UUID duplicado en otra orden",
        lambda db, c: duplicate_operation(
            db, c, True
        ),
    ),

    (
        "UUID independiente por restaurante",
        independent_operation,
    ),

    ("Orden ajena", foreign_order),

    ("Usuario ajeno", foreign_user),

    ("Vinculación válida de item", valid_item_dispatch),

    ("Despacho de otra orden", wrong_order_dispatch),

    (
        "Despacho de otro restaurante",
        foreign_restaurant_dispatch,
    ),

    ("Estación ajena", foreign_station),

    ("Instantánea incompleta", incomplete_snapshot),

    ("Nombre histórico vacío", empty_product_name),

    ("Item pendiente despachado", pending_dispatched),

    (
        "Modalidad digital",
        lambda db, c: production_mode(
            db, c, True, False
        ),
    ),

    (
        "Modalidad tradicional",
        lambda db, c: production_mode(
            db, c, False, True
        ),
    ),

    (
        "Modalidad híbrida",
        lambda db, c: production_mode(
            db, c, True, True
        ),
    ),

    ("Sin canal de producción", missing_channel),

    ("Item histórico sin despacho", legacy_item),

    ("Rollback de despacho e item", dispatch_rollback),

)


# =======================================================
# Ejecutor
# =======================================================

def main():

    parser = argparse.ArgumentParser(
        description=__doc__,
    )

    parser.add_argument(
        "--repeat",
        type=int,
        default=1,
    )

    args = parser.parse_args()

    if not __debug__ or not 1 <= args.repeat <= 20:

        parser.error(
            "Assertions required; repeat 1..20"
        )

    empty()

    passed = 0
    failed = 0

    for n in range(args.repeat):

        print(
            f"\nMARCHA D1.2-A — "
            f"ejecución {n + 1}/{args.repeat}"
        )

        for name, case in CASES:

            empty()

            f = None
            other = None

            try:

                f = create_fixture()

                other = create_fixture()

                with session() as db:

                    context = prepare_context(
                        db,
                        f,
                        other,
                    )

                    case(db, context)

            except Exception:

                failed += 1

                print(
                    f"[FAIL] {name}",
                    flush=True,
                )

                traceback.print_exc()

            else:

                passed += 1

                print(
                    f"[OK] {name}",
                    flush=True,
                )

            finally:

                if f is not None:
                    cleanup(f)

                if other is not None:
                    cleanup(other)

                empty()

    print("\nLIMPIEZA FINAL COMPLETADA")

    print("=" * 65)

    print("RESULTADO DE LAS PRUEBAS DE ORDER DISPATCH")

    print("=" * 65)

    print(f"Total:     {passed + failed}")

    print(f"Exitosas:  {passed}")

    print(f"Fallidas:  {failed}")

    print("=" * 65)

    return 0 if failed == 0 else 1


if __name__ == "__main__":

    raise SystemExit(main())
