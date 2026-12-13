import unittest

from app.infrastructure.printing.print_document import (
    PrintDocument,
    PrintLine,
)

from app.infrastructure.printing.resend_notice import (
    add_authorized_resend_notice,
)


class PrintResendNoticeTests(unittest.TestCase):

    def setUp(self):

        self.original = PrintDocument(
            lines=(
                PrintLine(
                    text="MESA 22",
                    bold=True,
                ),

                PrintLine(
                    text="2 x Milanesa",
                ),

                PrintLine(
                    text="SIN SAL",
                    bold=True,
                ),
            ),
        )

    # ---------------------------------------------------
    # 1. Agregar advertencia
    # ---------------------------------------------------

    def test_notice_present(self):

        document = add_authorized_resend_notice(
            self.original,
            chars_per_line=48,
        )

        text = document.to_plain_text()

        self.assertIn(
            "REENVÍO AUTORIZADO",
            text,
        )

        self.assertIn(
            "POSIBLE IMPRESIÓN DUPLICADA",
            text,
        )

    # ---------------------------------------------------
    # 2. La advertencia precede a la comanda
    # ---------------------------------------------------

    def test_notice_precedes_document(self):

        document = add_authorized_resend_notice(
            self.original,
            chars_per_line=48,
        )

        text = document.to_plain_text()

        self.assertLess(
            text.index("REENVÍO AUTORIZADO"),
            text.index("MESA 22"),
        )

    # ---------------------------------------------------
    # 3. Conservar líneas originales
    # ---------------------------------------------------

    def test_preserve_original_lines(self):

        document = add_authorized_resend_notice(
            self.original,
            chars_per_line=48,
        )

        original_count = len(
            self.original.lines
        )

        self.assertEqual(
            document.lines[-original_count:],
            self.original.lines,
        )

    # ---------------------------------------------------
    # 4. No modificar documento original
    # ---------------------------------------------------

    def test_original_is_unchanged(self):

        original_lines = self.original.lines

        result = add_authorized_resend_notice(
            self.original,
            chars_per_line=48,
        )

        self.assertIsNot(
            result,
            self.original,
        )

        self.assertEqual(
            self.original.lines,
            original_lines,
        )

        self.assertNotIn(
            "REENVÍO AUTORIZADO",
            self.original.to_plain_text(),
        )

    # ---------------------------------------------------
    # 5. Advertencias en negrita
    # ---------------------------------------------------

    def test_notice_bold(self):

        document = add_authorized_resend_notice(
            self.original,
            chars_per_line=48,
        )

        added_count = (
            len(document.lines)
            - len(self.original.lines)
        )

        notice = document.lines[:added_count]

        message_lines = notice[1:-1]

        self.assertTrue(
            all(line.bold for line in message_lines)
        )

    # ---------------------------------------------------
    # 6. Respetar impresoras estrechas
    # ---------------------------------------------------

    def test_narrow_printer(self):

        for width in (16, 24, 32, 42, 48):

            with self.subTest(width=width):

                document = (
                    add_authorized_resend_notice(
                        self.original,
                        chars_per_line=width,
                    )
                )

                self.assertTrue(

                    all(
                        len(line.text) <= width

                        for line in document.lines
                    )

                )

    # ---------------------------------------------------
    # 7. Conservar advertencia de reimpresión
    # ---------------------------------------------------

    def test_preserve_reprint_notice(self):

        reprint = PrintDocument(
            lines=(
                PrintLine(
                    text="REIMPRESIÓN",
                    bold=True,
                ),

                *self.original.lines,
            ),
        )

        document = add_authorized_resend_notice(
            reprint,
            chars_per_line=48,
        )

        text = document.to_plain_text()

        self.assertIn(
            "REIMPRESIÓN",
            text,
        )

        self.assertIn(
            "REENVÍO AUTORIZADO",
            text,
        )

    # ---------------------------------------------------
    # 8. Ancho inválido
    # ---------------------------------------------------

    def test_invalid_width(self):

        with self.assertRaises(ValueError):

            add_authorized_resend_notice(
                self.original,
                chars_per_line=10,
            )


if __name__ == "__main__":

    unittest.main(verbosity=2)