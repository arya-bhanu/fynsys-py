"""Form-level parsing for journal lines (Requirements 3.1 and 3.4).

The journal form sends each line as an object with string values:
``{"side", "account": {"gl"}, "amount", "classification_override", "override_reason"}``.
This module checks the shape and format of those values and maps them to
``LineInput``. It does not apply business rules. Those stay in
``services/posting.py`` and ``domain/journal.py``: the amount must be above zero,
the entry must balance, accounts must exist, and overrides must be permitted.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from fynsys_py.domain.accounts import Classification
from fynsys_py.domain.errors import DomainError
from fynsys_py.domain.journal import LineInput, Side
from fynsys_py.repositories.models import JournalEntry
from fynsys_py.services.posting import post_journal_entry

# Optional sign, digits, optional fraction. ASCII digits only. Thousands separators are rejected.
_AMOUNT_PATTERN = re.compile(r"-?[0-9]+(\.[0-9]+)?")
_SIDES: frozenset[str] = frozenset({"debit", "credit"})
MAX_DESCRIPTION_LENGTH = 500


class JournalFormError(DomainError):
    """One or more form values are malformed.

    ``details["errors"]`` lists every problem as ``{"line", "field", "message"}``.
    ``line`` is the 1-based line number, or None for a whole-form field.
    """

    def __init__(self, errors: list[dict[str, Any]]) -> None:
        super().__init__(
            "invalid_journal_form",
            "The journal form contains invalid values.",
            {"errors": errors},
        )
        self.errors = errors


def _error(line: int | None, field: str, message: str) -> dict[str, Any]:
    return {"line": line, "field": field, "message": message}


def parse_posting_date(value: str | date | None) -> date | None:
    """Parse an ISO 8601 posting date. A missing or blank value returns None (system date)."""
    if value is None or isinstance(value, date):
        return value
    if not isinstance(value, str):
        raise JournalFormError(
            [_error(None, "posting_date", "Posting date must be an ISO 8601 string.")]
        )
    text = value.strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise JournalFormError(
            [_error(None, "posting_date", "Posting date must look like 2026-12-11.")]
        ) from None


def parse_description(value: Any) -> str:
    """Trim the entry description and check its type and length."""
    if not isinstance(value, str):
        raise JournalFormError([_error(None, "description", "Description must be text.")])
    text = value.strip()
    if len(text) > MAX_DESCRIPTION_LENGTH:
        raise JournalFormError(
            [
                _error(
                    None,
                    "description",
                    f"Description must be at most {MAX_DESCRIPTION_LENGTH} characters.",
                )
            ]
        )
    return text


def parse_journal_lines(raw_lines: Any) -> list[LineInput]:
    """Map raw form lines to ``LineInput`` objects.

    Every line is checked, and all problems are reported together in one
    ``JournalFormError``. Business rules are not checked here, so a line with
    amount ``"0"`` passes this function and the posting service rejects it.

    Raises:
        JournalFormError: a line is not an object, or a field has the wrong
            type or format.
    """
    if not isinstance(raw_lines, Sequence) or isinstance(raw_lines, str | bytes):
        raise JournalFormError([_error(None, "lines", "Lines must be a list.")])

    errors: list[dict[str, Any]] = []
    parsed: list[LineInput] = []
    for number, raw in enumerate(raw_lines, start=1):
        line = _parse_line(number, raw, errors)
        if line is not None:
            parsed.append(line)

    if errors:
        raise JournalFormError(errors)
    return parsed


def _parse_line(number: int, raw: Any, errors: list[dict[str, Any]]) -> LineInput | None:
    if not isinstance(raw, Mapping):
        errors.append(_error(number, "line", "Each line must be an object."))
        return None

    before = len(errors)
    account_code = _parse_account_code(number, raw.get("account"), errors)
    side = _parse_side(number, raw.get("side"), errors)
    amount = _parse_amount(number, raw.get("amount"), errors)
    override = _parse_classification(number, raw.get("classification_override"), errors)
    reason = _parse_override_reason(number, raw.get("override_reason"), override, errors)

    if len(errors) > before or account_code is None or side is None or amount is None:
        return None
    return LineInput(
        account_code=account_code,
        side=side,
        amount=amount,
        classification_override=override,
        override_reason=reason,
    )


def _parse_account_code(number: int, raw: Any, errors: list[dict[str, Any]]) -> str | None:
    if not isinstance(raw, Mapping):
        errors.append(_error(number, "account", "Account must be an object with a gl code."))
        return None
    gl = raw.get("gl")
    if not isinstance(gl, str) or not gl.strip():
        errors.append(_error(number, "account.gl", "Account GL code is required."))
        return None
    return gl.strip()


def _parse_side(number: int, raw: Any, errors: list[dict[str, Any]]) -> Side | None:
    side = raw.strip().lower() if isinstance(raw, str) else None
    if side == "debit" or side == "credit":
        return side
    errors.append(_error(number, "side", "Side must be debit or credit."))
    return None


def _parse_amount(number: int, raw: Any, errors: list[dict[str, Any]]) -> Decimal | None:
    text = raw.strip() if isinstance(raw, str) else None
    if text is None or not _AMOUNT_PATTERN.fullmatch(text):
        errors.append(
            _error(
                number,
                "amount",
                'Amount must be a string of digits with an optional decimal point, such as "12000.00".',
            )
        )
        return None
    return Decimal(text)


def _parse_classification(
    number: int, raw: Any, errors: list[dict[str, Any]]
) -> Classification | None:
    if raw is None:
        return None
    text = raw.strip() if isinstance(raw, str) else None
    if text is None:
        errors.append(_error(number, "classification_override", "Classification must be text."))
        return None
    if not text:
        return None
    try:
        return Classification(text)
    except ValueError:
        errors.append(
            _error(
                number,
                "classification_override",
                "Classification must be current or non_current.",
            )
        )
        return None


def _parse_override_reason(
    number: int,
    raw: Any,
    override: Classification | None,
    errors: list[dict[str, Any]],
) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        errors.append(_error(number, "override_reason", "Override reason must be text."))
        return None
    if override is None:
        # A reason without an override would be dropped silently by the service, so reject it.
        if raw.strip():
            errors.append(
                _error(
                    number,
                    "override_reason",
                    "Override reason needs a classification_override.",
                )
            )
        return None
    # A blank reason is passed through so the domain rule reports override_reason_required.
    return raw


def post_journal_from_form(
    session: Session,
    *,
    posting_date: str | date | None,
    description: Any,
    lines: Any,
) -> JournalEntry:
    """Parse raw journal form values, then post them with ``post_journal_entry``.

    Raises:
        JournalFormError: a form value is malformed. Nothing is written.
        DomainError: any business rule fails. See ``post_journal_entry``.
    """
    parsed_date = parse_posting_date(posting_date)
    parsed_description = parse_description(description)
    parsed_lines = parse_journal_lines(lines)
    return post_journal_entry(session, parsed_date, parsed_description, parsed_lines)
