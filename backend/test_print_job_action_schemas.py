import unittest

from uuid import uuid4

from pydantic import ValidationError

from app.models.enums import PrintJobStatus

from app.schemas.print_job_action import (
    PrintJobActionRequest,
    PrintJobUnblockRequest,
    PrintJobRetryRequest,
    PrintJobRetryUncertainRequest,
)


class PrintJobActionSchemaTests(unittest.TestCase):

    def setUp(self):

        self.valid_data = {

            "operation_id": uuid4(),

            "reason": "Prueba administrativa",

            "expected_status": PrintJobStatus.FAILED,

            "expected_attempts": 6,

            "expected_started_at": None,

            "expected_last_action_id": None,
        }

    def test_valid_request(self):

        request = PrintJobActionRequest(
            **self.valid_data
        )

        self.assertEqual(
            request.expected_attempts,
            6,
        )

    def test_reason_validation(self):

        for reason in (
            "",
            "     ",
            "\t\n",
            "A" * 1001,
        ):

            with self.subTest(reason=reason):

                with self.assertRaises(
                    ValidationError
                ):

                    PrintJobActionRequest(
                        **{
                            **self.valid_data,
                            "reason": reason,
                        }
                    )

    def test_additional_attempts_validation(self):

        for attempts in (
            0,
            -1,
            21,
            True,
            "6",
        ):

            with self.subTest(attempts=attempts):

                with self.assertRaises(
                    ValidationError
                ):

                    PrintJobRetryRequest(
                        **self.valid_data,

                        additional_attempts=attempts,
                    )

    def test_unblock_optional_attempts(self):

        request = PrintJobUnblockRequest(
            **self.valid_data
        )

        self.assertIsNone(
            request.additional_attempts
        )

    def test_duplicate_risk_required(self):

        with self.assertRaises(
            ValidationError
        ):

            PrintJobRetryUncertainRequest(
                **self.valid_data
            )

    def test_duplicate_risk_strict_boolean(self):

        with self.assertRaises(
            ValidationError
        ):

            PrintJobRetryUncertainRequest(
                **self.valid_data,

                duplicate_risk_acknowledged="true",
            )

    def test_forbidden_fields(self):

        for field in (
            "actor_id",
            "restaurant_id",
            "authorized_resend",
            "resulting_status",
            "max_attempts",
        ):

            with self.subTest(field=field):

                with self.assertRaises(
                    ValidationError
                ):

                    PrintJobActionRequest(
                        **{
                            **self.valid_data,
                            field: 1,
                        }
                    )

    def test_expected_state_required(self):

        for field in (
            "expected_status",
            "expected_attempts",
            "expected_started_at",
            "expected_last_action_id",
        ):

            values = self.valid_data.copy()

            del values[field]

            with self.subTest(field=field):

                with self.assertRaises(
                    ValidationError
                ):

                    PrintJobActionRequest(
                        **values
                    )

    def test_naive_datetime_rejected(self):

        with self.assertRaises(
            ValidationError
        ):

            PrintJobActionRequest(
                **{
                    **self.valid_data,

                    "expected_started_at":
                        "2026-12-12T15:30:00",
                }
            )


if __name__ == "__main__":

    unittest.main(verbosity=2)