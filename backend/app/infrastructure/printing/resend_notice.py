from textwrap import wrap

from app.infrastructure.printing.print_document import (
    PrintDocument,
    PrintLine,
)


def add_authorized_resend_notice(
    document: PrintDocument,
    chars_per_line: int,
) -> PrintDocument:

    """
    Agrega una advertencia visible a una comanda
    cuyo reenvío fue autorizado administrativamente.

    Conserva intacto el documento original.
    """

    if chars_per_line < 16:

        raise ValueError(
            "Invalid printer line width"
        )

    separator = "-" * chars_per_line

    notice_lines = [

        PrintLine(
            text=separator,
        ),

    ]

    messages = (

        "REENVÍO AUTORIZADO",

        "POSIBLE IMPRESIÓN DUPLICADA",

    )

    for message in messages:

        for line in wrap(
            message,
            width=chars_per_line,
        ):

            notice_lines.append(

                PrintLine(
                    text=line.center(
                        chars_per_line
                    ),

                    bold=True,
                )

            )

    notice_lines.append(

        PrintLine(
            text=separator,
        )

    )

    return PrintDocument(
        lines=(
            *notice_lines,
            *document.lines,
        ),
    )