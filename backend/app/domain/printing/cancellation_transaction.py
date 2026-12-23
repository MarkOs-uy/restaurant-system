"""Límite transaccional de las operaciones de cancelación."""
from contextlib import contextmanager

from sqlalchemy.exc import DBAPIError

from app.domain.errors.base import DomainError
from app.domain.errors.error_codes import ErrorCode


@contextmanager
def cancellation_transaction(db, operation_id):
    """Liberar locks y descartar todos los cambios ante cualquier fallo."""
    try:
        yield
    except DBAPIError as exc:
        db.rollback()
        sqlstate = (
            getattr(exc.orig, "pgcode", None)
            or getattr(exc.orig, "sqlstate", None)
        )
        if sqlstate in ("55P03", "40P01", "40001"):
            raise DomainError(
                "Order cancellation temporarily busy",
                ErrorCode.ORDER_CANCELLATION_BUSY,
                context={"operation_id": str(operation_id)},
            ) from exc
        if sqlstate == "57014":
            raise DomainError(
                "Order cancellation statement cancelled",
                ErrorCode.ORDER_CANCELLATION_TIMEOUT,
                context={"operation_id": str(operation_id)},
            ) from exc
        raise
    except Exception:
        db.rollback()
        raise
