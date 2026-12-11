"""Post the unrealized gain or loss of an investment account (Requirements 9.9 and 9.10).

The difference between the market value of all lots (``valuate_investment``) and the
IDR book balance of the investment account is posted to a Revenue or Expense account.
Posting the same valuation again finds a book balance equal to the market value, so
the difference is zero and nothing is posted.

The book balance uses the same basis as ``post_revaluation``: the sum of
debit minus credit of the account's lines dated on or before ``as_of``.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from fynsys_py.domain.accounts import AccountType
from fynsys_py.domain.errors import DomainError
from fynsys_py.domain.journal import LineInput
from fynsys_py.repositories.models import Account, JournalEntry
from fynsys_py.services.posting import BASE_CURRENCY, post_journal_entry
from fynsys_py.services.revaluation import _balances_up_to, _zero_foreign_amount_for
from fynsys_py.services.valuation import valuate_investment

GAIN_LOSS_ACCOUNT_TYPES = frozenset({AccountType.REVENUE, AccountType.EXPENSE})


def post_investment_valuation(
    session: Session,
    account_code: str,
    as_of: date,
    gain_loss_account_code: str,
) -> JournalEntry | None:
    """Post the difference between market value and book value of an investment account.

    A positive difference debits the investment account and credits the gain/loss
    account. A negative difference does the opposite. The entry is dated ``as_of``.
    The investment line stores ``foreign_amount = 0``, because the valuation changes
    the IDR value and not the number of units.

    Args:
        session: Open session. The posted entry commits.
        account_code: Investment account to value.
        as_of: Valuation date. Unit price and exchange rate for it must exist.
        gain_loss_account_code: IDR Revenue or Expense account for the other side.

    Returns:
        The posted entry, or ``None`` when the difference is zero (Requirement 9.10).

    Raises:
        DomainError: ``account_not_found``, ``not_investment_account``,
            ``price_or_rate_missing``, ``gain_loss_account_type_invalid``, or
            ``gain_loss_account_must_be_base_currency``.
    """
    # Validates the investment account, the price, and the rate before anything is written.
    valuations = valuate_investment(session, account_code, as_of)
    gain_loss_account = _load_gain_loss_account(session, gain_loss_account_code)
    investment = session.scalar(select(Account).where(Account.code == account_code))

    market_value = sum((v.market_value_idr for v in valuations), Decimal("0"))
    _, book_value = _balances_up_to(session, investment, as_of)
    difference = market_value - book_value
    if difference == 0:
        return None

    amount = abs(difference)
    investment_side, gain_loss_side = ("debit", "credit") if difference > 0 else ("credit", "debit")
    return post_journal_entry(
        session,
        as_of,
        f"Valuation {investment.code} {investment.name} as of {as_of.isoformat()}",
        [
            LineInput(account_code=investment.code, side=investment_side, amount=amount),
            LineInput(account_code=gain_loss_account.code, side=gain_loss_side, amount=amount),
        ],
        after_write=_zero_foreign_amount_for(session, investment.code),
    )


def _load_gain_loss_account(session: Session, code: str) -> Account:
    account = session.scalar(select(Account).where(Account.code == code))
    if account is None:
        raise DomainError(
            "account_not_found",
            f"Account {code} does not exist.",
            {"account_code": code},
        )
    if AccountType(account.account_type) not in GAIN_LOSS_ACCOUNT_TYPES:
        raise DomainError(
            "gain_loss_account_type_invalid",
            f"Account {code} must be a Revenue or Expense account for unrealized gain or loss.",
            {"account_code": code, "account_type": account.account_type},
        )
    if account.currency != BASE_CURRENCY:
        raise DomainError(
            "gain_loss_account_must_be_base_currency",
            f"Account {code} must be an IDR account to receive unrealized gain or loss.",
            {"account_code": code, "currency": account.currency},
        )
    return account
