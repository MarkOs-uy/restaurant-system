from dataclasses import dataclass
from enum import Enum


class PrintTextSize(str, Enum):

    NORMAL = "NORMAL"

    DOUBLE = "DOUBLE"


@dataclass(frozen=True, slots=True)
class PrintLine:

    text: str

    bold: bool = False

    size: PrintTextSize = PrintTextSize.NORMAL


@dataclass(frozen=True, slots=True)
class PrintDocument:

    lines: tuple[PrintLine, ...]

    def to_plain_text(self) -> str:

        return "\n".join(
            line.text
            for line in self.lines
        ) + "\n"