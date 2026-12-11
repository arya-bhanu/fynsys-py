"""Unit tests for account search and recently used accounts (Requirements 12.1-12.3, 12.6, 12.7, 13.3).

Runs against an in-memory SQLite database with the real ORM tables. SQLite has
no ``btrim``, which the ``journal_line`` check constraint uses, so this module
registers an equivalent function on each connection.
"""

from collections.abc import Iterable, Iterator
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from fynsys_py.domain.errors import DomainError
from fynsys_py.repositories.models import Account, Base, JournalEntry, JournalLine
from fynsys_py.services.account_search import (
    AccountRef,
    recently_used_accounts,
    search_accounts,
    to_account_ref,
)

TABLES = [Account.__table__, JournalEntry.__table__, JournalLine.__table__]


@pytest.fixture
def engine() -> Iterator[Engine]:
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def _register_btrim(dbapi_connection, _record) -> None:  # type: ignore[no-untyped-def]
        dbapi_connection.create_function("btrim", 1, lambda s: s.strip() if s is not None else None)

    Base.metadata.create_all(engine, tables=TABLES)
    yield engine
    engine.dispose()


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    with Session(engine) as s:
        yield s


def add_account(
    session: Session,
    code: str,
    name: str,
    account_type: str = "expense",
    *,
    is_cash: bool = False,
) -> Account:
    classification = "current" if account_type in ("asset", "liability") else None
    account = Account(
        code=code,
        name=name,
        account_type=account_type,
        classification=classification,
        is_cash=is_cash,
    )
    session.add(account)
    session.flush()
    return account


def post(
    session: Session,
    posting_date: date,
    lines: Iterable[tuple[Account, str]],
) -> JournalEntry:
    """Post an entry with one line per (account, amount) pair. Positive amount is a debit."""
    entry = JournalEntry(posting_date=posting_date, description="test")
    session.add(entry)
    session.flush()
    for account, amount in lines:
        value = Decimal(amount)
        session.add(
            JournalLine(
                entry_id=entry.id,
                account_id=account.id,
                debit=value if value > 0 else Decimal("0"),
                credit=-value if value < 0 else Decimal("0"),
            )
        )
    session.flush()
    return entry


def codes(accounts: Iterable[Account]) -> list[str]:
    return [a.code for a in accounts]


def only_codes(accounts: Iterable[Account], keep: set[str]) -> list[str]:
    """Codes in result order, restricted to ``keep``. Offset equity accounts are ignored."""
    return [a.code for a in accounts if a.code in keep]


# --- search_accounts -------------------------------------------------------


def test_search_matches_name_ignoring_case(session: Session) -> None:
    add_account(session, "5103", "Makan Siang")
    add_account(session, "5104", "Transport")

    assert codes(search_accounts(session, "MAKAN")) == ["5103"]


def test_search_matches_code_substring(session: Session) -> None:
    add_account(session, "5103", "Makan")
    add_account(session, "6100", "Listrik")

    assert codes(search_accounts(session, "51")) == ["5103"]


def test_search_trims_surrounding_spaces(session: Session) -> None:
    add_account(session, "5103", "Makan")

    assert codes(search_accounts(session, "  makan  ")) == ["5103"]


def test_search_returns_no_match_for_unknown_text(session: Session) -> None:
    add_account(session, "5103", "Makan")

    assert search_accounts(session, "xyz") == []


def test_percent_in_query_is_a_literal_character(session: Session) -> None:
    add_account(session, "4100", "Diskon 10%")
    add_account(session, "4200", "Penjualan Kas")

    assert codes(search_accounts(session, "%")) == ["4100"]


def test_underscore_in_query_is_a_literal_character(session: Session) -> None:
    add_account(session, "1100", "Kas_Kecil")
    add_account(session, "1200", "Kas Besar")

    assert codes(search_accounts(session, "_")) == ["1100"]


def test_exact_code_is_first_even_when_another_match_sorts_earlier(session: Session) -> None:
    # "1200" sorts before "2000" by code, but it only matches "2000" through its name.
    add_account(session, "1200", "Biaya 2000")
    add_account(session, "2000", "Utang Usaha")

    assert codes(search_accounts(session, "2000")) == ["2000", "1200"]


def test_search_is_capped_at_default_limit_of_20(session: Session) -> None:
    for i in range(25):
        add_account(session, f"6{i:03d}", f"Akun umum {i}")

    assert len(search_accounts(session, "akun")) == 20


def test_search_respects_smaller_limit(session: Session) -> None:
    for i in range(8):
        add_account(session, f"6{i:03d}", f"Akun umum {i}")

    assert len(search_accounts(session, "akun", limit=3)) == 3


def test_search_limit_above_20_is_reduced_to_20(session: Session) -> None:
    for i in range(25):
        add_account(session, f"6{i:03d}", f"Akun umum {i}")

    assert len(search_accounts(session, "akun", limit=50)) == 20


def test_search_rejects_limit_below_one(session: Session) -> None:
    add_account(session, "5103", "Makan")

    with pytest.raises(DomainError) as exc:
        search_accounts(session, "makan", limit=0)
    assert exc.value.code == "invalid_search_limit"


def test_cash_only_returns_only_cash_accounts(session: Session) -> None:
    add_account(session, "1000", "Kas Utama", "asset", is_cash=True)
    add_account(session, "1100", "Kas Kecil", "asset", is_cash=False)
    add_account(session, "1200", "Bank Kas Lain", "asset", is_cash=True)

    unfiltered = codes(search_accounts(session, "kas"))
    filtered = codes(search_accounts(session, "kas", cash_only=True))

    assert filtered == ["1000", "1200"]
    assert set(filtered) <= set(unfiltered)


def test_cash_only_with_no_cash_match_returns_empty(session: Session) -> None:
    add_account(session, "5103", "Makan", "expense")

    assert search_accounts(session, "makan", cash_only=True) == []


def test_empty_query_returns_recently_used_accounts(session: Session) -> None:
    rent = add_account(session, "5200", "Sewa")
    food = add_account(session, "5103", "Makan")
    cash = add_account(session, "1000", "Kas", "asset")
    post(session, date(2026, 1, 5), [(rent, "100"), (cash, "-100")])
    post(session, date(2026, 2, 5), [(food, "50"), (cash, "-50")])

    assert codes(search_accounts(session, "   ")) == codes(recently_used_accounts(session))


# --- recently_used_accounts -------------------------------------------------


def test_recent_accounts_are_ordered_by_latest_posting_date(session: Session) -> None:
    food = add_account(session, "5103", "Makan")
    rent = add_account(session, "5200", "Sewa")
    post(session, date(2026, 3, 1), [(food, "10"), (add_account(session, "3001", "Modal A", "equity"), "-10")])
    post(session, date(2026, 1, 1), [(rent, "20"), (add_account(session, "3002", "Modal B", "equity"), "-20")])

    assert only_codes(recently_used_accounts(session), {"5103", "5200"}) == ["5103", "5200"]


def test_account_takes_position_of_its_latest_posting(session: Session) -> None:
    food = add_account(session, "5103", "Makan")
    rent = add_account(session, "5200", "Sewa")
    post(session, date(2026, 1, 1), [(food, "10"), (add_account(session, "3001", "Modal A", "equity"), "-10")])
    post(session, date(2026, 2, 1), [(rent, "20"), (add_account(session, "3002", "Modal B", "equity"), "-20")])
    post(session, date(2026, 4, 1), [(food, "5"), (add_account(session, "3003", "Modal C", "equity"), "-5")])

    assert only_codes(recently_used_accounts(session), {"5103", "5200"}) == ["5103", "5200"]


def test_accounts_without_journal_lines_are_not_returned(session: Session) -> None:
    food = add_account(session, "5103", "Makan")
    add_account(session, "5999", "Belum dipakai")
    cash = add_account(session, "1000", "Kas", "asset")
    post(session, date(2026, 1, 1), [(food, "10"), (cash, "-10")])

    assert "5999" not in codes(recently_used_accounts(session))


def test_recent_accounts_are_capped_at_limit(session: Session) -> None:
    cash = add_account(session, "1000", "Kas", "asset")
    for i in range(12):
        expense = add_account(session, f"5{i:03d}", f"Beban {i}")
        post(session, date(2026, 1, i + 1), [(expense, "10"), (cash, "-10")])

    assert len(recently_used_accounts(session)) == 10
    assert len(recently_used_accounts(session, limit=3)) == 3


def test_recent_cash_only_returns_only_cash_accounts(session: Session) -> None:
    food = add_account(session, "5103", "Makan")
    cash = add_account(session, "1000", "Kas", "asset", is_cash=True)
    bank = add_account(session, "1100", "Bank", "asset", is_cash=False)
    post(session, date(2026, 1, 1), [(food, "10"), (cash, "-10")])
    post(session, date(2026, 2, 1), [(bank, "5"), (food, "-5")])

    assert codes(recently_used_accounts(session, cash_only=True)) == ["1000"]


def test_recent_accounts_reject_limit_below_one(session: Session) -> None:
    with pytest.raises(DomainError) as exc:
        recently_used_accounts(session, limit=0)
    assert exc.value.code == "invalid_search_limit"


# --- AccountRef -------------------------------------------------------------


def test_account_ref_carries_gl_and_name_together(session: Session) -> None:
    account = add_account(session, "5103", "Makan")

    ref = to_account_ref(account)

    assert ref == AccountRef(gl="5103", account_name="Makan")
    assert ref.model_dump() == {"gl": "5103", "account_name": "Makan"}


def test_account_ref_requires_both_fields() -> None:
    with pytest.raises(ValueError):
        AccountRef(gl="5103")  # type: ignore[call-arg]
    with pytest.raises(ValueError):
        AccountRef(account_name="Makan")  # type: ignore[call-arg]
