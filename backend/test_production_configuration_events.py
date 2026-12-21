"""MARCHA D1.2-D4. Integración real con PostgreSQL, sin Redis ni impresora.

Ejecutar sólo en restaurant_test vacía, con todos los workers detenidos.
La configuración de PRINTER_LOCK_DIR debe ser la misma de las pruebas D1.2-B.
"""
import argparse
from collections import Counter
from contextlib import contextmanager
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import delete, func, select, text

import app.models
from app.db.session import SessionLocal
from app.domain.errors.base import DomainError
from app.domain.printers.printer_service import PrinterService
from app.domain.stations.station_service import StationService
from app.models.event_outbox import EventOutbox
from app.models.printer import Printer
from app.models.production_station import ProductionStation
from app.models.restaurant import Restaurant
from app.models.user import UserRole
from app.schemas.printer import PrinterCreate, PrinterUpdate
from app.schemas.station import StationCreate, StationUpdate
from app.services.event_service import EventService

MODELS = (Restaurant, Printer, ProductionStation, EventOutbox)


@contextmanager
def session():
    with SessionLocal() as db:
        name = db.execute(text("SELECT current_database()")).scalar_one()
        if name != "restaurant_test":
            raise RuntimeError(f"Base insegura: {name!r}; se exige restaurant_test")
        db.execute(text("SET LOCAL lock_timeout = '8s'"))
        db.execute(text("SET LOCAL statement_timeout = '15s'"))
        try:
            yield db
        finally:
            db.rollback()


def run(fn):
    with session() as db:
        return fn(db)


def counts():
    return run(lambda db: {m.__tablename__: db.scalar(select(func.count()).select_from(m)) for m in MODELS})


def events():
    return run(lambda db: [
        (e.restaurant_id, e.event_type, e.target, e.target_id, e.payload, e.status)
        for e in db.scalars(select(EventOutbox).order_by(EventOutbox.id))
    ])


def check_delta(before, r, kind, field, rid, roles):
    new = events()
    assert new[:len(before)] == before
    actual = new[len(before):]
    expected = [(r, kind, "role", role.value, {field: rid}, "pending") for role in roles]
    assert Counter(tuple(x[:4]) + (tuple(sorted(x[4].items())), x[5]) for x in actual) == Counter(
        tuple(x[:4]) + (tuple(sorted(x[4].items())), x[5]) for x in expected
    ), (actual, expected)


def expect_delta(fn, r, kind, field, roles):
    before = events()
    rid = run(fn)
    check_delta(before, r, kind, field, rid, roles)
    return rid


def no_events(fn):
    before = events()
    run(fn)
    assert events() == before


def rejected(fn, error=DomainError):
    before = events()
    try:
        run(fn)
    except error:
        pass
    else:
        raise AssertionError("Se esperaba rechazo")
    assert events() == before


def seed_restaurant(name):
    with session() as db:
        row = Restaurant(name=name)
        db.add(row)
        db.flush()
        rid = row.id
        db.commit()
        return rid


def exercise():
    fixtures = []
    roles = (UserRole.ADMIN, UserRole.KITCHEN)
    admins = (UserRole.ADMIN,)
    try:
        for _ in range(2):
            name = "TEST_D12D4_" + uuid4().hex[:12]
            fixtures.append((seed_restaurant(name), name))
        r, other = (f[0] for f in fixtures)

        def station(fn, owner=r):
            return expect_delta(fn, owner, "STATION_UPDATED", "station_id", roles)

        def printer(fn, owner=r):
            return expect_delta(fn, owner, "PRINTER_UPDATED", "printer_id", admins)

        pid = printer(lambda db: PrinterService(db).create_printer(r, PrinterCreate(name="Impresora D4", host="192.168.1.99")).id)
        sid = station(lambda db: StationService(db).create_station(r, StationCreate(name="Cocina")).id)
        print("[OK] Altas y destinatarios exactos")
        station(lambda db: StationService(db).update_station(r, sid, StationUpdate(screen_enabled=True, printer_enabled=True, printer_id=pid)).id)
        station(lambda db: StationService(db).update_station(r, sid, StationUpdate(name="Cocina nueva")).id)
        station(lambda db: StationService(db).set_station_active(r, sid, False).id)
        station(lambda db: StationService(db).set_station_active(r, sid, True).id)
        station(lambda db: StationService(db).toggle_station(r, sid).id)
        print("[OK] Modalidad, nombre, activación, desactivación y toggle")
        printer(lambda db: PrinterService(db).update_printer(r, pid, PrinterUpdate(name="Impresora nueva")).id)
        printer(lambda db: PrinterService(db).deactivate_printer(r, pid).id)
        printer(lambda db: PrinterService(db).activate_printer(r, pid).id)
        print("[OK] Nombre y estado de impresora")
        no_events(lambda db: StationService(db).update_station(r, sid, StationUpdate()))
        no_events(lambda db: StationService(db).update_station(r, sid, StationUpdate(name="Cocina nueva")))
        no_events(lambda db: StationService(db).set_station_active(r, sid, False))
        no_events(lambda db: PrinterService(db).update_printer(r, pid, PrinterUpdate(name="Impresora nueva")))
        no_events(lambda db: PrinterService(db).activate_printer(r, pid))
        print("[OK] Operaciones sin cambios no emiten eventos")
        rejected(lambda db: StationService(db).update_station(r, sid, StationUpdate(screen_enabled=False, printer_enabled=False)))
        rejected(lambda db: StationService(db).update_station(other, sid, StationUpdate(name="Ajena")))
        rejected(lambda db: PrinterService(db).update_printer(other, pid, PrinterUpdate(name="Ajena")))
        station(lambda db: StationService(db).create_station(other, StationCreate(name="Otra cocina")).id, other)
        print("[OK] Rechazos y aislamiento")
        # Forzar fallo tras registrar el primer evento: tampoco debe quedar ese
        # evento ni el cambio de estación que ya se había enviado por flush.
        emit = EventService.emit
        def fail_after_emit(self, *args, **kwargs):
            emit(self, *args, **kwargs)
            self.db.flush()
            raise RuntimeError("Fallo simulado de outbox")
        with patch.object(EventService, "emit", fail_after_emit):
            rejected(lambda db: StationService(db).update_station(r, sid, StationUpdate(name="No guardar")), RuntimeError)
            rejected(lambda db: PrinterService(db).update_printer(r, pid, PrinterUpdate(name="No guardar")), RuntimeError)
            rejected(lambda db: StationService(db).create_station(r, StationCreate(name="No crear")), RuntimeError)
            rejected(lambda db: PrinterService(db).create_printer(r, PrinterCreate(name="No crear", host="192.168.1.98")), RuntimeError)
        assert run(lambda db: db.get(ProductionStation, sid).name) == "Cocina nueva"
        assert run(lambda db: db.get(Printer, pid).name) == "Impresora nueva"
        assert run(lambda db: db.scalar(select(func.count()).select_from(ProductionStation).where(ProductionStation.restaurant_id == r))) == 1
        assert run(lambda db: db.scalar(select(func.count()).select_from(Printer).where(Printer.restaurant_id == r))) == 1
        print("[OK] Rollback atómico de altas, cambios y eventos")
    finally:
        for rid, name in reversed(fixtures):
            with session() as db:
                row = db.get(Restaurant, rid)
                if row is None or row.name != name or not name.startswith("TEST_D12D4_"):
                    raise RuntimeError("Limpieza rechazada: identidad inesperada")
                for model in (EventOutbox, ProductionStation, Printer):
                    db.execute(delete(model).where(model.restaurant_id == rid))
                db.execute(delete(Restaurant).where(Restaurant.id == rid))
                db.commit()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeat", type=int, default=1)
    args = parser.parse_args()
    assert args.repeat > 0
    for i in range(args.repeat):
        before = counts()
        if any(before.values()):
            raise RuntimeError(f"Base no vacía: {before}")
        print(f"\nMARCHA D1.2-D4 — ejecución {i+1}/{args.repeat}")
        exercise()
        assert not any(counts().values()), "Limpieza incompleta"
    print("TODAS LAS PRUEBAS SUPERADAS")
