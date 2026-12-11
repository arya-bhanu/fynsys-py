"""Turn ORM rows and service results into response models."""

from collections.abc import Callable
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from fynsys_py.domain.accounts import Classification
from fynsys_py.domain.balance_sheet import BalanceSheet
from fynsys_py.domain.period_summary import AccountTotal, PeriodSummary
from fynsys_py.domain.reconciliation import reconciliation_difference, reconciliation_status
from fynsys_py.domain.revaluation import RevaluationLine
from fynsys_py.domain.valuation import LotValuation
from fynsys_py.repositories.models import (
    Account,
    JournalEntry,
    JournalLine,
    Receipt,
    Reconciliation,
)
from fynsys_py.services.adjustments import AdjustmentView
from fynsys_py.services.reconciliation import get_book_balance
from fynsys_py.services.account_search import AccountRef, to_account_ref
from fynsys_py.api.schemas import (
    AccountOut,
    AdjustmentOut,
    BalanceSheetOut,
    BucketOut,
    EquityOut,
    LotValuationOut,
    ReconciliationOut,
    RevaluationLineOut,
    IncomeExpenseOut,
    JournalEntryOut,
    LineOut,
    PeriodAccountOut,
    ReceiptOut,
)

IDR_QUANT = Decimal("0.01")
UNIT_QUANT = Decimal("0.000001")


def format_idr(value: Decimal) -> str:
    """Format an IDR amount with two decimals, such as ``"12000.00"``."""
    return str(value.quantize(IDR_QUANT, rounding=ROUND_HALF_UP))


def format_units(value: Decimal) -> str:
    """Format a foreign or unit amount with six decimals."""
    return str(value.quantize(UNIT_QUANT, rounding=ROUND_HALF_UP))


def account_out(account: Account) -> AccountOut:
    return AccountOut(
        account=to_account_ref(account),
        account_type=account.account_type,
        classification=(
            Classification(account.classification) if account.classification else None
        ),
        currency=account.currency,
        allow_override=account.allow_override,
        is_cash=account.is_cash,
        is_investment=account.is_investment,
    )


def _line_out(line: JournalLine, account: Account) -> LineOut:
    is_debit = line.debit > 0
    return LineOut(
        side="debit" if is_debit else "credit",
        account=to_account_ref(account),
        amount=format_idr(line.debit if is_debit else line.credit),
        classification=(
            Classification(line.classification) if line.classification else None
        ),
        foreign_amount=(
            format_units(line.foreign_amount) if line.foreign_amount is not None else None
        ),
        exchange_rate=(
            format_units(line.exchange_rate) if line.exchange_rate is not None else None
        ),
    )


def entry_out(
    session: Session,
    entry: JournalEntry,
    link_builder: Callable[[str, str], str | None],
) -> JournalEntryOut:
    """Build the response for a posted entry, with its lines and receipt link."""
    rows = session.execute(
        select(JournalLine, Account)
        .join(Account, Account.id == JournalLine.account_id)
        .where(JournalLine.entry_id == entry.id)
        .order_by(JournalLine.id)
    ).all()
    receipt = session.scalar(select(Receipt).where(Receipt.journal_entry_id == entry.id))
    receipt_out = None
    if receipt is not None:
        receipt_out = ReceiptOut(
            file_format=receipt.file_format,
            file_bytes=receipt.file_bytes,
            view_url=link_builder(receipt.external_id, receipt.file_format),
        )
    return JournalEntryOut(
        id=entry.id,
        posting_date=entry.posting_date,
        description=entry.description,
        lines=[_line_out(line, account) for line, account in rows],
        receipt=receipt_out,
    )


def _period_account(item: AccountTotal) -> PeriodAccountOut:
    return PeriodAccountOut(
        account=AccountRef(gl=item.account_code, account_name=item.account_name),
        account_type=item.account_type,
        total=format_idr(item.total),
    )


def income_expense_out(summary: PeriodSummary) -> IncomeExpenseOut:
    return IncomeExpenseOut(
        start=summary.start,
        end=summary.end,
        total_debit=format_idr(summary.total_debit),
        total_credit=format_idr(summary.total_credit),
        revenue_accounts=[_period_account(item) for item in summary.revenue_accounts],
        expense_accounts=[_period_account(item) for item in summary.expense_accounts],
        revenue_total=format_idr(summary.revenue_total),
        expense_total=format_idr(summary.expense_total),
        net_result=format_idr(summary.net_result),
    )


def reconciliation_out(session: Session, reconciliation: Reconciliation) -> ReconciliationOut:
    """Build the response from the stored row. Call after the row was recalculated."""
    account = session.get(Account, reconciliation.account_id)
    return ReconciliationOut(
        id=reconciliation.id,
        account=to_account_ref(account),
        as_of=reconciliation.as_of_date,
        external_balance=format_idr(reconciliation.external_balance),
        book_balance=format_idr(reconciliation.book_balance),
        difference=format_idr(reconciliation.difference),
        status=reconciliation.status,
    )


def live_reconciliation_out(session: Session, reconciliation: Reconciliation) -> ReconciliationOut:
    """Build the response from the current journal, without changing the stored row.

    A read shows today's book balance even when entries were posted after the
    reconciliation was last stored.
    """
    account = session.get(Account, reconciliation.account_id)
    book = get_book_balance(session, reconciliation.account_id, reconciliation.as_of_date)
    difference = reconciliation_difference(reconciliation.external_balance, book)
    return ReconciliationOut(
        id=reconciliation.id,
        account=to_account_ref(account),
        as_of=reconciliation.as_of_date,
        external_balance=format_idr(reconciliation.external_balance),
        book_balance=format_idr(book),
        difference=format_idr(difference),
        status=reconciliation_status(difference),
    )


def adjustment_out(view: AdjustmentView, reconciliation_id: int) -> AdjustmentOut:
    return AdjustmentOut(
        id=view.adjustment_id,
        reconciliation_id=reconciliation_id,
        journal_entry_id=view.journal_entry_id,
        posting_date=view.posting_date,
        amount=format_idr(view.amount),
        offset_account=AccountRef(
            gl=view.offset_account_code, account_name=view.offset_account_name
        ),
        investigation_notes=view.investigation_notes,
        status=view.status,
        reversal_entry_id=view.reversal_entry_id,
    )


def revaluation_line_out(line: RevaluationLine, account_name: str) -> RevaluationLineOut:
    return RevaluationLineOut(
        account=AccountRef(gl=line.account_code, account_name=account_name),
        currency=line.currency,
        foreign_balance=format_units(line.foreign_balance),
        target_idr=format_idr(line.target_idr),
        book_idr=format_idr(line.book_idr),
        difference_idr=format_idr(line.difference),
    )


def lot_valuation_out(item: LotValuation) -> LotValuationOut:
    return LotValuationOut(
        lot_id=item.lot_id,
        market_value=format_idr(item.market_value_idr),
        acquisition_cost=format_idr(item.acquisition_cost_idr),
        unrealized_gain=format_idr(item.unrealized_gain_idr),
        price_effect=format_idr(item.price_effect_idr),
        currency_effect=format_idr(item.currency_effect_idr),
    )


def balance_sheet_out(sheet: BalanceSheet) -> BalanceSheetOut:
    return BalanceSheetOut(
        as_of=sheet.as_of,
        assets=BucketOut(
            current=format_idr(sheet.current_assets),
            non_current=format_idr(sheet.non_current_assets),
            total=format_idr(sheet.total_assets),
        ),
        liabilities=BucketOut(
            current=format_idr(sheet.current_liabilities),
            non_current=format_idr(sheet.non_current_liabilities),
            total=format_idr(sheet.total_liabilities),
        ),
        equity=EquityOut(
            capital=format_idr(sheet.equity_capital),
            period_result=format_idr(sheet.period_result),
            total=format_idr(sheet.total_equity),
        ),
        is_balanced=sheet.is_balanced,
        imbalance=format_idr(sheet.imbalance),
    )
