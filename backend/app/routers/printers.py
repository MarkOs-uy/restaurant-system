"""
Endpoints para la gestión de impresoras.

Todas las operaciones trabajan únicamente sobre el
restaurante autenticado y requieren permisos de administrador.
"""

from fastapi import (
    APIRouter,
    status,
    Depends,
    Query,
)

from app.dependencies.roles import admin_only

from app.domain.printers.dependencies import get_printer_service
from app.domain.printers.printer_service import PrinterService

from app.models.user import User

from app.schemas.printer import (
    PrinterCreate,
    PrinterResponse,
    PrinterUpdate,
    PrinterTestResponse,
)


router = APIRouter(
    prefix="/printers",
    tags=["printers"]
)


# ----------------------------------------------------------------------------------------------------
# Crear impresora
# ----------------------------------------------------------------------------------------------------

@router.post(
    "/",
    response_model=PrinterResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Crear impresora",
    description=(
        "Crea una nueva impresora para el "
        "restaurante autenticado."
    )
)
def create_printer(
    data: PrinterCreate,
    user: User = Depends(admin_only),
    service: PrinterService = Depends(get_printer_service)
):
    return service.create_printer(
        user.restaurant_id,
        data
    )


# ----------------------------------------------------------------------------------------------------
# Realizar prueba de impresión
# ----------------------------------------------------------------------------------------------------

@router.post(
    "/{printer_id}/test",
    response_model=PrinterTestResponse,
    status_code=status.HTTP_200_OK,
    summary="Realizar prueba de impresión",
    description=(
        "Envía un ticket de diagnóstico a la impresora. "
        "Reintenta automáticamente los errores de conexión. "
        "No garantiza la confirmación física de la impresión."
    )
)
def test_printer(
    printer_id: int,
    user: User = Depends(admin_only),
    service: PrinterService = Depends(get_printer_service)
):
    return service.test_print(
        user.restaurant_id,
        printer_id,
    )


# ----------------------------------------------------------------------------------------------------
# Listar impresoras
# ----------------------------------------------------------------------------------------------------

@router.get(
    "/",
    response_model=list[PrinterResponse],
    status_code=status.HTTP_200_OK,
    summary="Listar impresoras",
    description=(
        "Devuelve las impresoras del restaurante autenticado. "
        "Permite filtrar por estado activo o inactivo."
    )
)
def list_printers(
    active: bool | None = Query(default=None),
    user: User = Depends(admin_only),
    service: PrinterService = Depends(get_printer_service)
):
    return service.list_printers(
        user.restaurant_id,
        active
    )


# ----------------------------------------------------------------------------------------------------
# Listar impresoras activas
# ----------------------------------------------------------------------------------------------------

@router.get(
    "/active",
    response_model=list[PrinterResponse],
    status_code=status.HTTP_200_OK,
    summary="Listar impresoras activas",
    description=(
        "Devuelve únicamente las impresoras activas "
        "del restaurante autenticado."
    )
)
def list_active_printers(
    user: User = Depends(admin_only),
    service: PrinterService = Depends(get_printer_service)
):
    return service.list_printers(
        user.restaurant_id,
        active=True
    )


# ----------------------------------------------------------------------------------------------------
# Obtener impresora
# ----------------------------------------------------------------------------------------------------

@router.get(
    "/{printer_id}",
    response_model=PrinterResponse,
    status_code=status.HTTP_200_OK,
    summary="Obtener impresora",
    description=(
        "Devuelve una impresora específica "
        "del restaurante autenticado."
    )
)
def get_printer(
    printer_id: int,
    user: User = Depends(admin_only),
    service: PrinterService = Depends(get_printer_service)
):
    return service.get_printer(
        user.restaurant_id,
        printer_id
    )


# ----------------------------------------------------------------------------------------------------
# Actualizar impresora
# ----------------------------------------------------------------------------------------------------

@router.patch(
    "/{printer_id}",
    response_model=PrinterResponse,
    status_code=status.HTTP_200_OK,
    summary="Actualizar impresora",
    description=(
        "Actualiza parcialmente la configuración de una "
        "impresora del restaurante autenticado."
    )
)
def update_printer(
    printer_id: int,
    data: PrinterUpdate,
    user: User = Depends(admin_only),
    service: PrinterService = Depends(get_printer_service)
):
    return service.update_printer(
        user.restaurant_id,
        printer_id,
        data
    )


# ----------------------------------------------------------------------------------------------------
# Activar impresora
# ----------------------------------------------------------------------------------------------------

@router.patch(
    "/{printer_id}/activate",
    response_model=PrinterResponse,
    status_code=status.HTTP_200_OK,
    summary="Activar impresora",
    description=(
        "Activa una impresora del restaurante autenticado."
    )
)
def activate_printer(
    printer_id: int,
    user: User = Depends(admin_only),
    service: PrinterService = Depends(get_printer_service)
):
    return service.activate_printer(
        user.restaurant_id,
        printer_id
    )


# ----------------------------------------------------------------------------------------------------
# Desactivar impresora
# ----------------------------------------------------------------------------------------------------

@router.patch(
    "/{printer_id}/deactivate",
    response_model=PrinterResponse,
    status_code=status.HTTP_200_OK,
    summary="Desactivar impresora",
    description=(
        "Desactiva una impresora sin eliminar su "
        "configuración ni sus asociaciones con estaciones."
    )
)
def deactivate_printer(
    printer_id: int,
    user: User = Depends(admin_only),
    service: PrinterService = Depends(get_printer_service)
):
    return service.deactivate_printer(
        user.restaurant_id,
        printer_id
    )