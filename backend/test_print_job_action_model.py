from uuid import uuid4

from sqlalchemy import select, func
from sqlalchemy.exc import IntegrityError

from app.db.session import SessionLocal

from app.models.print_job import PrintJob
from app.models.print_job_action import PrintJobAction

from app.models.enums import (
    PrintJobStatus,
    PrintJobActionType,
)

from test_print_job_model_manual import (
    create_test_restaurant,
    build_print_job,
)

from test_print_queue_concurrency import (
    ensure_empty_database,
    configure_transaction,
)


# -------------------------------------------------------
# Construir acción de auditoría
# -------------------------------------------------------

def build_action(
    data,
    job_id: int,
    **overrides,
) -> PrintJobAction:

    values = {

        "restaurant_id": data.restaurant_id,

        "print_job_id": job_id,

        "actor_id": data.user_id,

        "operation_id": uuid4(),

        "action_type": PrintJobActionType.RETRY_FAILED,

        "previous_status": PrintJobStatus.FAILED,

        "resulting_status": PrintJobStatus.PENDING,

        "reason": "Conexión de impresora restablecida",

        "previous_attempts": 6,

        "resulting_attempts": 6,

        "previous_max_attempts": 6,

        "resulting_max_attempts": 12,

        "related_job_id": None,

        "details": {
            "authorized_additional_attempts": 6,
        },
    }

    values.update(overrides)

    return PrintJobAction(**values)


# -------------------------------------------------------
# Persistir acción dentro de la transacción de prueba
# -------------------------------------------------------

def insert_action(
    db,
    data,
    job_id,
    **overrides,
):

    action = build_action(
        data,
        job_id,
        **overrides,
    )

    db.add(action)

    db.flush()

    return action


# -------------------------------------------------------
# Contar acciones
# -------------------------------------------------------

def count_actions(db):

    return db.execute(
        select(func.count(PrintJobAction.id))
    ).scalar_one()

class ActionModelTestRunner:

    def __init__(self, db):

        self.db = db

        self.passed = 0

        self.failed = 0

    def run(
        self,
        name,
        action,
        expected_constraint=None,
    ):

        transaction = self.db.begin_nested()

        failure = None

        try:

            action()

            if expected_constraint is not None:

                failure = (
                    "No se produjo la violación "
                    f"de {expected_constraint}"
                )

        except IntegrityError as exc:

            constraint = getattr(
                getattr(exc.orig, "diag", None),
                "constraint_name",
                None,
            )

            if (
                expected_constraint is None
                or constraint != expected_constraint
            ):

                failure = (
                    f"Restricción esperada: "
                    f"{expected_constraint}; "
                    f"obtenida: {constraint}"
                )

        except Exception as exc:

            failure = repr(exc)

        finally:

            transaction.rollback()

        if failure is None:

            self.passed += 1

            print(f"[OK] {name}")

        else:

            self.failed += 1

            print(f"[ERROR] {name}: {failure}")

    def summary(self):

        print()

        print("=" * 65)

        print("RESULTADO DE LAS PRUEBAS DE AUDITORÍA")

        print("=" * 65)

        print(
            f"Total:     "
            f"{self.passed + self.failed}"
        )

        print(f"Exitosas:  {self.passed}")

        print(f"Fallidas:  {self.failed}")

        print("=" * 65)

def run_model_tests(db):

    # Restaurante principal.

    data = create_test_restaurant(
        db,
        "ACTION_MODEL_A",
    )

    # Otro restaurante para verificar aislamiento.

    other = create_test_restaurant(
        db,
        "ACTION_MODEL_B",
    )

    original_job = build_print_job(data)

    related_job = build_print_job(
        data,
        operation_id=uuid4(),
    )

    other_job = build_print_job(other)

    db.add_all([
        original_job,
        related_job,
        other_job,
    ])

    db.flush()

    job_id = original_job.id

    related_job_id = related_job.id

    other_job_id = other_job.id

    runner = ActionModelTestRunner(db)

    print()

    print("Datos temporales creados correctamente")

    print()

    print("--- ACCIONES VÁLIDAS ---")

    # ---------------------------------------------------
    # 1. Acción administrativa válida
    # ---------------------------------------------------

    def valid_action():

        action = insert_action(
            db,
            data,
            job_id,
        )

        assert action.id > 0

        assert action.created_at is not None

        assert action.previous_attempts == 6

        assert action.resulting_attempts == 6

        assert action.resulting_max_attempts == 12

    runner.run(
        "Crear acción administrativa válida",
        valid_action,
    )

    # ---------------------------------------------------
    # 2. Varias acciones para el mismo trabajo
    # ---------------------------------------------------

    def multiple_actions():

        before = count_actions(db)

        first = insert_action(
            db,
            data,
            job_id,
        )

        second = insert_action(
            db,
            data,
            job_id,
        )

        assert first.id != second.id

        assert (
            count_actions(db)
            == before + 2
        )

    runner.run(
        "Varias acciones para el mismo trabajo",
        multiple_actions,
    )

    # ---------------------------------------------------
    # 3. Adelantar reintento sin cambiar estado
    # ---------------------------------------------------

    runner.run(
        "Acción sin cambio de estado",
        lambda: insert_action(
            db,
            data,
            job_id,
            action_type=PrintJobActionType.RETRY_NOW,
            previous_status=PrintJobStatus.RETRY_WAIT,
            resulting_status=PrintJobStatus.RETRY_WAIT,
        ),
    )

    # ---------------------------------------------------
    # 4. Reimpresión relacionada con nuevo trabajo
    # ---------------------------------------------------

    runner.run(
        "Reimpresión con trabajo relacionado",
        lambda: insert_action(
            db,
            data,
            job_id,
            action_type=PrintJobActionType.REPRINT,
            previous_status=PrintJobStatus.SENT,
            resulting_status=PrintJobStatus.SENT,
            related_job_id=related_job_id,
        ),
    )

    # ---------------------------------------------------
    # 5. Información adicional vacía
    # ---------------------------------------------------

    runner.run(
        "Objeto JSON vacío permitido",
        lambda: insert_action(
            db,
            data,
            job_id,
            details={},
        ),
    )

    # ---------------------------------------------------
    # 6. Motivo con longitud máxima
    # ---------------------------------------------------

    runner.run(
        "Motivo de 1000 caracteres permitido",
        lambda: insert_action(
            db,
            data,
            job_id,
            reason="A" * 1000,
        ),
    )

    print()

    print("--- IDEMPOTENCIA ---")

    # ---------------------------------------------------
    # 7. Operación duplicada en un mismo restaurante
    # ---------------------------------------------------

    def duplicated_operation():

        operation_id = uuid4()

        insert_action(
            db,
            data,
            job_id,
            operation_id=operation_id,
        )

        insert_action(
            db,
            data,
            job_id,
            operation_id=operation_id,
        )

    runner.run(
        "Rechazar operación administrativa duplicada",
        duplicated_operation,
        "uq_print_job_action_operation",
    )

    # ---------------------------------------------------
    # 8. Mismo UUID en restaurantes diferentes
    # ---------------------------------------------------

    def independent_operations():

        operation_id = uuid4()

        insert_action(
            db,
            data,
            job_id,
            operation_id=operation_id,
        )

        insert_action(
            db,
            other,
            other_job_id,
            operation_id=operation_id,
        )

    runner.run(
        "Idempotencia independiente por restaurante",
        independent_operations,
    )

    print()

    print("--- AISLAMIENTO MULTI-TENANT ---")

    # ---------------------------------------------------
    # 9. Trabajo de otro restaurante
    # ---------------------------------------------------

    runner.run(
        "Rechazar trabajo de otro restaurante",
        lambda: insert_action(
            db,
            data,
            other_job_id,
        ),
        "fk_pja_job_per_restaurant",
    )

    # ---------------------------------------------------
    # 10. Usuario de otro restaurante
    # ---------------------------------------------------

    runner.run(
        "Rechazar usuario de otro restaurante",
        lambda: insert_action(
            db,
            data,
            job_id,
            actor_id=other.user_id,
        ),
        "fk_pja_actor_per_restaurant",
    )

    # ---------------------------------------------------
    # 11. Trabajo relacionado de otro restaurante
    # ---------------------------------------------------

    runner.run(
        "Rechazar trabajo relacionado de otro restaurante",
        lambda: insert_action(
            db,
            data,
            job_id,
            action_type=PrintJobActionType.REPRINT,
            related_job_id=other_job_id,
        ),
        "fk_pja_related_job_per_restaurant",
    )

    print()

    print("--- INTEGRIDAD DE DATOS ---")

    # ---------------------------------------------------
    # 12. Motivo vacío
    # ---------------------------------------------------

    runner.run(
        "Rechazar motivo vacío",
        lambda: insert_action(
            db,
            data,
            job_id,
            reason="",
        ),
        "ck_pja_reason_length",
    )

    # ---------------------------------------------------
    # 13. Motivo compuesto por espacios
    # ---------------------------------------------------

    runner.run(
        "Rechazar motivo compuesto por espacios",
        lambda: insert_action(
            db,
            data,
            job_id,
            reason="     ",
        ),
        "ck_pja_reason_length",
    )

    # ---------------------------------------------------
    # 14. Motivo demasiado largo
    # ---------------------------------------------------

    runner.run(
        "Rechazar motivo demasiado largo",
        lambda: insert_action(
            db,
            data,
            job_id,
            reason="A" * 1001,
        ),
        "ck_pja_reason_length",
    )

    # ---------------------------------------------------
    # 15. Intentos anteriores negativos
    # ---------------------------------------------------

    runner.run(
        "Rechazar intentos anteriores negativos",
        lambda: insert_action(
            db,
            data,
            job_id,
            previous_attempts=-1,
        ),
        "ck_pja_previous_attempts",
    )

    # ---------------------------------------------------
    # 16. Intentos anteriores mayores que su presupuesto
    # ---------------------------------------------------

    runner.run(
        "Rechazar intentos anteriores inconsistentes",
        lambda: insert_action(
            db,
            data,
            job_id,
            previous_attempts=7,
            previous_max_attempts=6,
        ),
        "ck_pja_previous_attempts",
    )

    # ---------------------------------------------------
    # 17. Presupuesto resultante inválido
    # ---------------------------------------------------

    runner.run(
        "Rechazar presupuesto resultante inválido",
        lambda: insert_action(
            db,
            data,
            job_id,
            resulting_attempts=0,
            resulting_max_attempts=0,
        ),
        "ck_pja_resulting_attempts",
    )

    # ---------------------------------------------------
    # 18. Intentos resultantes superiores al presupuesto
    # ---------------------------------------------------

    runner.run(
        "Rechazar intentos resultantes inconsistentes",
        lambda: insert_action(
            db,
            data,
            job_id,
            resulting_attempts=13,
            resulting_max_attempts=12,
        ),
        "ck_pja_resulting_attempts",
    )

    print()

    print("--- TRABAJOS RELACIONADOS ---")

    # ---------------------------------------------------
    # 19. Impedir autorreferencia
    # ---------------------------------------------------

    runner.run(
        "Rechazar trabajo relacionado consigo mismo",
        lambda: insert_action(
            db,
            data,
            job_id,
            action_type=PrintJobActionType.REPRINT,
            related_job_id=job_id,
        ),
        "ck_pja_not_self_related",
    )

    # ---------------------------------------------------
    # 20. Reimpresión sin nuevo trabajo
    # ---------------------------------------------------

    runner.run(
        "Rechazar reimpresión sin trabajo relacionado",
        lambda: insert_action(
            db,
            data,
            job_id,
            action_type=PrintJobActionType.REPRINT,
            related_job_id=None,
        ),
        "ck_pja_related_job_required",
    )

    # ---------------------------------------------------
    # 21. Acción ordinaria con trabajo relacionado
    # ---------------------------------------------------

    runner.run(
        "Rechazar relación en acción que no es reimpresión",
        lambda: insert_action(
            db,
            data,
            job_id,
            action_type=PrintJobActionType.DISCARD,
            related_job_id=related_job_id,
        ),
        "ck_pja_related_job_required",
    )

    # ---------------------------------------------------
    # 22. Información adicional que no es objeto JSON
    # ---------------------------------------------------

    runner.run(
        "Rechazar detalles que no son objeto JSON",
        lambda: insert_action(
            db,
            data,
            job_id,
            details=["invalid", "details"],
        ),
        "ck_pja_details_object",
    )

    assert count_actions(db) == 0, (
        "Quedaron acciones después de revertir savepoints"
    )

    runner.summary()

    return runner.failed

def main() -> int:

    print("=" * 65)

    print(
        "MARCHA - PRUEBAS DEL MODELO PRINT JOB ACTION"
    )

    print("=" * 65)

    ensure_empty_database()

    with SessionLocal() as db:

        configure_transaction(db)

        assert count_actions(db) == 0

        try:

            failed = run_model_tests(db)

        finally:

            db.rollback()

            print()

            print(
                "ROLLBACK FINAL: "
                "datos temporales revertidos"
            )

    ensure_empty_database()

    with SessionLocal() as db:

        configure_transaction(db)

        assert count_actions(db) == 0

    print("LIMPIEZA FINAL COMPLETADA")

    if failed == 0:

        print("TODAS LAS PRUEBAS SUPERADAS")

        return 0

    return 1


if __name__ == "__main__":

    raise SystemExit(main())