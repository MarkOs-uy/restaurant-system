from decimal import Decimal

from app.domain.errors.base import DomainError
from app.domain.errors.error_codes import ErrorCode


MAX_MONEY_AMOUNT = Decimal("99999999.99")
MONEY_PRECISION = Decimal("0.01")


def validate_money_amount(
    amount: Decimal,
    *,
    allow_zero: bool = False,
    field: str = "amount",
) -> Decimal:

    if (
        not isinstance(amount, Decimal)
        or not amount.is_finite()
    ):

        raise DomainError(
            "Invalid monetary amount",
            ErrorCode.INVALID_OPERATION,
            context={"field": field},
        )

    if (
        amount < Decimal("0")
        or amount > MAX_MONEY_AMOUNT
        or (
            not allow_zero
            and amount == Decimal("0")
        )
    ):

        raise DomainError(
            "Monetary amount outside allowed range",
            ErrorCode.INVALID_OPERATION,
            context={"field": field},
        )

    normalized = amount.quantize(
        MONEY_PRECISION
    )

    if normalized != amount:

        raise DomainError(
            "Monetary amount cannot exceed two decimal places",
            ErrorCode.INVALID_OPERATION,
            context={"field": field},
        )

    return normalized


def validate_money_result(
    amount: Decimal,
    *,
    field: str,
) -> Decimal:

    if (
        not isinstance(amount, Decimal)
        or not amount.is_finite()
    ):

        raise DomainError(
            "Invalid calculated monetary amount",
            ErrorCode.INVALID_OPERATION,
            context={"field": field},
        )

    if abs(amount) > MAX_MONEY_AMOUNT:

        raise DomainError(
            "Calculated monetary amount exceeds storage capacity",
            ErrorCode.INVALID_OPERATION,
            context={
                "field": field,
                "amount": str(amount),
            },
        )

    normalized = amount.quantize(
        MONEY_PRECISION
    )

    if normalized != amount:

        raise DomainError(
            "Invalid precision in calculated monetary amount",
            ErrorCode.INVALID_OPERATION,
            context={"field": field},
        )

    return normalized