import os
import sys
import subprocess
import unittest

from pathlib import Path

from tempfile import TemporaryDirectory

from concurrent.futures import ThreadPoolExecutor

from unittest.mock import Mock

from app.infrastructure.printing.printer_lock import (
    PrinterLock,
)

from app.infrastructure.printing.locked_printer_driver import (
    LockedPrinterDriver,
)

from app.infrastructure.printing.print_document import (
    PrintDocument,
    PrintLine,
)

from app.infrastructure.printing.exceptions import (
    PrinterBusyError,
    PrinterConnectionError,
    PrinterSendError,
)


HOST = "192.168.1.151"

PORT = 9100

BACKEND_DIR = Path(__file__).resolve().parent


class PrinterLockTests(unittest.TestCase):

    def setUp(self):

        self.temp_dir = TemporaryDirectory()

        self.addCleanup(
            self.temp_dir.cleanup
        )

        self.lock = PrinterLock(
            self.temp_dir.name
        )

        self.driver = Mock()

        self.locked_driver = LockedPrinterDriver(
            driver=self.driver,
            printer_lock=self.lock,
            host=HOST,
            port=PORT,
        )

        self.document = PrintDocument(
            lines=(
                PrintLine(text="MESA 1"),
                PrintLine(text="2 x Milanesa"),
            ),
        )

    # ---------------------------------------------------
    # 1. Adquirir y liberar bloqueo
    # ---------------------------------------------------

    def test_acquire_and_release(self):

        with self.lock.acquire(HOST, PORT):

            pass

        with self.lock.acquire(HOST, PORT):

            pass

    # ---------------------------------------------------
    # 2. Rechazar segundo acceso al mismo destino
    # ---------------------------------------------------

    def test_same_endpoint(self):

        other_lock = PrinterLock(
            self.temp_dir.name
        )

        with self.lock.acquire(HOST, PORT):

            with self.assertRaises(PrinterBusyError):

                with other_lock.acquire(HOST, PORT):

                    self.fail(
                        "Unexpected lock acquisition"
                    )

    # ---------------------------------------------------
    # 3. Diferentes impresoras son independientes
    # ---------------------------------------------------

    def test_different_hosts(self):

        with self.lock.acquire(HOST, PORT):

            with self.lock.acquire(
                "192.168.1.152",
                PORT,
            ):

                pass

    # ---------------------------------------------------
    # 4. Diferentes puertos son independientes
    # ---------------------------------------------------

    def test_different_ports(self):

        with self.lock.acquire(HOST, PORT):

            with self.lock.acquire(
                HOST,
                9101,
            ):

                pass

    # ---------------------------------------------------
    # 5. Liberación después de una excepción
    # ---------------------------------------------------

    def test_release_on_exception(self):

        with self.assertRaises(RuntimeError):

            with self.lock.acquire(HOST, PORT):

                raise RuntimeError(
                    "Simulated failure"
                )

        with self.lock.acquire(HOST, PORT):

            pass

    # ---------------------------------------------------
    # 6. Exclusión entre hilos
    # ---------------------------------------------------

    def test_thread_exclusivity(self):

        def try_acquire():

            with self.lock.acquire(HOST, PORT):

                return True

        with self.lock.acquire(HOST, PORT):

            with ThreadPoolExecutor(
                max_workers=1
            ) as executor:

                future = executor.submit(
                    try_acquire
                )

                with self.assertRaises(
                    PrinterBusyError
                ):

                    future.result(timeout=10)

    # ---------------------------------------------------
    # 7. El decorador imprime texto correctamente
    # ---------------------------------------------------

    def test_print_text(self):

        self.locked_driver.print_text(
            "TEST",
            cut=True,
        )

        self.driver.print_text.assert_called_once_with(
            "TEST",
            cut=True,
        )

    # ---------------------------------------------------
    # 8. El decorador imprime documentos correctamente
    # ---------------------------------------------------

    def test_print_document(self):

        self.locked_driver.print_document(
            self.document,
            cut=True,
        )

        self.driver.print_document.assert_called_once_with(
            self.document,
            cut=True,
        )

    # ---------------------------------------------------
    # 9. Impedir impresión si el destino está ocupado
    # ---------------------------------------------------

    def test_busy_prevents_printing(self):

        with self.lock.acquire(HOST, PORT):

            with self.assertRaises(PrinterBusyError):

                self.locked_driver.print_document(
                    self.document
                )

        self.driver.print_document.assert_not_called()

    # ---------------------------------------------------
    # 10. Liberar después de un error de conexión
    # ---------------------------------------------------

    def test_connection_failure(self):

        self.driver.print_document.side_effect = (
            PrinterConnectionError(
                "Simulated connection failure"
            )
        )

        with self.assertRaises(
            PrinterConnectionError
        ):

            self.locked_driver.print_document(
                self.document
            )

        with self.lock.acquire(HOST, PORT):

            pass

    # ---------------------------------------------------
    # 11. Liberar después de un error de transmisión
    # ---------------------------------------------------

    def test_send_failure(self):

        self.driver.print_document.side_effect = (
            PrinterSendError(
                "Simulated transmission failure"
            )
        )

        with self.assertRaises(
            PrinterSendError
        ):

            self.locked_driver.print_document(
                self.document
            )

        with self.lock.acquire(HOST, PORT):

            pass

    # ---------------------------------------------------
    # 12. Exclusión entre procesos independientes
    # ---------------------------------------------------

    def test_process_exclusivity(self):

        child_code = """
import os

from app.infrastructure.printing.printer_lock import (
    PrinterLock,
)

from app.infrastructure.printing.exceptions import (
    PrinterBusyError,
)

lock = PrinterLock(
    os.environ["TEST_LOCK_DIR"]
)

try:

    with lock.acquire("192.168.1.151", 9100):

        raise SystemExit(0)

except PrinterBusyError:

    raise SystemExit(42)
"""

        env = {
            **os.environ,
            "TEST_LOCK_DIR": self.temp_dir.name,
        }

        with self.lock.acquire(HOST, PORT):

            result = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    child_code,
                ],
                cwd=BACKEND_DIR,
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )

            self.assertEqual(
                result.returncode,
                42,
                result.stderr,
            )

        # Una vez liberado, el hijo puede adquirirlo.

        result = subprocess.run(
            [
                sys.executable,
                "-c",
                child_code,
            ],
            cwd=BACKEND_DIR,
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
        )

        self.assertEqual(
            result.returncode,
            0,
            result.stderr,
        )

    # ---------------------------------------------------
    # 13. Liberación tras caída abrupta del propietario
    # ---------------------------------------------------

    def test_process_crash(self):

        child_code = """
import os

from app.infrastructure.printing.printer_lock import (
    PrinterLock,
)

lock = PrinterLock(
    os.environ["TEST_LOCK_DIR"]
)

with lock.acquire("192.168.1.151", 9100):

    print("LOCK ACQUIRED", flush=True)

    os._exit(99)
"""

        result = subprocess.run(
            [
                sys.executable,
                "-c",
                child_code,
            ],
            cwd=BACKEND_DIR,

            env={
                **os.environ,
                "TEST_LOCK_DIR": self.temp_dir.name,
            },

            capture_output=True,
            text=True,
            timeout=15,
        )

        self.assertEqual(
            result.returncode,
            99,
            result.stderr,
        )

        self.assertIn(
            "LOCK ACQUIRED",
            result.stdout,
        )

        # El sistema operativo debe haber liberado
        # el bloqueo del proceso desaparecido.

        with self.lock.acquire(HOST, PORT):

            pass


    # ---------------------------------------------------
    # 14. Exclusividad de configuración
    # ---------------------------------------------------

    def test_configuration_exclusivity(self):

        other_lock = PrinterLock(
            self.temp_dir.name
        )

        with self.lock.acquire_configuration(1):

            with self.assertRaises(PrinterBusyError):

                with other_lock.acquire_configuration(1):

                    self.fail(
                        "Unexpected configuration access"
                    )

        # Después de liberar, debe estar disponible.

        with other_lock.acquire_configuration(1):

            pass

    # ---------------------------------------------------
    # 15. Configuraciones independientes
    # ---------------------------------------------------

    def test_independent_configurations(self):

        with self.lock.acquire_configuration(1):

            with self.lock.acquire_configuration(2):

                pass

    # ---------------------------------------------------
    # 16. Independencia entre tipos de bloqueo
    # ---------------------------------------------------

    def test_configuration_and_physical_lock(self):

        with self.lock.acquire_configuration(1):

            with self.lock.acquire(HOST, PORT):

                pass


if __name__ == "__main__":

    unittest.main(verbosity=2)