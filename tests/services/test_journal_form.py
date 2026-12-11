"""Tests for journal form parsing and posting (Requirements 3.1 and 3.4).

Parsing tests need no database. Posting tests use in-memory SQLite with the
real ORM tables, and check that a rejected form writes no journal rows.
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
from fynsys_py.services.journal_form import (
    JournalFormError,
    parse_journal_lines,
    parse_posting_date,
    post_journal_from_form,
)


def _line(**overrides):
    raw = {
        "side": "debit",
        "account": {"gl": "5103"},
        "amount": "12000.00",
    }
    raw.update(overrides)
    return raw


def _errors_of(exc_info) -> list[dict]:
    return exc_info.value.details["errors"]


# ---------- Parsing (no database) ----------


def test_maps_form_line_to_line_input():
    lines = parse_journal_lines([_line(), _line(side="credit", account={"gl": "1101"})])

    assert lines == [
        LineInput("5103", "debit", Decimal("12000.00")),
        LineInput("1101", "credit", Decimal("12000.00")),
    ]


def test_amount_string_keeps_exact_decimal_value():
    (line,) = parse_journal_lines([_line(amount="0.10")])

    assert line.amount == Decimal("0.10")
    assert isinstance(line.amount, Decimal)


def test_gl_code_and_side_are_trimmed_and_side_is_case_insensitive():
    (line,) = parse_journal_lines([_line(side=" Debit ", account={"gl": " 5103 "})])

    assert line.side == "debit"
    assert line.account_code == "5103"


def test_override_fields_map_to_classification_and_reason():
    (line,) = parse_journal_lines(
        [
            _line(
                classification_override="non_current",
                override_reason="Deposito 12 bulan",
            )
        ]
    )

    assert line.classification_override is Classification.NON_CURRENT
    assert line.override_reason == "Deposito 12 bulan"


def test_blank_override_classification_means_no_override():
    (line,) = parse_journal_lines([_line(classification_override="  ", override_reason="")])

    assert line.classification_override is None
    assert line.override_reason is None


def test_blank_reason_with_override_is_passed_through_for_domain_check():
    (line,) = parse_journal_lines(
        [_line(classification_override="current", override_reason="   ")]
    )

    assert line.classification_override is Classification.CURRENT
    assert line.override_reason == "   "


@pytest.mark.parametrize("amount", [12000, 12000.0, True, None, "", "abc", "1,000.00", "1e3", "NaN", "12.5.0"])
def test_malformed_amount_is_rejected_with_field_name(amount):
    with pytest.raises(JournalFormError) as exc:
        parse_journal_lines([_line(amount=amount)])

    assert [(e["line"], e["field"]) for e in _errors_of(exc)] == [(1, "amount")]


def test_zero_and_negative_amounts_pass_form_parsing_for_service_check():
    lines = parse_journal_lines([_line(amount="0"), _line(amount="-5.00")])

    assert [line.amount for line in lines] == [Decimal("0"), Decimal("-5.00")]


@pytest.mark.parametrize("side", ["", "both", None, 1])
def test_invalid_side_is_rejected(side):
    with pytest.raises(JournalFormError) as exc:
        parse_journal_lines([_line(side=side)])

    assert _errors_of(exc)[0]["field"] == "side"


@pytest.mark.parametrize("account", [None, "5103", {}, {"gl": ""}, {"gl": "   "}, {"gl": 5103}])
def test_missing_or_blank_account_gl_is_rejected(account):
    with pytest.raises(JournalFormError) as exc:
        parse_journal_lines([_line(account=account)])

    assert _errors_of(exc)[0]["field"] in {"account", "account.gl"}


def test_unknown_classification_value_is_rejected():
    with pytest.raises(JournalFormError) as exc:
        parse_journal_lines([_line(classification_override="long_term")])

    assert _errors_of(exc)[0]["field"] == "classification_override"


def test_reason_without_override_is_rejected():
    with pytest.raises(JournalFormError) as exc:
        parse_journal_lines([_line(override_reason="Alasan tanpa override")])

    assert _errors_of(exc)[0]["field"] == "override_reason"


def test_non_object_line_is_rejected():
    with pytest.raises(JournalFormError) as exc:
        parse_journal_lines([_line(), "debit 100"])

    assert _errors_of(exc) == [
        {"line": 2, "field": "line", "message": "Each line must be an object."}
    ]


def test_lines_must_be_a_list():
    with pytest.raises(JournalFormError) as exc:
        parse_journal_lines({"side": "debit"})

    assert _errors_of(exc)[0]["field"] == "lines"


def test_all_line_errors_are_reported_together_with_line_numbers():
    with pytest.raises(JournalFormError) as exc:
        parse_journal_lines(
            [
                _line(side="sideways"),
                _line(amount="abc"),
                _line(),
            ]
        )

    fields = [(e["line"], e["field"]) for e in _errors_of(exc)]
    assert fields == [(1, "side"), (2, "amount")]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [(None, None), ("", None), ("   ", None), ("2026-12-11", date(2026, 12, 11))],
)
def test_posting_date_parsing(raw, expected):
    assert parse_posting_date(raw) == expected


def test_posting_date_accepts_date_object():
    assert parse_posting_date(date(2026, 1, 2)) == date(2026, 1, 2)


@pytest.mark.parametrize("raw", ["11/12/2026", "2026-13-01", 20261211])
def test_malformed_posting_date_is_rejected(raw):
    with pytest.raises(JournalFormError) as exc:
        parse_posting_date(raw)

    assert exc.value.details["errors"][0]["field"] == "posting_date"


# ---------- Posting through the service (in-memory SQLite) ----------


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
                Account(code="5103", name="Makan", account_type="expense"),
                Account(code="4001", name="Gaji", account_type="revenue"),
            ]
        )
        s.commit()
        yield s
    engine.dispose()


def _count(session: Session, model) -> int:
    return session.scalar(select(func.count()).select_from(model))


def _assert_nothing_posted(session: Session) -> None:
    assert _count(session, JournalEntry) == 0
    assert _count(session, JournalLine) == 0


def test_form_posts_balanced_entry_with_selected_accounts(session):
    entry = post_journal_from_form(
        session,
        posting_date="2026-03-01",
        description="  Makan siang  ",
        lines=[
            _line(amount="12000.00"),
            _line(side="credit", account={"gl": "1101"}, amount="12000.00"),
        ],
    )

    assert entry.posting_date == date(2026, 3, 1)
    assert entry.description == "Makan siang"
    stored = session.scalars(
        select(JournalLine).where(JournalLine.entry_id == entry.id).order_by(JournalLine.id)
    ).all()
    assert len(stored) == 2
    assert stored[0].debit == Decimal("12000.00")
    assert stored[1].credit == Decimal("12000.00")
    assert stored[1].classification == "current"


def test_form_without_posting_date_uses_system_date(session):
    entry = post_journal_from_form(
        session,
        posting_date="",
        description="Gaji",
        lines=[
            _line(side="debit", account={"gl": "1101"}),
            _line(side="credit", account={"gl": "4001"}),
        ],
    )

    assert entry.posting_date == date.today()


def test_form_override_with_reason_is_stored(session):
    entry = post_journal_from_form(
        session,
        posting_date="2026-03-01",
        description="Pindah dana",
        lines=[
            _line(
                account={"gl": "1501"},
                amount="500.00",
                classification_override="current",
                override_reason="Dicairkan bulan depan",
            ),
            _line(side="credit", account={"gl": "1101"}, amount="500.00"),
        ],
    )

    investment_line = session.scalars(
        select(JournalLine)
        .where(JournalLine.entry_id == entry.id)
        .order_by(JournalLine.id)
    ).first()
    assert investment_line.classification == "current"
    assert investment_line.override_reason == "Dicairkan bulan depan"


def test_form_zero_amount_is_rejected_by_service_and_nothing_is_posted(session):
    with pytest.raises(DomainError) as exc:
        post_journal_from_form(
            session,
            posting_date="2026-03-01",
            description="Nol",
            lines=[_line(amount="0"), _line(side="credit", account={"gl": "1101"}, amount="0")],
        )

    assert exc.value.code == "amount_must_be_positive"
    _assert_nothing_posted(session)


def test_form_unbalanced_lines_are_rejected_and_nothing_is_posted(session):
    with pytest.raises(UnbalancedEntryError) as exc:
        post_journal_from_form(
            session,
            posting_date="2026-03-01",
            description="Tidak seimbang",
            lines=[_line(amount="100.00"), _line(side="credit", account={"gl": "1101"}, amount="90.00")],
        )

    assert exc.value.difference == Decimal("10.00")
    _assert_nothing_posted(session)


def test_form_unknown_account_is_rejected_and_nothing_is_posted(session):
    with pytest.raises(DomainError) as exc:
        post_journal_from_form(
            session,
            posting_date="2026-03-01",
            description="Akun tidak ada",
            lines=[_line(account={"gl": "9999"}), _line(side="credit", account={"gl": "1101"})],
        )

    assert exc.value.code == "account_not_found"
    _assert_nothing_posted(session)


def test_form_malformed_line_raises_form_error_before_any_write(session):
    with pytest.raises(JournalFormError):
        post_journal_from_form(
            session,
            posting_date="2026-03-01",
            description="Format salah",
            lines=[_line(amount="12.000,00"), _line(side="credit", account={"gl": "1101"})],
        )

    _assert_nothing_posted(session)


def test_form_disallowed_override_is_rejected_by_service(session):
    with pytest.raises(DomainError) as exc:
        post_journal_from_form(
            session,
            posting_date="2026-03-01",
            description="Override ditolak",
            lines=[
                _line(
                    account={"gl": "5103"},
                    classification_override="current",
                    override_reason="alasan",
                ),
                _line(side="credit", account={"gl": "1101"}),
            ],
        )

    assert exc.value.code == "override_not_allowed"
    _assert_nothing_posted(session)
