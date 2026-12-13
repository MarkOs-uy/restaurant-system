from datetime import datetime, timezone

import app.models

from app.db.session import SessionLocal

from app.models.enums import KitchenTicketType

from app.schemas.kitchen_ticket import (
    KitchenTicketData,
    KitchenTicketItem,
)

from app.domain.printers.printer_service import (
    PrinterService,
)

from app.infrastructure.printing.command_formatter import (
    CommandFormatter,
)

from app.infrastructure.printing.printer_factory import (
    PrinterFactory,
)

from app.infrastructure.printing.network_policy import (
    PrinterNetworkPolicy,
)

from app.infrastructure.printing.print_retry import (
    print_document_with_retry,
)


RESTAURANT_ID = 1

PRINTER_ID = 1


def main():

    # -------------------------------------------------------
    # Construir instantánea ficticia
    # -------------------------------------------------------

    ticket = KitchenTicketData(
        restaurant_id=RESTAURANT_ID,
        restaurant_name="Marcha",
        order_id=152,
        table_number=7,
        station_id=1,
        station_name="Cocina",
        ticket_type=KitchenTicketType.NEW_ORDER,
        sent_at=datetime.now(timezone.utc),
        sent_by_id=1,
        sent_by_username="mozo1",
        items=(
            KitchenTicketItem(
                order_item_id=1,
                product_name = (
                    "Milanesa de pollo napolitana completa "
                    "acompañada de papas fritas y ensalada mixta"
                ),
                quantity=2,
                notes = (
                    "Sin cebolla, sin tomate, agregar aceitunas, "
                    "servir las papas en un plato separado"
                ),
            ),
            KitchenTicketItem(
                order_item_id=2,
                product_name="Papas fritas",
                quantity=1,
            ),
            KitchenTicketItem(
                order_item_id=3,
                product_name="Ñoquis con salsa",
                quantity=3,
                notes="Sin queso",
            ),
        ),
    )

    # -------------------------------------------------------
    # Comprobar serialización de la instantánea
    # -------------------------------------------------------

    payload = ticket.model_dump(mode="json")

    restored_ticket = KitchenTicketData.model_validate(
        payload
    )

    assert restored_ticket == ticket

    print("Serialización JSON OK")
    '''
    restored_ticket = KitchenTicketData.model_validate({
        **payload,
        "ticket_type": "CANCELLATION",
        "items": [
            {
                "order_item_id": 1,
                "product_name": "Milanesa napolitana",
                "quantity": 2,
                "notes": "Sin cebolla",
                "cancellation_reason": "Error en el pedido",
            }
        ],
    })
    '''

    # -------------------------------------------------------
    # Recuperar impresora desde PostgreSQL
    # -------------------------------------------------------

    with SessionLocal() as db:

        service = PrinterService(db)

        printer = service.get_printer(
            restaurant_id=RESTAURANT_ID,
            printer_id=PRINTER_ID,
        )

        if not printer.active:

            raise RuntimeError(
                "La impresora está inactiva"
            )

        policy = PrinterNetworkPolicy.from_env()

        factory = PrinterFactory(
            network_policy=policy,
        )

        driver = factory.create(printer)

        formatter = CommandFormatter(
            chars_per_line=printer.chars_per_line,
            timezone_name="America/Montevideo",
        )

        document = formatter.format(
            restored_ticket,
            reprint=True,
        )

        print("Impresora:", printer.name)

        print("Ancho:", printer.chars_per_line)

        for line in document.lines:

            limit = (
                formatter.width // 2
                if line.size.value == "DOUBLE"
                else formatter.width
            )

            assert len(line.text) <= limit, (
                f"Línea demasiado larga: {line.text}"
            )

        print("Ancho de todas las líneas OK")

    # -------------------------------------------------------
    # Mostrar comanda en consola
    # -------------------------------------------------------

    print(document.to_plain_text())

    # -------------------------------------------------------
    # Imprimir físicamente
    # -------------------------------------------------------

    attempts = print_document_with_retry(
        driver=driver,
        document=document,
    )

    print("Datos enviados correctamente")

    print("Cantidad de intentos:", attempts)

if __name__ == "__main__":
    main()