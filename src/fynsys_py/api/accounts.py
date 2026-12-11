"""Account endpoints: create, search, recently used, and inline proposals (Requirements 1, 11, 12, 13)."""

from fastapi import APIRouter, Query

from fynsys_py.api.deps import SessionDep
from fynsys_py.api.schemas import (
    AccountCreateIn,
    AccountListOut,
    AccountOut,
    AccountSearchOut,
    ProposalIn,
    ProposalOut,
)
from fynsys_py.api.serializers import account_out
from fynsys_py.domain.errors import DomainError
from fynsys_py.services.account_search import (
    SEARCH_LIMIT_MAX,
    AccountRef,
    recently_used_accounts,
    search_accounts,
    to_account_ref,
)
from fynsys_py.services.accounts import create_account
from fynsys_py.services.inline_accounts import (
    find_similar_account,
    propose_account,
)

router = APIRouter(tags=["accounts"])


@router.post("/accounts", status_code=201, response_model=AccountOut)
def create_account_endpoint(body: AccountCreateIn, session: SessionDep) -> AccountOut:
    """Create one account. A duplicate code returns 409 and leaves the existing account unchanged."""
    account = create_account(
        session,
        code=body.gl,
        name=body.account_name,
        account_type=body.account_type,
        classification=body.classification,
        allow_override=body.allow_override,
        currency=body.currency,
        is_cash=body.is_cash,
        is_investment=body.is_investment,
    )
    return account_out(account)


@router.get("/accounts/search", response_model=AccountSearchOut)
def search_accounts_endpoint(
    session: SessionDep,
    q: str = Query(default=""),
    limit: int = Query(default=SEARCH_LIMIT_MAX, ge=1),
    cash_only: bool = Query(default=False),
) -> AccountSearchOut:
    """Search by code or name. An exact code match comes first. An empty ``q`` returns recent accounts."""
    accounts = search_accounts(session, q, limit=limit, cash_only=cash_only)
    return AccountSearchOut(
        query=q,
        cash_only=cash_only,
        results=[account_out(account) for account in accounts],
    )


@router.get("/accounts/recent", response_model=AccountListOut)
def recent_accounts_endpoint(
    session: SessionDep,
    limit: int = Query(default=10, ge=1),
    cash_only: bool = Query(default=False),
) -> AccountListOut:
    """Accounts ordered by the latest posting date of their journal lines (Requirement 12.3)."""
    accounts = recently_used_accounts(
        session, limit=min(limit, SEARCH_LIMIT_MAX), cash_only=cash_only
    )
    return AccountListOut(results=[account_out(account) for account in accounts])


@router.post("/account-proposals", response_model=ProposalOut)
def propose_account_endpoint(body: ProposalIn, session: SessionDep) -> ProposalOut:
    """Propose the next unused code for a new account. Writes nothing (Requirement 11.2)."""
    name = body.name.strip()
    if not name:
        raise DomainError("account_name_required", "Account name must not be blank.")
    existing = find_similar_account(session, name)
    proposal = propose_account(session, name, body.account_type)
    return ProposalOut(
        account=AccountRef(gl=proposal.proposed_code, account_name=proposal.name),
        account_type=proposal.account_type,
        classification=None,
        requires_classification=proposal.requires_classification,
        existing_account=to_account_ref(existing) if existing is not None else None,
    )
