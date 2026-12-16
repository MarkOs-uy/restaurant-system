from sqlalchemy import text
from sqlalchemy.orm import Session


CASH_REGISTER_LOCK_NAMESPACE = "marcha:cash-register-lifecycle"


def acquire_cash_register_lifecycle_lock(
    db: Session,
    restaurant_id: int,
    *,
    exclusive: bool,
) -> None:

    lock_key = (
        f"{CASH_REGISTER_LOCK_NAMESPACE}:"
        f"{restaurant_id}"
    )

    if exclusive:

        statement = text(
            """
            SELECT pg_advisory_xact_lock(
                hashtextextended(:lock_key, 0)
            )
            """
        )

    else:

        statement = text(
            """
            SELECT pg_advisory_xact_lock_shared(
                hashtextextended(:lock_key, 0)
            )
            """
        )

    db.execute(
        statement,
        {"lock_key": lock_key},
    )