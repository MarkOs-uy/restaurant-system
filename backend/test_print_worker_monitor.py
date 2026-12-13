import unittest

from unittest.mock import patch

from app.services.print_worker_monitor import (
    PrintWorkerMonitor,
)


class PrintWorkerMonitorTests(unittest.TestCase):

    def setUp(self):

        self.monitor = PrintWorkerMonitor(
            worker_id="MONITOR_TEST_WORKER"
        )

    # -------------------------------------------------------
    # 1. Monitor recién creado
    # -------------------------------------------------------

    def test_starting(self):

        state = self.monitor.snapshot(
            thread_alive=True
        )

        self.assertEqual(
            state["status"],
            "starting",
        )

    # -------------------------------------------------------
    # 2. Trabajador iniciado
    # -------------------------------------------------------

    def test_started(self):

        self.monitor.started()

        state = self.monitor.snapshot(
            thread_alive=True
        )

        self.assertEqual(state["status"], "ok")

        self.assertEqual(state["phase"], "idle")

        self.assertIsNotNone(
            state["started_at"]
        )

    # -------------------------------------------------------
    # 3. Trabajo en procesamiento
    # -------------------------------------------------------

    def test_processing(self):

        self.monitor.started()

        self.monitor.progress(
            phase="transmitting",
            job_id=123,
        )

        state = self.monitor.snapshot(True)

        self.assertEqual(
            state["phase"],
            "transmitting",
        )

        self.assertEqual(
            state["current_job_id"],
            123,
        )

        self.assertEqual(
            state["status"],
            "ok",
        )

    # -------------------------------------------------------
    # 4. Resultado pendiente de persistencia
    # -------------------------------------------------------

    def test_pending_result(self):

        self.monitor.started()

        self.monitor.progress(
            phase="persisting",
            job_id=123,
            pending_result=True,
        )

        state = self.monitor.snapshot(True)

        self.assertTrue(
            state["pending_result"]
        )

        self.assertEqual(
            state["current_job_id"],
            123,
        )

    # -------------------------------------------------------
    # 5. Fallos operativos consecutivos
    # -------------------------------------------------------

    def test_operational_errors(self):

        self.monitor.started()

        self.monitor.record_error(
            RuntimeError("Simulated error")
        )

        self.monitor.record_error(
            RuntimeError("Simulated error")
        )

        state = self.monitor.snapshot(True)

        self.assertEqual(
            state["status"],
            "degraded",
        )

        self.assertEqual(
            state["consecutive_errors"],
            2,
        )

        self.assertEqual(
            state["last_error_type"],
            "RuntimeError",
        )

    # -------------------------------------------------------
    # 6. Recuperación de un fallo operativo
    # -------------------------------------------------------

    def test_error_recovery(self):

        self.monitor.started()

        self.monitor.record_error(
            RuntimeError("Simulated error")
        )

        self.monitor.cycle_completed()

        state = self.monitor.snapshot(True)

        self.assertEqual(
            state["status"],
            "ok",
        )

        self.assertEqual(
            state["consecutive_errors"],
            0,
        )

        self.assertEqual(
            state["completed_cycles"],
            1,
        )

        # Conservar información del último error.

        self.assertIsNotNone(
            state["last_error_at"]
        )

    # -------------------------------------------------------
    # 7. Detectar falta de progreso
    # -------------------------------------------------------

    def test_stalled_worker(self):

        with patch(
            "app.services.print_worker_monitor.monotonic",
            return_value=100.0,
        ):

            self.monitor.started()

        with patch(
            "app.services.print_worker_monitor.monotonic",
            return_value=146.0,
        ):

            state = self.monitor.snapshot(True)

        self.assertEqual(
            state["status"],
            "stalled",
        )

        self.assertEqual(
            state["heartbeat_age_seconds"],
            46.0,
        )

    # -------------------------------------------------------
    # 8. Recuperar actividad después de una demora
    # -------------------------------------------------------

    def test_stalled_recovery(self):

        with patch(
            "app.services.print_worker_monitor.monotonic",
            return_value=100.0,
        ):

            self.monitor.started()

        with patch(
            "app.services.print_worker_monitor.monotonic",
            return_value=150.0,
        ):

            self.assertEqual(
                self.monitor.snapshot(True)["status"],
                "stalled",
            )

            self.monitor.progress(
                phase="claiming"
            )

            self.assertEqual(
                self.monitor.snapshot(True)["status"],
                "ok",
            )

    # -------------------------------------------------------
    # 9. Hilo desaparecido
    # -------------------------------------------------------

    def test_dead_thread(self):

        self.monitor.started()

        state = self.monitor.snapshot(
            thread_alive=False
        )

        self.assertEqual(
            state["status"],
            "error",
        )

    # -------------------------------------------------------
    # 10. Trabajador detenido
    # -------------------------------------------------------

    def test_stopped(self):

        self.monitor.started()

        self.monitor.stopped()

        state = self.monitor.snapshot(False)

        self.assertEqual(
            state["phase"],
            "stopped",
        )

        self.assertEqual(
            state["status"],
            "error",
        )

        self.assertIsNone(
            state["current_job_id"]
        )


if __name__ == "__main__":

    unittest.main(verbosity=2)