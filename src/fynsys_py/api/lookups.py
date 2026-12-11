"""Small lookups shared by the routers."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from fynsys_py.domain.errors import DomainError
from fynsys_py.repositories.models import Account


def account_by_code(session: Session, code: str) -> Account:
    """Return the account with ``code``, or raise ``account_not_found``."""
    account = session.scalar(select(Account).where(Account.code == code))
    if account is None:
        raise DomainError(
            "account_not_found",
            f"Account {code} does not exist.",
            {"account_code": code},
        )
    return account
