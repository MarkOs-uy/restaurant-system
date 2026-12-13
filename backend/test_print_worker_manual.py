import unittest
import uuid

from datetime import datetime, timezone

from unittest.mock import Mock, patch

from sqlalchemy.exc import OperationalError

from app.models.enums import (
    KitchenTicketType,
    PrintJobStatus,
)

from app.domain.errors.base import DomainError

from app.domain.errors.error_codes import ErrorCode

from app.domain.printing.print_job_claim import (
    PrintJobClaim,
)

from app.schemas.kitchen_ticket import (
    KitchenTicketData,
    KitchenTicketItem,
)

from app.services.print_worker import PrintWorker

from app.infrastructure.printing.printer_factory import (
    PrinterFactory,
)

from app.infrastructure.printing.print_document import (
    PrintDocument,
    PrintLine,
)

from app.infrastructure.printing.exceptions import (
    PrinterConfigurationError,
    PrinterConnectionError,
    PrinterSendError,
    PrinterUnsupportedDriverError,
    PrinterNetworkPolicyError,
    PrinterBusyError,
    PrinterLockError,
)


# -------------------------------------------------------
# Crear reserva ficticia
# -------------------------------------------------------

def build_claim() -> PrintJobClaim:

    ticket = KitchenTicketData(
        restaurant_id=1,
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
                product_name="Milanesa napolitana",
                quantity=2,
                notes="Sin cebolla",
            ),
        ),
    )

    return PrintJobClaim(
        job_id=101,
        restaurant_id=1,
        printer_id=1,
        station_id=1,
        order_id=152,
        worker_id="TEST_WORKER",
        claim_token=uuid.uuid4(),
        attempt=1,
        max_attempts=6,
        ticket=ticket,
        reprint=False,
    )

class PrintWorkerTests(unittest.TestCase):

    def setUp(self):

        self.factory = Mock(
            spec=PrinterFactory
        )

        self.worker = PrintWorker(
            printer_factory=self.factory,
            worker_id="TEST_WORKER",
        )

        self.claim = build_claim()

        self.driver = Mock()

        self.document = PrintDocument(
            lines=(
                PrintLine(
                    text="MESA 7"
                ),
                PrintLine(
                    text="2 x Milanesa napolitana"
                ),
            )
        )

    # ---------------------------------------------------
    # Simular un error de conexión con PostgreSQL
    # ---------------------------------------------------

    @staticmethod
    def database_error():

        return OperationalError(
            "UPDATE print_jobs",
            {},
            Exception("Simulated database failure"),
        )

    # ---------------------------------------------------
    # Ejecutar intento con driver simulado
    # ---------------------------------------------------

    def process_with_driver(
        self,
        error=None,
    ):

        self.driver.print_document.side_effect = (
            error
        )

        with patch.object(
            self.worker,
            "_prepare_print",
            return_value=(
                self.driver,
                self.document,
            ),
        ):

            return self.worker._process_claim(
                self.claim
            )

    # ---------------------------------------------------
    # Simular error previo a la transmisión
    # ---------------------------------------------------

    def process_with_preparation_error(
        self,
        error,
    ):

        with patch.object(
            self.worker,
            "_prepare_print",
            side_effect=error,
        ):

            return self.worker._process_claim(
                self.claim
            )

    # 1. Impresión exitosa.

    def test_successful_print(self):

        result = self.process_with_driver()

        self.assertEqual(
            result.status,
            PrintJobStatus.SENT,
        )

        self.driver.print_document.assert_called_once_with(
            self.document,
            cut=True,
        )

    # 2. Fallo seguro de conexión.

    def test_connection_error(self):

        result = self.process_with_driver(
            PrinterConnectionError(
                "Connection timeout"
            )
        )

        self.assertEqual(
            result.status,
            PrintJobStatus.RETRY_WAIT,
        )

        self.assertEqual(
            result.error_code,
            ErrorCode.PRINTER_CONNECTION_FAILED.value,
        )

        self.driver.print_document.assert_called_once()

    # 3. Error durante el envío.

    def test_send_error(self):

        result = self.process_with_driver(
            PrinterSendError(
                "Connection interrupted"
            )
        )

        self.assertEqual(
            result.status,
            PrintJobStatus.UNCERTAIN,
        )

        self.driver.print_document.assert_called_once()

    # 4. Error de configuración.

    def test_configuration_error(self):

        result = self.process_with_preparation_error(
            PrinterConfigurationError(
                "Invalid printer configuration"
            )
        )

        self.assertEqual(
            result.status,
            PrintJobStatus.BLOCKED,
        )

        self.driver.print_document.assert_not_called()

    # 5. Política de seguridad.

    def test_network_policy_error(self):

        result = self.process_with_preparation_error(
            PrinterNetworkPolicyError(
                "Host not allowed"
            )
        )

        self.assertEqual(
            result.status,
            PrintJobStatus.BLOCKED,
        )

        self.assertEqual(
            result.error_code,
            ErrorCode.PRINTER_HOST_NOT_ALLOWED.value,
        )

        self.driver.print_document.assert_not_called()

    # 6. Driver no soportado.

    def test_unsupported_driver(self):

        result = self.process_with_preparation_error(
            PrinterUnsupportedDriverError(
                "Unsupported driver"
            )
        )

        self.assertEqual(
            result.status,
            PrintJobStatus.BLOCKED,
        )

        self.driver.print_document.assert_not_called()

    # 7. Impresora inactiva.

    def test_inactive_printer(self):

        result = self.process_with_preparation_error(
            DomainError(
                "Printer is inactive",
                code=ErrorCode.PRINTER_INACTIVE,
            )
        )

        self.assertEqual(
            result.status,
            PrintJobStatus.BLOCKED,
        )

        self.driver.print_document.assert_not_called()

    # 8. Impresora inexistente.

    def test_missing_printer(self):

        result = self.process_with_preparation_error(
            DomainError(
                "Printer not found",
                code=ErrorCode.PRINTER_NOT_FOUND,
            )
        )

        self.assertEqual(
            result.status,
            PrintJobStatus.FAILED,
        )

        self.driver.print_document.assert_not_called()

    # 9. Error inesperado antes del envío.

    def test_unexpected_preparation_error(self):

        result = self.process_with_preparation_error(
            RuntimeError(
                "Formatter unexpectedly failed"
            )
        )

        self.assertEqual(
            result.status,
            PrintJobStatus.FAILED,
        )

        self.driver.print_document.assert_not_called()

    # 10. Error inesperado durante la transmisión.

    def test_unexpected_transmission_error(self):

        result = self.process_with_driver(
            RuntimeError(
                "Unexpected driver failure"
            )
        )

        self.assertEqual(
            result.status,
            PrintJobStatus.UNCERTAIN,
        )

        self.driver.print_document.assert_called_once()

    # 11. Reserva perdida.

    def test_lost_claim(self):

        with (

            patch.object(
                self.worker,
                "_claim_next",
                return_value=self.claim,
            ),

            patch.object(
                self.worker,
                "_prepare_print",
                side_effect=DomainError(
                    "Claim lost",
                    code=ErrorCode.PRINT_JOB_CLAIM_LOST,
                ),
            ),

            patch.object(
                self.worker,
                "_persist_result",
            ) as persist_mock,

        ):

            self.assertTrue(
                self.worker.run_once()
            )

            self.driver.print_document.assert_not_called()

            persist_mock.assert_not_called()

    # 12. Error al persistir una impresión exitosa.

    def test_persistence_failure_no_duplicate(self):

        with (

            patch.object(
                self.worker,
                "_claim_next",
                return_value=self.claim,
            ) as claim_mock,

            patch.object(
                self.worker,
                "_prepare_print",
                return_value=(
                    self.driver,
                    self.document,
                ),
            ),

            patch.object(
                self.worker,
                "_persist_result",
                side_effect=[
                    self.database_error(),
                    None,
                ],
            ) as persist_mock,

        ):

            # Primer ciclo:
            # imprime, pero falla PostgreSQL.

            with self.assertRaises(OperationalError):

                self.worker.run_once()

            self.assertIsNotNone(
                self.worker._pending_result
            )

            self.driver.print_document.assert_called_once()

            # Segundo ciclo:
            # solamente persiste el resultado pendiente.

            self.assertTrue(
                self.worker.run_once()
            )

            self.assertIsNone(
                self.worker._pending_result
            )

            self.driver.print_document.assert_called_once()

            self.assertEqual(
                persist_mock.call_count,
                2,
            )

            self.assertEqual(
                persist_mock.call_args_list[0],
                persist_mock.call_args_list[1],
            )

            claim_mock.assert_called_once()

    # 13. PostgreSQL continúa sin responder.

    def test_repeated_persistence_failure(self):

        with (

            patch.object(
                self.worker,
                "_claim_next",
                return_value=self.claim,
            ) as claim_mock,

            patch.object(
                self.worker,
                "_prepare_print",
                return_value=(
                    self.driver,
                    self.document,
                ),
            ),

            patch.object(
                self.worker,
                "_persist_result",
                side_effect=self.database_error(),
            ) as persist_mock,

        ):

            for _ in range(3):

                with self.assertRaises(
                    OperationalError
                ):

                    self.worker.run_once()

            self.assertIsNotNone(
                self.worker._pending_result
            )

            self.driver.print_document.assert_called_once()

            claim_mock.assert_called_once()

            self.assertEqual(
                persist_mock.call_count,
                3,
            )

    # 14. Trabajador detenido.

    def test_stopped_worker(self):

        self.worker.stop()

        with patch.object(
            self.worker,
            "_claim_next",
        ) as claim_mock:

            self.assertFalse(
                self.worker.run_once()
            )

            claim_mock.assert_not_called()

    # 15. Cola vacía.

    def test_empty_queue(self):

        with (

            patch.object(
                self.worker,
                "_claim_next",
                return_value=None,
            ),

            patch.object(
                self.worker,
                "_prepare_print",
            ) as prepare_mock,

        ):

            self.assertFalse(
                self.worker.run_once()
            )

            prepare_mock.assert_not_called()

            self.driver.print_document.assert_not_called()

    # 16. Impresora físicamente ocupada.

    def test_busy_printer(self):

        result = self.process_with_driver(
            PrinterBusyError(
                "Printer is busy"
            )
        )

        self.assertEqual(
            result.status,
            PrintJobStatus.RETRY_WAIT,
        )

        self.assertEqual(
            result.error_code,
            ErrorCode.PRINTER_BUSY.value,
        )

    # 17. Fallo del mecanismo de bloqueo.

    def test_printer_lock_error(self):

        result = self.process_with_driver(
            PrinterLockError(
                "Could not acquire printer lock"
            )
        )

        self.assertEqual(
            result.status,
            PrintJobStatus.BLOCKED,
        )

        self.assertEqual(
            result.error_code,
            ErrorCode.PRINTER_LOCK_FAILED.value,
        )

    # -------------------------------------------------------
    # 18. Fallo de PostgreSQL antes de transmitir
    # -------------------------------------------------------

    def test_database_unavailable_preparing(self):

        result = self.process_with_preparation_error(
            self.database_error()
        )

        self.assertEqual(
            result.status,
            PrintJobStatus.RETRY_WAIT,
        )

        self.assertEqual(
            result.error_code,
            ErrorCode.PRINT_JOB_DATABASE_UNAVAILABLE.value,
        )

        self.driver.print_document.assert_not_called()

    # -------------------------------------------------------
    # 19. Fallo de configuración del bloqueo
    # -------------------------------------------------------

    def test_lock_error_during_preparation(self):

        result = self.process_with_preparation_error(
            PrinterLockError(
                "Simulated lock preparation failure"
            )
        )

        self.assertEqual(
            result.status,
            PrintJobStatus.BLOCKED,
        )

        self.assertEqual(
            result.error_code,
            ErrorCode.PRINTER_LOCK_FAILED.value,
        )

        self.driver.print_document.assert_not_called()

if __name__ == "__main__":

    unittest.main(verbosity=2)