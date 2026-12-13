import argparse

import app.models

from sqlalchemy import text

from app.db.session import SessionLocal

from app.domain.printing.print_recovery_service import (
    PrintRecoveryService,
)


def main() -> int:

    parser = argparse.ArgumentParser(
        description=(
            "Inspección y recuperación de "
            "reservas de impresión de Marcha"
        )
    )

    parser.add_argument(
        "--apply",
        action="store_true",
        help=(
            "Recuperar reservas abandonadas. "
            "Requiere todos los trabajadores detenidos."
        ),
    )

    parser.add_argument(
        "--restaurant-id",
        type=int,
        default=None,
        help="Limitar la operación a un restaurante",
    )

    args = parser.parse_args()

    if (
        args.restaurant_id is not None
        and args.restaurant_id <= 0
    ):

        parser.error(
            "--restaurant-id debe ser positivo"
        )

    print("=" * 65)

    print("MARCHA - RECUPERACIÓN DE IMPRESIÓN")

    print("=" * 65)

    # ---------------------------------------------------
    # Inspección: no modificar registros
    # ---------------------------------------------------

    with SessionLocal() as db:

        database_name = db.execute(
            text("SELECT current_database()")
        ).scalar_one()

        database_server = db.execute(
            text(
                "SELECT inet_server_addr()::text"
            )
        ).scalar_one()

        database_port = db.execute(
            text("SELECT inet_server_port()")
        ).scalar_one()

        service = PrintRecoveryService(db)

        reservations = service.list_processing(
            restaurant_id=args.restaurant_id
        )

    print()

    print("Servidor:", database_server)

    print("Puerto:", database_port)

    print("Base de datos:", database_name)

    print(
        "Reservas PROCESSING:",
        len(reservations),
    )

    if not reservations:

        print()

        print(
            "No hay reservas pendientes de inspección."
        )

        return 0

    # ---------------------------------------------------
    # Mostrar reservas encontradas
    # ---------------------------------------------------

    for reservation in reservations:

        print()

        print("-" * 65)

        print("Trabajo:", reservation.job_id)

        print(
            "Restaurante:",
            reservation.restaurant_id,
        )

        print(
            "Impresora:",
            reservation.printer_id,
        )

        print(
            "Trabajador:",
            reservation.worker_id,
        )

        print(
            "Inicio:",
            reservation.started_at.isoformat(),
        )

        print(
            "Intentos:",
            f"{reservation.attempts}/"
            f"{reservation.max_attempts}",
        )

    # ---------------------------------------------------
    # Modo de inspección
    # ---------------------------------------------------

    if not args.apply:

        print()

        print(
            "MODO INSPECCIÓN: "
            "no se modificaron registros."
        )

        return 0

    # ---------------------------------------------------
    # Confirmación del operador
    # ---------------------------------------------------

    print()

    print("ATENCIÓN:")

    print(
        "Todos los procesos capaces de imprimir "
        "deben estar completamente detenidos."
    )

    print(
        "Las reservas seleccionadas pasarán a UNCERTAIN."
    )

    print(
        "No se enviarán documentos a las impresoras."
    )

    expected_confirmation = (
        f"RECUPERAR {database_name}"
    )

    confirmation = input(
        f"Escribí {expected_confirmation} "
        "para confirmar: "
    )

    if confirmation != expected_confirmation:

        print("Operación cancelada.")

        return 0

    # ---------------------------------------------------
    # Recuperación transaccional
    # ---------------------------------------------------

    with SessionLocal.begin() as db:

        db.execute(
            text("SET LOCAL lock_timeout = '5s'")
        )

        db.execute(
            text("SET LOCAL statement_timeout = '10s'")
        )

        current_target = db.execute(
            text(
                "SELECT current_database(), "
                "inet_server_addr()::text, "
                "inet_server_port()"
            )
        ).one()

        if tuple(current_target) != (
            database_name,
            database_server,
            database_port,
        ):

            raise RuntimeError(
                "El destino de base de datos cambió "
                "después de la inspección"
            )

        service = PrintRecoveryService(db)

        # Orden estable para adquirir bloqueos.
        reservations.sort(
            key=lambda reservation: reservation.job_id
        )

        for reservation in reservations:

            service.recover_abandoned(
                reservation
            )

    # Este bloque se ejecuta después del commit.

    for reservation in reservations:

        print(
            f"[OK] Trabajo {reservation.job_id} "
            "recuperado como UNCERTAIN"
        )

    print()

    print(
        "RECUPERACIÓN CONFIRMADA:",
        len(reservations),
        "trabajos",
    )

    return 0


if __name__ == "__main__":

    raise SystemExit(main())