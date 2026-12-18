
"""
MARCHA D1.2-C1 — Preparación e idempotencia.

Ejecutar exclusivamente sobre restaurant_test.
Mantener detenidos todos los trabajadores.
"""

import argparse
import traceback

from uuid import uuid4

from sqlalchemy import select, func

from app.domain.errors.error_codes import ErrorCode

from app.domain.order.order_service import OrderService

from app.domain.order.order_dispatch_service import (
    OrderDispatchService,
)

from app.models.order import Order, OrderStatus

from app.models.order_item import OrderItemStatus

from app.models.order_dispatch import OrderDispatch

from app.models.user import User

from test_order_consistency import (
    session,
    run,
    create_fixture,
    seed,
    add,
    state,
    expect_error,
)

from test_active_order_consistency import (
    compete,
    new_table,
    add as add_to_table,
)

from test_order_dispatch_model import (
    empty,
    cleanup,
)


CONFLICT = (
    ErrorCode.ORDER_DISPATCH_IDEMPOTENCY_CONFLICT
)


# =======================================================
# Funciones auxiliares
# =======================================================

def prepare(
    db,
    f,
    oid,
    operation_id,
    actor_id=None,
):

    return OrderDispatchService(db)._prepare_dispatch(
        restaurant_id=f.rid,
        order_id=oid,
        actor_id=(
            f.waiter
            if actor_id is None
            else actor_id
        ),
        operation_id=operation_id,
    )


def dispatch_count(f):

    with session() as db:

        return db.scalar(
            select(func.count())
            .select_from(OrderDispatch)
            .where(
                OrderDispatch.restaurant_id
                == f.rid
            )
        )


def second_order(f):

    table_id = new_table(f)

    return run(
        lambda db: add_to_table(
            db,
            f,
            table_id,
        )
    )


def finish_fixture_dispatch(
    db,
    f,
    oid,
    operation_id,
):

    """
    Exclusivamente para preparar datos de pruebas.

    Simula la persistencia de un despacho digital.
    No representa el futuro servicio de integración.
    """

    service = OrderDispatchService(db)

    prepared = prepare(
        db,
        f,
        oid,
        operation_id,
    )

    assert not prepared.is_replay

    dispatch = service._register_dispatch(
        prepared
    )

    for item in prepared.pending_items:

        item.status = OrderItemStatus.SENT

        item.dispatch_id = dispatch.id

        item.production_station_id = f.station

        item.product_name_snapshot = (
            item.product.name
        )

        item.screen_enabled_snapshot = True

        item.printer_enabled_snapshot = False

    service.orders._recalculate_status(
        prepared.order
    )

    dispatch_id = dispatch.id

    db.commit()

    return dispatch_id


def replay(
    db,
    f,
    oid,
    operation_id,
):

    prepared = prepare(
        db,
        f,
        oid,
        operation_id,
    )

    assert prepared.is_replay

    assert prepared.pending_items == ()

    return prepared.existing_dispatch.id


# =======================================================
# Preparación de operaciones
# =======================================================

def new_dispatch(f, other):

    oid, iid = seed(f)

    operation_id = uuid4()

    with session() as db:

        prepared = prepare(
            db,
            f,
            oid,
            operation_id,
        )

        assert not prepared.is_replay

        assert prepared.actor.id == f.waiter

        assert prepared.order.id == oid

        assert prepared.operation_id == operation_id

        assert [
            item.id
            for item in prepared.pending_items
        ] == [iid]

    # Preparar una operación no debe registrar un despacho.

    assert dispatch_count(f) == 0


def register_rollback(f, other):

    oid, iid = seed(f)

    operation_id = uuid4()

    with session() as db:

        service = OrderDispatchService(db)

        prepared = prepare(
            db,
            f,
            oid,
            operation_id,
        )

        dispatch = service._register_dispatch(
            prepared
        )

        assert dispatch.id > 0

        db.rollback()

    assert dispatch_count(f) == 0

    assert state(f, oid).items[0].status == (
        OrderItemStatus.PENDING
    )


# =======================================================
# Idempotencia
# =======================================================

def identical_replay(f, other):

    oid, iid = seed(f)

    operation_id = uuid4()

    did = run(
        lambda db: finish_fixture_dispatch(
            db,
            f,
            oid,
            operation_id,
        )
    )

    recovered = run(
        lambda db: replay(
            db,
            f,
            oid,
            operation_id,
        )
    )

    assert recovered == did

    assert dispatch_count(f) == 1


def replay_with_new_items(f, other):

    oid, iid = seed(f)

    operation_id = uuid4()

    did = run(
        lambda db: finish_fixture_dispatch(
            db,
            f,
            oid,
            operation_id,
        )
    )

    run(
        lambda db: add(
            db,
            f,
            oid,
            product=f.product2,
        )
    )

    recovered = run(
        lambda db: replay(
            db,
            f,
            oid,
            operation_id,
        )
    )

    assert recovered == did

    pending = [
        item
        for item in state(f, oid).items

        if item.status == OrderItemStatus.PENDING
    ]

    assert len(pending) == 1

    assert dispatch_count(f) == 1


def uuid_other_order(f, other):

    oid, _ = seed(f)

    oid2 = second_order(f)

    operation_id = uuid4()

    run(
        lambda db: finish_fixture_dispatch(
            db,
            f,
            oid,
            operation_id,
        )
    )

    expect_error(
        lambda db: prepare(
            db,
            f,
            oid2,
            operation_id,
        ),
        CONFLICT,
    )

    assert dispatch_count(f) == 1


def uuid_other_actor(f, other):

    oid, _ = seed(f)

    operation_id = uuid4()

    run(
        lambda db: finish_fixture_dispatch(
            db,
            f,
            oid,
            operation_id,
        )
    )

    expect_error(
        lambda db: prepare(
            db,
            f,
            oid,
            operation_id,
            actor_id=f.admin,
        ),
        CONFLICT,
    )

    assert dispatch_count(f) == 1


def uuid_independent_restaurants(f, other):

    oid, _ = seed(f)

    other_oid, _ = seed(other)

    operation_id = uuid4()

    did = run(
        lambda db: finish_fixture_dispatch(
            db,
            f,
            oid,
            operation_id,
        )
    )

    other_did = run(
        lambda db: finish_fixture_dispatch(
            db,
            other,
            other_oid,
            operation_id,
        )
    )

    assert did != other_did

    assert dispatch_count(f) == 1

    assert dispatch_count(other) == 1


# =======================================================
# Autorización
# =======================================================

def foreign_actor(f, other):

    oid, _ = seed(f)

    expect_error(
        lambda db: prepare(
            db,
            f,
            oid,
            uuid4(),
            actor_id=other.waiter,
        ),
        ErrorCode.USER_NOT_FOUND,
    )

    assert dispatch_count(f) == 0


def forbidden_actor(f, other):

    oid, _ = seed(f)

    for actor_id in (
        f.kitchen,
        f.cashier,
    ):

        expect_error(
            lambda db: prepare(
                db,
                f,
                oid,
                uuid4(),
                actor_id=actor_id,
            ),
            ErrorCode.PERMISSION_DENIED,
        )

    assert dispatch_count(f) == 0


def inactive_actor(f, other):

    oid, _ = seed(f)

    with session() as db:

        actor = db.get(User, f.waiter)

        actor.active = False

        db.commit()

    expect_error(
        lambda db: prepare(
            db,
            f,
            oid,
            uuid4(),
        ),
        ErrorCode.USER_INACTIVE,
    )

    assert dispatch_count(f) == 0


def foreign_order(f, other):

    oid, _ = seed(other)

    expect_error(
        lambda db: prepare(
            db,
            f,
            oid,
            uuid4(),
        ),
        ErrorCode.ORDER_NOT_FOUND,
    )


# =======================================================
# Estados de las órdenes
# =======================================================

def closed_order_replay(f, other):

    oid, _ = seed(f)

    operation_id = uuid4()

    did = run(
        lambda db: finish_fixture_dispatch(
            db,
            f,
            oid,
            operation_id,
        )
    )

    # Preparar una orden histórica cerrada.
    # Esta modificación directa es exclusiva del fixture.

    with session() as db:

        order = db.get(Order, oid)

        order.status = OrderStatus.CLOSED

        db.commit()

    assert run(
        lambda db: replay(
            db,
            f,
            oid,
            operation_id,
        )
    ) == did

    expect_error(
        lambda db: prepare(
            db,
            f,
            oid,
            uuid4(),
        ),
        ErrorCode.ORDER_ALREADY_CLOSED,
    )

    assert dispatch_count(f) == 1


def no_pending_items(f, other):

    oid, _ = seed(f)

    run(
        lambda db: finish_fixture_dispatch(
            db,
            f,
            oid,
            uuid4(),
        )
    )

    expect_error(
        lambda db: prepare(
            db,
            f,
            oid,
            uuid4(),
        ),
        ErrorCode.NOT_PENDING_ITEMS_TO_SEND,
    )

    assert dispatch_count(f) == 1


# =======================================================
# Concurrencia real
# =======================================================

def concurrent_replay(f, other):

    oid, _ = seed(f)

    operation_id = uuid4()

    first, second = compete(

        f,

        lambda db: OrderDispatchService(
            db
        )._lock_operation(
            f.rid,
            operation_id,
        ),

        lambda db: finish_fixture_dispatch(
            db,
            f,
            oid,
            operation_id,
        ),

        lambda db: replay(
            db,
            f,
            oid,
            operation_id,
        ),
    )

    assert first == second

    assert dispatch_count(f) == 1


def concurrent_uuid_other_order(f, other):

    oid, _ = seed(f)

    oid2 = second_order(f)

    operation_id = uuid4()

    compete(

        f,

        lambda db: OrderDispatchService(
            db
        )._lock_operation(
            f.rid,
            operation_id,
        ),

        lambda db: finish_fixture_dispatch(
            db,
            f,
            oid,
            operation_id,
        ),

        lambda db: prepare(
            db,
            f,
            oid2,
            operation_id,
        ),

        expected_error=CONFLICT,
    )

    assert dispatch_count(f) == 1

    assert all(
        item.status == OrderItemStatus.PENDING

        for item in state(f, oid2).items
    )


# =======================================================
# Registro de casos
# =======================================================

CASES = (

    ("Preparación nueva", new_dispatch),

    ("Rollback del registro", register_rollback),

    ("Repetición idéntica", identical_replay),

    ("Repetición con nuevos items", replay_with_new_items),

    ("UUID utilizado en otra orden", uuid_other_order),

    ("UUID utilizado por otro actor", uuid_other_actor),

    (
        "UUID independiente por restaurante",
        uuid_independent_restaurants,
    ),

    ("Usuario ajeno", foreign_actor),

    ("Rol no autorizado", forbidden_actor),

    ("Usuario inactivo", inactive_actor),

    ("Orden ajena", foreign_order),

    ("Repetición sobre orden cerrada", closed_order_replay),

    ("Sin items pendientes", no_pending_items),

    ("Repetición concurrente", concurrent_replay),

    (
        "UUID concurrente en órdenes distintas",
        concurrent_uuid_other_order,
    ),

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
            f"\nMARCHA D1.2-C1 — "
            f"ejecución {n + 1}/{args.repeat}"
        )

        for name, case in CASES:

            empty()

            f = None

            other = None

            try:

                f = create_fixture()

                other = create_fixture()

                case(f, other)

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

    print("RESULTADO DE LAS PRUEBAS D1.2-C1")

    print("=" * 65)

    print(f"Total:     {passed + failed}")

    print(f"Exitosas:  {passed}")

    print(f"Fallidas:  {failed}")

    print("=" * 65)

    return 0 if failed == 0 else 1


if __name__ == "__main__":

    raise SystemExit(main())
