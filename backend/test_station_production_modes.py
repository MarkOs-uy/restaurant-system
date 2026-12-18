
"""
MARCHA D1.2-B — Modalidades de producción.

Ejecutar exclusivamente sobre restaurant_test.
Mantener detenidos los trabajadores.
"""

import argparse
import traceback

from uuid import uuid4
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.models.production_station import ProductionStation
from app.models.printer import Printer

from app.domain.errors.error_codes import ErrorCode

from app.domain.stations.station_service import StationService
from app.domain.printers.printer_service import PrinterService

from app.schemas.station import (
    StationCreate,
    StationUpdate,
)

from test_order_consistency import (
    session,
    run,
    expect_error,
)

from test_active_order_consistency import compete

from test_order_dispatch_model import empty

from test_print_queue_concurrency import (
    prepare_restaurant,
    cleanup_restaurant,
)


# =======================================================
# Funciones auxiliares
# =======================================================

INVALID_CONFIGURATION = (
    ErrorCode.STATION_INVALID_CONFIGURATION
)


def station_name():

    return f"TEST_MODE_{uuid4().hex[:12]}"


def create(db, f, **kwargs):

    station = StationService(db).create_station(
        restaurant_id=f.restaurant_id,
        data=StationCreate(
            name=station_name(),
            **kwargs,
        ),
    )

    return station.id


def patch(db, f, sid, **kwargs):

    station = StationService(db).update_station(
        restaurant_id=f.restaurant_id,
        station_id=sid,
        data=StationUpdate(**kwargs),
    )

    return (
        station.screen_enabled,
        station.printer_enabled,
        station.printer_id,
    )


def state(f, sid):

    with session() as db:

        station = StationService(db).get_station(
            restaurant_id=f.restaurant_id,
            station_id=sid,
        )

        return (
            station.screen_enabled,
            station.printer_enabled,
            station.printer_id,
        )


def digital(f):

    return run(
        lambda db: create(
            db,
            f,
            screen_enabled=True,
            printer_enabled=False,
        )
    )


def traditional(f):

    return run(
        lambda db: create(
            db,
            f,
            screen_enabled=False,
            printer_enabled=True,
            printer_id=f.printer_1_id,
        )
    )


def hybrid(f):

    return run(
        lambda db: create(
            db,
            f,
            screen_enabled=True,
            printer_enabled=True,
            printer_id=f.printer_1_id,
        )
    )


def deactivate_printer(f):

    run(
        lambda db: PrinterService(db).deactivate_printer(
            restaurant_id=f.restaurant_id,
            printer_id=f.printer_1_id,
        )
    )


def station_lock(db, f, sid):

    return StationService(db)._get_station(
        restaurant_id=f.restaurant_id,
        station_id=sid,
        for_update=True,
    )


# =======================================================
# Creación de estaciones
# =======================================================

def default_creation(f, other):

    sid = run(
        lambda db: create(db, f)
    )

    assert state(f, sid) == (
        True,
        False,
        None,
    )

    # Comprobar también el valor por defecto
    # directamente en PostgreSQL.

    with session() as db:

        value = db.execute(
            text("""
                INSERT INTO production_stations
                    (restaurant_id, name, active)
                VALUES
                    (:rid, :name, true)
                RETURNING screen_enabled
            """),
            {
                "rid": f.restaurant_id,
                "name": station_name(),
            },
        ).scalar_one()

        assert value is True

        # La sesión revierte la inserción directa.


def digital_creation(f, other):

    sid = digital(f)

    assert state(f, sid) == (
        True,
        False,
        None,
    )


def traditional_creation(f, other):

    sid = traditional(f)

    assert state(f, sid) == (
        False,
        True,
        f.printer_1_id,
    )


def hybrid_creation(f, other):

    sid = hybrid(f)

    assert state(f, sid) == (
        True,
        True,
        f.printer_1_id,
    )


def no_channel_creation(f, other):

    expect_error(
        lambda db: create(
            db,
            f,
            screen_enabled=False,
            printer_enabled=False,
        ),
        INVALID_CONFIGURATION,
    )


def missing_printer(f, other):

    expect_error(
        lambda db: create(
            db,
            f,
            screen_enabled=False,
            printer_enabled=True,
            printer_id=None,
        ),
        ErrorCode.STATION_PRINTER_REQUIRED,
    )


def foreign_printer(f, other):

    expect_error(
        lambda db: create(
            db,
            f,
            screen_enabled=False,
            printer_enabled=True,
            printer_id=other.printer_1_id,
        ),
        ErrorCode.PRINTER_NOT_FOUND,
    )


def inactive_printer_creation(f, other):

    deactivate_printer(f)

    expect_error(
        lambda db: create(
            db,
            f,
            screen_enabled=False,
            printer_enabled=True,
            printer_id=f.printer_1_id,
        ),
        ErrorCode.PRINTER_INACTIVE,
    )


# =======================================================
# Transiciones entre modalidades
# =======================================================

def digital_to_traditional(f, other):

    sid = digital(f)

    run(
        lambda db: patch(
            db,
            f,
            sid,
            screen_enabled=False,
            printer_enabled=True,
            printer_id=f.printer_1_id,
        )
    )

    assert state(f, sid) == (
        False,
        True,
        f.printer_1_id,
    )


def traditional_to_digital(f, other):

    sid = traditional(f)

    run(
        lambda db: patch(
            db,
            f,
            sid,
            screen_enabled=True,
            printer_enabled=False,
            printer_id=None,
        )
    )

    assert state(f, sid) == (
        True,
        False,
        None,
    )


def digital_to_hybrid(f, other):

    sid = digital(f)

    run(
        lambda db: patch(
            db,
            f,
            sid,
            printer_enabled=True,
            printer_id=f.printer_1_id,
        )
    )

    assert state(f, sid) == (
        True,
        True,
        f.printer_1_id,
    )


def hybrid_to_traditional(f, other):

    sid = hybrid(f)

    run(
        lambda db: patch(
            db,
            f,
            sid,
            screen_enabled=False,
        )
    )

    assert state(f, sid) == (
        False,
        True,
        f.printer_1_id,
    )


def hybrid_to_digital(f, other):

    sid = hybrid(f)

    run(
        lambda db: patch(
            db,
            f,
            sid,
            printer_enabled=False,
        )
    )

    # Una estación digital puede conservar
    # una impresora asignada pero deshabilitada.

    assert state(f, sid) == (
        True,
        False,
        f.printer_1_id,
    )


# =======================================================
# Configuraciones inválidas
# =======================================================

def disable_last_channel(f, other):

    sid = digital(f)

    before = state(f, sid)

    expect_error(
        lambda db: patch(
            db,
            f,
            sid,
            screen_enabled=False,
        ),
        INVALID_CONFIGURATION,
    )

    assert state(f, sid) == before

    sid = traditional(f)

    before = state(f, sid)

    expect_error(
        lambda db: patch(
            db,
            f,
            sid,
            printer_enabled=False,
        ),
        INVALID_CONFIGURATION,
    )

    assert state(f, sid) == before


def null_screen(f, other):

    sid = digital(f)

    before = state(f, sid)

    expect_error(
        lambda db: patch(
            db,
            f,
            sid,
            screen_enabled=None,
        ),
        INVALID_CONFIGURATION,
    )

    assert state(f, sid) == before

    # También debe conservarse la protección
    # existente para printer_enabled.

    expect_error(
        lambda db: patch(
            db,
            f,
            sid,
            printer_enabled=None,
        ),
        INVALID_CONFIGURATION,
    )

    assert state(f, sid) == before


def remove_required_printer(f, other):

    sid = traditional(f)

    before = state(f, sid)

    expect_error(
        lambda db: patch(
            db,
            f,
            sid,
            printer_id=None,
        ),
        ErrorCode.STATION_PRINTER_REQUIRED,
    )

    assert state(f, sid) == before


def switch_with_inactive_printer(f, other):

    sid = hybrid(f)

    deactivate_printer(f)

    before = state(f, sid)

    expect_error(
        lambda db: patch(
            db,
            f,
            sid,
            screen_enabled=False,
        ),
        ErrorCode.PRINTER_INACTIVE,
    )

    assert state(f, sid) == before


def rename_station(f, other):

    sid = traditional(f)

    deactivate_printer(f)

    before = state(f, sid)

    new_name = station_name()

    run(
        lambda db: patch(
            db,
            f,
            sid,
            name=new_name,
        )
    )

    assert state(f, sid) == before

    with session() as db:

        station = db.get(
            ProductionStation,
            sid,
        )

        assert station.name == new_name


def deactivate_assigned_printer(f, other):

    sid = traditional(f)

    before = state(f, sid)

    deactivate_printer(f)

    assert state(f, sid) == before

    with session() as db:

        printer = db.get(
            Printer,
            f.printer_1_id,
        )

        assert printer.active is False

        station = db.get(
            ProductionStation,
            sid,
        )

        assert station.active is True

    # La estación conserva su configuración.
    # No se activa la pantalla automáticamente.


# =======================================================
# Protección directa de PostgreSQL
# =======================================================

def direct_constraint(f, other):

    sid = digital(f)

    before = state(f, sid)

    try:

        with session() as db:

            station = db.get(
                ProductionStation,
                sid,
            )

            station.screen_enabled = False

            db.flush()

    except IntegrityError as exc:

        assert exc.orig.pgcode == "23514"

        assert (
            exc.orig.diag.constraint_name
            == "ck_station_production_channel"
        )

    else:

        raise AssertionError(
            "Expected production channel violation"
        )

    assert state(f, sid) == before


# =======================================================
# Concurrencia real
# =======================================================

def concurrent_disable(f, other):

    sid = hybrid(f)

    # ---------------------------------------------------
    # Escenario A:
    #
    # Primero se deshabilita la pantalla.
    # Después se intenta deshabilitar la impresión.
    # ---------------------------------------------------

    compete(
        f,
        lambda db: station_lock(db, f, sid),
        lambda db: patch(
            db,
            f,
            sid,
            screen_enabled=False,
        ),
        lambda db: patch(
            db,
            f,
            sid,
            printer_enabled=False,
        ),
        expected_error=INVALID_CONFIGURATION,
    )

    assert state(f, sid) == (
        False,
        True,
        f.printer_1_id,
    )

    # ---------------------------------------------------
    # Escenario B:
    #
    # Primero se deshabilita la impresión.
    # Después se intenta deshabilitar la pantalla.
    # ---------------------------------------------------

    sid = hybrid(f)

    compete(
        f,
        lambda db: station_lock(db, f, sid),
        lambda db: patch(
            db,
            f,
            sid,
            printer_enabled=False,
        ),
        lambda db: patch(
            db,
            f,
            sid,
            screen_enabled=False,
        ),
        expected_error=INVALID_CONFIGURATION,
    )

    assert state(f, sid) == (
        True,
        False,
        f.printer_1_id,
    )


def independent_restaurants(f, other):

    own_sid = hybrid(f)

    other_sid = hybrid(other)

    with ThreadPoolExecutor(max_workers=1) as pool:

        with session() as holder:

            station_lock(
                holder,
                f,
                own_sid,
            )

            future = pool.submit(
                lambda: run(
                    lambda db: patch(
                        db,
                        other,
                        other_sid,
                        screen_enabled=False,
                    )
                )
            )

            # La estación del otro restaurante
            # no debe esperar por nuestro bloqueo.

            result = future.result(timeout=5)

            assert result == (
                False,
                True,
                other.printer_1_id,
            )

            patch(
                holder,
                f,
                own_sid,
                printer_enabled=False,
            )

    assert state(f, own_sid) == (
        True,
        False,
        f.printer_1_id,
    )

    assert state(other, other_sid) == (
        False,
        True,
        other.printer_1_id,
    )


# =======================================================
# Registro de pruebas
# =======================================================

CASES = (

    ("Creación por defecto", default_creation),

    ("Creación digital", digital_creation),

    ("Creación tradicional", traditional_creation),

    ("Creación híbrida", hybrid_creation),

    ("Creación sin canales", no_channel_creation),

    ("Impresión sin impresora", missing_printer),

    ("Impresora ajena", foreign_printer),

    (
        "Creación con impresora inactiva",
        inactive_printer_creation,
    ),

    ("Digital a tradicional", digital_to_traditional),

    ("Tradicional a digital", traditional_to_digital),

    ("Digital a híbrida", digital_to_hybrid),

    ("Híbrida a tradicional", hybrid_to_traditional),

    ("Híbrida a digital", hybrid_to_digital),

    ("Deshabilitar último canal", disable_last_channel),

    ("Canal nulo en PATCH", null_screen),

    ("Eliminar impresora obligatoria", remove_required_printer),

    (
        "Tradicional con impresora inactiva",
        switch_with_inactive_printer,
    ),

    ("Renombrar conservando modalidad", rename_station),

    (
        "Desactivar impresora asignada",
        deactivate_assigned_printer,
    ),

    ("Restricción directa PostgreSQL", direct_constraint),

    (
        "Deshabilitación concurrente de canales",
        concurrent_disable,
    ),

    (
        "Restaurantes independientes",
        independent_restaurants,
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
            f"\nMARCHA D1.2-B — "
            f"ejecución {n + 1}/{args.repeat}"
        )

        for name, case in CASES:

            empty()

            f = None
            other = None

            try:

                f = prepare_restaurant()

                other = prepare_restaurant()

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

                    cleanup_restaurant(f)

                if other is not None:

                    cleanup_restaurant(other)

                empty()

    print("\nLIMPIEZA FINAL COMPLETADA")

    print("=" * 65)

    print("RESULTADO DE LAS PRUEBAS DE MODALIDADES")

    print("=" * 65)

    print(f"Total:     {passed + failed}")

    print(f"Exitosas:  {passed}")

    print(f"Fallidas:  {failed}")

    print("=" * 65)

    return 0 if failed == 0 else 1


if __name__ == "__main__":

    raise SystemExit(main())
