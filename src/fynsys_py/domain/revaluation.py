"""Foreign currency revaluation rules (Requirement 8).

Pure functions with no I/O. Storage reads and posting live in
``fynsys_py.services.revaluation``.

Sign convention: amounts are debit-positive. A foreign balance is the sum of
signed ``foreign_amount`` values, and an IDR book balance is debit minus credit.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, localcontext
from typing import Literal

Side = Literal["debit", "credit"]

IDR_QUANTUM = Decimal("0.01")

# Enough digits that foreign_balance * rate (up to 6 + 6 decimals, large integer part)
# is exact before the final rounding to IDR.
_MULTIPLY_PRECISION = 50


@dataclass(frozen=True)
class RevaluationLine:
    """Revaluation result for one Foreign_Currency_Account on one date.

    ``difference`` is ``target_idr - book_idr``. Positive means the account must
    be debited by that amount, and negative means it must be credited.
    """

    account_code: str
    currency: str
    foreign_balance: Decimal
    target_idr: Decimal
    book_idr: Decimal
    difference: Decimal


def target_idr_value(foreign_balance: Decimal, rate: Decimal) -> Decimal:
    """Return the IDR value of a foreign balance at ``rate``, rounded to 2 decimals.

    Rounding to the IDR scale keeps the posted amount storable as NUMERIC(18,2).
    Because the book balance already has that scale, the difference is exact.
    """
    with localcontext() as ctx:
        ctx.prec = _MULTIPLY_PRECISION
        product = Decimal(foreign_balance) * Decimal(rate)
        return product.quantize(IDR_QUANTUM, rounding=ROUND_HALF_UP)


def revaluation_sides(difference: Decimal) -> tuple[Side, Side]:
    """Return ``(foreign_account_side, exchange_account_side)`` for a non-zero difference.

    A positive difference debits the foreign account and credits the exchange
    difference account. A negative difference does the reverse.

    Raises:
        ValueError: ``difference`` is zero. A zero difference posts no entry.
    """
    if difference > 0:
        return "debit", "credit"
    if difference < 0:
        return "credit", "debit"
    raise ValueError("A zero revaluation difference posts no entry.")
