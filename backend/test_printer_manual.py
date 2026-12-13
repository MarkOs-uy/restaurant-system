import app.models
import time

from app.db.session import SessionLocal

from app.domain.printers.printer_service import (
    PrinterService,
)

from app.infrastructure.printing.printer_factory import (
    PrinterFactory,
)

from app.infrastructure.printing.network_policy import (
    PrinterNetworkPolicy,
)

from app.infrastructure.printing.drivers.escpos_network_printer import (
    EscPosNetworkPrinter,
)

RESTAURANT_ID = 1
PRINTER_ID = 1


def main():

    with SessionLocal() as db:

        service = PrinterService(db)

        printer = service.get_printer(
            restaurant_id=RESTAURANT_ID,
            printer_id=PRINTER_ID,
        )

        if not printer.active:
            raise RuntimeError("La impresora está inactiva")

        policy = PrinterNetworkPolicy.from_env()

        factory = PrinterFactory(
            network_policy=policy,
        )

        driver = factory.create(printer)

        print("Impresora:", printer.name)
        print("Host:", printer.host)
        print("Puerto:", printer.port)
        print("Codificación:", printer.encoding)
        print("Tabla ESC/POS:", printer.escpos_code_page)

    # La sesión de PostgreSQL ya está cerrada.
    # El driver contiene toda la configuración necesaria.

    text = "\n".join([
        "MARCHA - PRUEBA DE INTEGRACION",
        "--------------------------------",
        "Configuración desde PostgreSQL",
        "PrinterService OK",
        "PrinterNetworkPolicy OK",
        "PrinterFactory OK",
        "EscPosNetworkPrinter OK",
        "--------------------------------",
        "Café con leche",
        "Milanesa con puré",
        "Ñoquis con salsa",
        "Piñones",
        "á é í ó ú ü",
        "Á É Í Ó Ú Ü",
        "¿Qué desea comer?",
        "¡Buen provecho!",
        "--------------------------------",
        "FIN DE PRUEBA",
    ])

    # Driver instanciado manualmente
    manual_driver = EscPosNetworkPrinter(
        host="192.168.1.151",
        port=9100,
        encoding="cp850",
        escpos_code_page=2,
        supports_cut=True,
        disable_multibyte_mode=printer.disable_multibyte_mode,
    )

    # Texto idéntico para ambos drivers
    test_text = "Café, puré, Ñoquis, ¿Qué tal?, ¡Excelente!"

    # Construir ambos payloads
    payload_manual = manual_driver._build_payload(test_text)
    payload_factory = driver._build_payload(test_text)

    print("CONFIGURACION MANUAL:")
    print(vars(manual_driver))

    print("CONFIGURACION FACTORY:")
    print(vars(driver))

    print("PAYLOAD MANUAL:")
    print(payload_manual.hex(" "))

    print("PAYLOAD FACTORY:")
    print(payload_factory.hex(" "))

    print("PAYLOADS IDENTICOS:", payload_manual == payload_factory)

    print(
        "Desactivar modo multibyte:",
        printer.disable_multibyte_mode
    )

    '''
    manual_driver.print_text(
        "DRIVER MANUAL\n" + test_text
    )

    time.sleep(5)

    driver.print_text(
        "DRIVER FACTORY\n" + test_text
    )
    '''

    driver.print_text(text)

    print("Datos enviados correctamente")


if __name__ == "__main__":
    main()