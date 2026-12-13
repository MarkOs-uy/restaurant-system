from getpass import getpass

from sqlalchemy import select

from app.db.session import SessionLocal

from app.models.user import User, UserRole
from app.models.enums import PrintJobStatus

from test_print_job_model_manual import (
    create_test_restaurant,
)

from test_print_queue_concurrency import (
    ensure_empty_database,
    configure_transaction,
    cleanup_restaurant,
)

from test_print_job_admin_service import (
    prepare_job,
)


def main():

    ensure_empty_database()

    # Utilizar aquí el mismo mecanismo de hashing
    # que emplea Marcha para crear usuarios.
    from app.core.security import get_password_hash as hash_password

    password = getpass(
        "Contraseña del administrador temporal: "
    )

    if len(password) < 8:

        raise ValueError(
            "Utilizá al menos 8 caracteres"
        )

    data = None

    try:

        with SessionLocal.begin() as db:

            configure_transaction(db)

            data = create_test_restaurant(
                db,
                "CONCURRENCY",
            )

            user = db.get(
                User,
                data.user_id,
            )

            user.active = True

            user.role = UserRole.ADMIN

            user.password_hash = hash_password(
                password
            )

        scenarios = (

            (
                "discard",
                PrintJobStatus.PENDING,
                0,
            ),

            (
                "retry-now",
                PrintJobStatus.RETRY_WAIT,
                2,
            ),

            (
                "unblock",
                PrintJobStatus.BLOCKED,
                2,
            ),

            (
                "retry-failed",
                PrintJobStatus.FAILED,
                6,
            ),

            (
                "confirm-delivery",
                PrintJobStatus.UNCERTAIN,
                2,
            ),

            (
                "retry-uncertain",
                PrintJobStatus.UNCERTAIN,
                2,
            ),
        )

        print()

        print("=" * 65)

        print("MARCHA - DATOS TEMPORALES PARA SWAGGER")

        print("=" * 65)

        print(
            f"Restaurante: {data.restaurant_id}"
        )

        print(
            f"Nombre: {data.restaurant_name}"
        )

        print(
            f"Usuario: {data.username}"
        )

        print()

        for endpoint, status, attempts in scenarios:

            job_id = prepare_job(
                data,

                status,

                attempts=attempts,

                max_attempts=6,
            )

            print(
                f"Trabajo {job_id}: "
                f"{status.value}"
            )

            print(
                f"POST /api/print-jobs/"
                f"{job_id}/{endpoint}"
            )

            print()

        print("=" * 65)

        print(
            "Datos temporales preparados correctamente"
        )

        print(
            "Conservar PRINT_WORKER_ENABLED=false"
        )

        print("=" * 65)

    except Exception:

        if data is not None:

            cleanup_restaurant(data)

        raise


if __name__ == "__main__":

    main()