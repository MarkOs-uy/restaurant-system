from fastapi import Depends

from sqlalchemy.orm import Session

from app.db.session import get_db

from .order_service import OrderService

from .order_dispatch_service import OrderDispatchService


# -------------------------------------------------------
# Servicio de órdenes
# -------------------------------------------------------

def get_order_service(
    db: Session = Depends(get_db),
) -> OrderService:

    return OrderService(db)


# -------------------------------------------------------
# Servicio de despacho
# -------------------------------------------------------

def get_order_dispatch_service(
    db: Session = Depends(get_db),
) -> OrderDispatchService:

    return OrderDispatchService(db)