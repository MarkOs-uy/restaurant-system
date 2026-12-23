"""
Endpoints para la gestión de órdenes.
Todas las operaciones trabajan únicamente sobre el restaurante autenticado.
"""

from decimal import Decimal
from fastapi import (
    APIRouter, 
    Depends, 
    status,
    Query
)

from app.dependencies.roles import (
    waiter_or_admin, 
    waiter_cashier_or_admin, 
    all_staff
)

from app.domain.order.order_service import OrderService
from app.domain.order.dependencies import (
    get_order_service,
    get_order_dispatch_service,
)
from app.domain.order.order_dispatch_service import OrderDispatchService

from app.models.user import User

from app.schemas.order.order_item import OrderItemCreate
from app.schemas.order.payment import (
    PaymentCreate,
    PaymentOut
)
from app.schemas.order.order import (
    OrderResponse,
    OrderCancel,
    OrderSendToKitchenRequest
)

router = APIRouter(prefix="/orders", tags=["orders"])

# -------------------------
# Agregar item
# -------------------------
@router.post(
    "/{order_id}/items",
    response_model=OrderResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Agregar item a orden",
    description="Agrega un item a la orden especificada."
)
def add_item_to_order(
    order_id: int,
    data: OrderItemCreate,
    user: User = Depends(waiter_or_admin),
    service: OrderService = Depends(get_order_service)
):
    order = service.get_order(order_id, user.restaurant_id)
    return service.add_item(order, data)

# -------------------------------------------------------
# Enviar ítems pendientes a las estaciones de producción
# -------------------------------------------------------
@router.post(
    "/{order_id}/send-to-kitchen",
    response_model=OrderResponse,
    status_code=status.HTTP_200_OK,
    summary="Despachar orden a producción",
    description=(
        "Despacha los ítems pendientes según la modalidad "
        "de producción de cada estación. "
        "La operación es idempotente mediante su UUID."
    ),
)

def send_to_kitchen(
    order_id: int,
    data: OrderSendToKitchenRequest,
    user: User = Depends(waiter_or_admin),
    service: OrderDispatchService = Depends(
        get_order_dispatch_service
    ),
) -> OrderResponse:
    return service.dispatch(
        restaurant_id=user.restaurant_id,
        order_id=order_id,
        actor_id=user.id,
        operation_id=data.operation_id,
    )

# -------------------------
# Agregar pago
# -------------------------
@router.post(
    "/{order_id}/payments",
    response_model=PaymentOut,
    status_code=status.HTTP_200_OK,
    summary="Agregar pago a orden",
    description="Agrega un pago a la orden especificada."
)
def add_payment(
    order_id: int,
    data: PaymentCreate,
    user: User = Depends(waiter_cashier_or_admin),
    service: OrderService = Depends(get_order_service)
):
    order = service.get_order(order_id, user.restaurant_id)
    return service.add_payment(order, data)

# -------------------------
# Cerrar orden
# -------------------------
@router.post(
    "/{order_id}/close",
    response_model=OrderResponse,
    status_code=status.HTTP_200_OK,
    summary="Cerrar orden",
    description="Cierra la orden especificada."
)
def close_order(
    order_id: int,
    user: User = Depends(waiter_cashier_or_admin),
    service: OrderService = Depends(get_order_service)
):
    order = service.get_order(order_id, user.restaurant_id)
    return service.close_order(order)

# -------------------------
# Aplicar descuento
# -------------------------
@router.put(
    "/{order_id}/discount",
    response_model=OrderResponse,
    status_code=status.HTTP_200_OK,
    summary="Aplicar descuento a orden",
    description="Aplica un descuento a la orden especificada."
)
def apply_discount(
    order_id: int,
    discount: Decimal = Query(..., ge=0),
    user: User = Depends(waiter_cashier_or_admin),
    service: OrderService = Depends(get_order_service)
):
    order = service.get_order(order_id, user.restaurant_id)
    return service.apply_discount(order, discount)

# -------------------------
# Obtener ordenes activas
# -------------------------
@router.get(
    "/active",
    response_model=list[OrderResponse],
    status_code=status.HTTP_200_OK,
    summary="Obtener ordenes activas",
    description="Obtiene todas las órdenes activas del restaurante."
)
def get_active_orders(
    user: User = Depends(all_staff),
    service: OrderService = Depends(get_order_service)
):
    return service.to_order_response_list(user.restaurant_id)

# -------------------------
# Obtener orden por ID
# -------------------------
@router.get(
    "/{order_id}",
    response_model=OrderResponse,
    status_code=status.HTTP_200_OK,
    summary="Obtener orden por ID",
    description="Obtiene la orden especificada por su ID."
)
def get_order(
    order_id: int,
    user: User = Depends(all_staff),
    service: OrderService = Depends(get_order_service)
):
    order = service.get_order(order_id, user.restaurant_id)
    return service.to_order_response(order)

# -------------------------
# Actualizar cantidad de item
# -------------------------
@router.patch(
    "/order-items/{item_id}",
    response_model=OrderResponse,
    status_code=status.HTTP_200_OK,
    summary="Actualizar cantidad de item",
    description="Actualiza la cantidad del item especificado en la orden."
)
def update_order_item_quantity(
    item_id: int,
    quantity: int = Query(..., ge=1),
    service: OrderService = Depends(get_order_service),
    user: User = Depends(waiter_or_admin)
):
    return service.update_item_quantity(user.restaurant_id, item_id, quantity)

# -------------------------
# Cancelar orden
# -------------------------
@router.patch(
    "/{order_id}/cancel",
    response_model=OrderResponse,
    status_code=status.HTTP_200_OK,
    summary="Cancelar orden",
    description=(
        "Cancela una orden y conserva "
        "su información para auditoría."
    )
)
def cancel_order(
    order_id: int,
    data: OrderCancel,
    user: User = Depends(waiter_or_admin),
    service: OrderService = Depends(
        get_order_service
    )
):
    order = service.get_order(order_id, user.restaurant_id)

    return service.cancel_order(
        order=order,
        user_id=user.id,
        reason=data.reason,
        operation_id=data.operation_id,
    )

# -------------------------
# Borrar item de orden
# -------------------------
@router.delete(
    "/{order_id}/items/{item_id}",
    response_model=OrderResponse,
    status_code=status.HTTP_200_OK,
    summary="Borrar item de orden",
    description="Borra el item especificado de la orden."
)
def delete_order_item(
    order_id: int,
    item_id: int,
    user: User = Depends(waiter_or_admin),
    service: OrderService = Depends(get_order_service)
):
    return service.delete_order_item(user.restaurant_id, order_id, item_id)

# -------------------------
# Borrar Pago
# -------------------------
@router.delete(
    "/payments/{payment_id}",
    status_code=status.HTTP_200_OK,
    summary="Borrar pago",
    description="Borra el pago especificado."
)
def delete_payment(
    payment_id: int,
    user: User = Depends(waiter_cashier_or_admin),
    service: OrderService = Depends(get_order_service)
):
    service.delete_payment(user.restaurant_id, payment_id)