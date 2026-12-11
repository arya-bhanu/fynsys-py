"""Tests for post_journal_entry (Requirements 2.1, 2.5, 2.6, and 3.1).

Uses an in-memory SQLite database with the real ORM tables. Every rejection
test also checks that no journal row was written.
"""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session

from fynsys_py.domain.accounts import Classification
from fynsys_py.domain.errors import DomainError
from fynsys_py.domain.journal import LineInput, UnbalancedEntryError
from fynsys_py.repositories.models import Account, Base, JournalEntry, JournalLine
from fynsys_py.services.posting import post_journal_entry


def _sqlite_btrim(value):
    # SQLite lacks PostgreSQL's btrim, which the journal_line CHECK constraint uses.
    return None if value is None else value.strip(" ")


@pytest.fixture
def session():
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def _register_btrim(dbapi_connection, _record):
        dbapi_connection.create_function("btrim", 1, _sqlite_btrim)

    Base.metadata.create_all(
        engine, tables=[Account.__table__, JournalEntry.__table__, JournalLine.__table__]
    )
    with Session(engine) as s:
        s.add_all(
            [
                Account(
                    code="1101",
                    name="Bank BCA",
                    account_type="asset",
                    classification="current",
                    is_cash=True,
                ),
                Account(
                    code="1501",
                    name="Tabungan Investasi",
                    account_type="asset",
                    classification="non_current",
                    allow_override=True,
                ),
                Account(
                    code="2101",
                    name="Utang Kartu",
                    account_type="liability",
                    classification="current",
                ),
                Account(code="5103", name="Makan", account_type="expense"),
                Account(code="4001", name="Gaji", account_type="revenue"),
                Account(code="3001", name="Modal", account_type="equity"),
            ]
        )
        s.commit()
        yield s
    engine.dispose()


def _count(session: Session, model) -> int:
    return session.scalar(select(func.count()).select_from(model))


def _lines_of(session: Session, entry_id: int) -> list[JournalLine]:
    return list(
        session.scalars(
            select(JournalLine)
            .where(JournalLine.entry_id == entry_id)
            .order_by(JournalLine.id)
        )
    )


def _account_id(session: Session, code: str) -> int:
    return session.scalar(select(Account.id).where(Account.code == code))


def _assert_nothing_posted(session: Session) -> None:
    assert _count(session, JournalEntry) == 0
    assert _count(session, JournalLine) == 0


def test_balanced_entry_is_posted_with_both_lines(session):
    entry = post_journal_entry(
        session,
        date(2026, 3, 1),
        "Makan siang",
        [
            LineInput("5103", "debit", Decimal("12000.00")),
            LineInput("1101", "credit", Decimal("12000.00")),
        ],
    )

    assert entry.id is not None
    assert entry.posting_date == date(2026, 3, 1)
    assert entry.description == "Makan siang"

    lines = _lines_of(session, entry.id)
    assert len(lines) == 2
    debit_line, credit_line = lines
    assert debit_line.account_id == _account_id(session, "5103")
    assert debit_line.debit == Decimal("12000.00")
    assert debit_line.credit == Decimal("0")
    assert credit_line.account_id == _account_id(session, "1101")
    assert credit_line.debit == Decimal("0")
    assert credit_line.credit == Decimal("12000.00")


def test_missing_posting_date_uses_system_date(session):
    entry = post_journal_entry(
        session,
        None,
        "Gaji",
        [
            LineInput("1101", "debit", Decimal("5000000.00")),
            LineInput("4001", "credit", Decimal("5000000.00")),
        ],
    )

    assert entry.posting_date == date.today()


def test_classification_is_copied_from_asset_and_liability_accounts(session):
    entry = post_journal_entry(
        session,
        date(2026, 3, 1),
        "Beli dengan utang",
        [
            LineInput("1101", "debit", Decimal("100.00")),
            LineInput("2101", "credit", Decimal("100.00")),
        ],
    )

    debit_line, credit_line = _lines_of(session, entry.id)
    assert debit_line.classification == "current"
    assert credit_line.classification == "current"


def test_expense_and_equity_lines_have_no_classification(session):
    entry = post_journal_entry(
        session,
        date(2026, 3, 1),
        "Setor modal",
        [
            LineInput("1101", "debit", Decimal("1000.00")),
            LineInput("3001", "credit", Decimal("1000.00")),
        ],
    )

    bank_line, equity_line = _lines_of(session, entry.id)
    assert bank_line.classification == "current"
    assert equity_line.classification is None


def test_override_with_reason_is_stored_on_the_line(session):
    entry = post_journal_entry(
        session,
        date(2026, 3, 1),
        "Pindah dana jangka panjang",
        [
            LineInput(
                "1501",
                "debit",
                Decimal("500.00"),
                classification_override=Classification.CURRENT,
                override_reason="  Dana akan dicairkan bulan depan  ",
            ),
            LineInput("1101", "credit", Decimal("500.00")),
        ],
    )

    investment_line, _ = _lines_of(session, entry.id)
    assert investment_line.classification == "current"
    assert investment_line.override_reason == "Dana akan dicairkan bulan depan"


def test_override_is_not_stored_when_none_is_given(session):
    entry = post_journal_entry(
        session,
        date(2026, 3, 1),
        "Tanpa override",
        [
            LineInput("1501", "debit", Decimal("500.00")),
            LineInput("1101", "credit", Decimal("500.00")),
        ],
    )

    investment_line, _ = _lines_of(session, entry.id)
    assert investment_line.classification == "non_current"
    assert investment_line.override_reason is None


def test_override_on_account_that_disallows_it_is_rejected(session):
    with pytest.raises(DomainError) as exc:
        post_journal_entry(
            session,
            date(2026, 3, 1),
            "Override ditolak",
            [
                LineInput(
                    "1101",
                    "debit",
                    Decimal("100.00"),
                    classification_override=Classification.NON_CURRENT,
                    override_reason="alasan",
                ),
                LineInput("2101", "credit", Decimal("100.00")),
            ],
        )

    assert exc.value.code == "override_not_allowed"
    _assert_nothing_posted(session)


@pytest.mark.parametrize("reason", [None, "", "   "])
def test_override_without_reason_is_rejected(session, reason):
    with pytest.raises(DomainError) as exc:
        post_journal_entry(
            session,
            date(2026, 3, 1),
            "Alasan kosong",
            [
                LineInput(
                    "1501",
                    "debit",
                    Decimal("100.00"),
                    classification_override=Classification.CURRENT,
                    override_reason=reason,
                ),
                LineInput("1101", "credit", Decimal("100.00")),
            ],
        )

    assert exc.value.code == "override_reason_required"
    _assert_nothing_posted(session)


def test_unbalanced_entry_reports_difference_and_posts_nothing(session):
    with pytest.raises(UnbalancedEntryError) as exc:
        post_journal_entry(
            session,
            date(2026, 3, 1),
            "Tidak seimbang",
            [
                LineInput("5103", "debit", Decimal("12000.00")),
                LineInput("1101", "credit", Decimal("11000.00")),
            ],
        )

    assert exc.value.code == "unbalanced_entry"
    assert exc.value.difference == Decimal("1000.00")
    assert exc.value.details["difference"] == "1000.00"
    _assert_nothing_posted(session)


def test_unknown_account_is_rejected_and_names_missing_codes(session):
    with pytest.raises(DomainError) as exc:
        post_journal_entry(
            session,
            date(2026, 3, 1),
            "Akun tidak ada",
            [
                LineInput("9999", "debit", Decimal("100.00")),
                LineInput("1101", "credit", Decimal("100.00")),
            ],
        )

    assert exc.value.code == "account_not_found"
    assert exc.value.details["account_codes"] == ["9999"]
    _assert_nothing_posted(session)


@pytest.mark.parametrize("amount", [Decimal("0"), Decimal("0.00"), Decimal("-50.00")])
def test_zero_or_negative_amount_is_rejected(session, amount):
    with pytest.raises(DomainError) as exc:
        post_journal_entry(
            session,
            date(2026, 3, 1),
            "Nilai tidak valid",
            [
                LineInput("5103", "debit", amount),
                LineInput("1101", "credit", amount),
            ],
        )

    assert exc.value.code == "amount_must_be_positive"
    _assert_nothing_posted(session)


def test_amount_with_more_than_two_decimals_is_rejected(session):
    with pytest.raises(DomainError) as exc:
        post_journal_entry(
            session,
            date(2026, 3, 1),
            "Presisi",
            [
                LineInput("5103", "debit", Decimal("10.005")),
                LineInput("1101", "credit", Decimal("10.005")),
            ],
        )

    assert exc.value.code == "amount_precision_exceeded"
    _assert_nothing_posted(session)


def test_entry_with_one_line_is_rejected(session):
    with pytest.raises(DomainError) as exc:
        post_journal_entry(
            session,
            date(2026, 3, 1),
            "Satu baris",
            [LineInput("5103", "debit", Decimal("100.00"))],
        )

    assert exc.value.code == "entry_requires_two_lines"
    _assert_nothing_posted(session)


def test_session_stays_usable_after_a_rejected_entry(session):
    with pytest.raises(UnbalancedEntryError):
        post_journal_entry(
            session,
            date(2026, 3, 1),
            "Gagal",
            [
                LineInput("5103", "debit", Decimal("100.00")),
                LineInput("1101", "credit", Decimal("90.00")),
            ],
        )

    entry = post_journal_entry(
        session,
        date(2026, 3, 1),
        "Berhasil",
        [
            LineInput("5103", "debit", Decimal("100.00")),
            LineInput("1101", "credit", Decimal("100.00")),
        ],
    )

    assert _count(session, JournalEntry) == 1
    assert len(_lines_of(session, entry.id)) == 2
