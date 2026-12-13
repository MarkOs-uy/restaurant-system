import unittest

from threading import Thread, Event

from unittest.mock import Mock, patch

from time import monotonic, sleep

from app.services.print_worker import PrintWorker

from app.infrastructure.printing.printer_factory import (
    PrinterFactory,
)


def wait_until(
    condition,
    timeout: float = 5.0,
):

    deadline = monotonic() + timeout

    while monotonic() < deadline:

        if condition():

            return True

        sleep(0.01)

    return bool(condition())


class PrintWorkerLifecycleTests(unittest.TestCase):

    def setUp(self):

        self.factory = Mock(
            spec=PrinterFactory
        )

        self.worker = PrintWorker(
            printer_factory=self.factory,
            worker_id="LIFECYCLE_TEST_WORKER",
        )

        # Reducir intervalos exclusivamente
        # durante las pruebas.

        self.worker.POLL_INTERVAL = 0.02

        self.worker.ERROR_POLL_INTERVAL = 0.02

        self.thread = None

        self.addCleanup(
            self.stop_worker
        )

    # -------------------------------------------------------
    # Iniciar trabajador
    # -------------------------------------------------------

    def start_worker(self):

        self.thread = Thread(
            target=self.worker.run,
            name="TestPrintWorker",
            daemon=False,
        )

        self.thread.start()

    # -------------------------------------------------------
    # Detener trabajador
    # -------------------------------------------------------

    def stop_worker(self):

        self.worker.stop()

        if self.thread is not None:

            self.thread.join(timeout=5)

            self.assertFalse(
                self.thread.is_alive(),
                "El trabajador no se detuvo",
            )

    # -------------------------------------------------------
    # Consultar estado
    # -------------------------------------------------------

    def snapshot(self):

        return self.worker.monitor.snapshot(
            thread_alive=(
                self.thread is not None
                and self.thread.is_alive()
            )
        )

    # -------------------------------------------------------
    # 1. Inicio automático y polling
    # -------------------------------------------------------

    def test_automatic_polling(self):

        with patch.object(
            self.worker,
            "_claim_next",
            return_value=None,
        ) as claim_mock:

            self.start_worker()

            try:

                self.assertTrue(
                    wait_until(
                        lambda: claim_mock.call_count >= 3
                    )
                )

                self.assertEqual(
                    self.snapshot()["status"],
                    "ok",
                )

                self.assertGreaterEqual(
                    self.snapshot()["completed_cycles"],
                    1,
                )

            finally:

                self.stop_worker()

    # -------------------------------------------------------
    # 2. Apagado normal con cola vacía
    # -------------------------------------------------------

    def test_graceful_idle_shutdown(self):

        with patch.object(
            self.worker,
            "_claim_next",
            return_value=None,
        ) as claim_mock:

            self.start_worker()

            self.assertTrue(
                wait_until(
                    lambda: claim_mock.call_count > 0
                )
            )

            self.stop_worker()

            calls = claim_mock.call_count

            self.assertEqual(
                self.snapshot()["phase"],
                "stopped",
            )

            self.assertFalse(
                self.thread.is_alive()
            )

            self.assertEqual(
                claim_mock.call_count,
                calls,
            )

    # -------------------------------------------------------
    # 3. Apagado mientras procesa un trabajo
    # -------------------------------------------------------

    def test_shutdown_during_processing(self):

        entered = Event()

        release = Event()

        completed = Event()

        def simulated_cycle():

            entered.set()

            if not release.wait(timeout=5):

                raise TimeoutError(
                    "Test did not release cycle"
                )

            completed.set()

            return True

        with patch.object(
            self.worker,
            "run_once",
            side_effect=simulated_cycle,
        ) as run_mock:

            self.start_worker()

            try:

                self.assertTrue(
                    entered.wait(timeout=5)
                )

                self.worker.stop()

                # La solicitud de detención no debe
                # interrumpir el trabajo actual.

                self.assertTrue(
                    self.thread.is_alive()
                )

                self.assertFalse(
                    completed.is_set()
                )

            finally:

                release.set()

                self.stop_worker()

            self.assertTrue(
                completed.is_set()
            )

            run_mock.assert_called_once()

    # -------------------------------------------------------
    # 4. Fallo operativo y recuperación
    # -------------------------------------------------------

    def test_loop_error_recovery(self):

        failure_detected = Event()

        allow_recovery = Event()

        calls = 0

        def simulated_cycle():

            nonlocal calls

            calls += 1

            if calls == 1:

                raise RuntimeError(
                    "Simulated loop failure"
                )

            failure_detected.set()

            if not allow_recovery.wait(timeout=5):

                raise TimeoutError(
                    "Test did not allow recovery"
                )

            return False

        with patch.object(
            self.worker,
            "run_once",
            side_effect=simulated_cycle,
        ):

            self.start_worker()

            try:

                self.assertTrue(
                    failure_detected.wait(timeout=5)
                )

                state = self.snapshot()

                self.assertEqual(
                    state["status"],
                    "degraded",
                )

                self.assertEqual(
                    state["consecutive_errors"],
                    1,
                )

                allow_recovery.set()

                self.assertTrue(
                    wait_until(
                        lambda: (
                            self.snapshot()["status"]
                            == "ok"
                        )
                    )
                )

            finally:

                allow_recovery.set()

                self.stop_worker()

    # -------------------------------------------------------
    # 5. Heartbeat continúa avanzando
    # -------------------------------------------------------

    def test_heartbeat_progress(self):

        with patch.object(
            self.worker,
            "_claim_next",
            return_value=None,
        ):

            self.start_worker()

            try:

                self.assertTrue(
                    wait_until(
                        lambda: (
                            self.snapshot()["completed_cycles"]
                            >= 2
                        )
                    )
                )

                first = self.snapshot()

                self.assertTrue(
                    wait_until(
                        lambda: (
                            self.snapshot()["completed_cycles"]
                            > first["completed_cycles"]
                        )
                    )
                )

                second = self.snapshot()

                self.assertGreater(
                    second["last_heartbeat_at"],
                    first["last_heartbeat_at"],
                )

            finally:

                self.stop_worker()


if __name__ == "__main__":

    unittest.main(verbosity=2)