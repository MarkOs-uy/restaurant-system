from unittest.mock import Mock, patch

from app.infrastructure.printing.print_retry import (
    print_with_retry,
)

from app.infrastructure.printing.exceptions import (
    PrinterConnectionError,
    PrinterSendError,
)


# -------------------------------------------------------
# Prueba 1: impresión exitosa al primer intento
# -------------------------------------------------------

driver = Mock()

with patch(
    "app.infrastructure.printing.print_retry.time.sleep"
) as sleep_mock:

    attempts = print_with_retry(
        driver,
        "Prueba 1",
    )

    assert attempts == 1
    assert driver.print_text.call_count == 1

    sleep_mock.assert_not_called()

print("Prueba 1 OK: éxito al primer intento")


# -------------------------------------------------------
# Prueba 2: falla inicialmente y luego funciona
# -------------------------------------------------------

driver = Mock()

driver.print_text.side_effect = [
    PrinterConnectionError("Timeout"),
    None,
]

with patch(
    "app.infrastructure.printing.print_retry.time.sleep"
) as sleep_mock:

    attempts = print_with_retry(
        driver,
        "Prueba 2",
    )

    assert attempts == 2
    assert driver.print_text.call_count == 2

    sleep_mock.assert_called_once_with(1.0)

print("Prueba 2 OK: éxito al segundo intento")


# -------------------------------------------------------
# Prueba 3: fallan los tres intentos
# -------------------------------------------------------

driver = Mock()

driver.print_text.side_effect = (
    PrinterConnectionError("Timeout")
)

with patch(
    "app.infrastructure.printing.print_retry.time.sleep"
) as sleep_mock:

    try:

        print_with_retry(
            driver,
            "Prueba 3",
        )

    except PrinterConnectionError:

        assert driver.print_text.call_count == 3

        delays = [
            call.args[0]
            for call in sleep_mock.call_args_list
        ]

        assert delays == [1.0, 2.0]

        print("Prueba 3 OK: tres intentos fallidos")

    else:

        raise AssertionError(
            "Se esperaba PrinterConnectionError"
        )


# -------------------------------------------------------
# Prueba 4: falla durante el envío
# -------------------------------------------------------

driver = Mock()

driver.print_text.side_effect = (
    PrinterSendError("Transmission failed")
)

with patch(
    "app.infrastructure.printing.print_retry.time.sleep"
) as sleep_mock:

    try:

        print_with_retry(
            driver,
            "Prueba 4",
        )

    except PrinterSendError:

        assert driver.print_text.call_count == 1

        sleep_mock.assert_not_called()

        print("Prueba 4 OK: no se reintenta un envío incierto")

    else:

        raise AssertionError(
            "Se esperaba PrinterSendError"
        )


print("")
print("TODAS LAS PRUEBAS SUPERADAS")