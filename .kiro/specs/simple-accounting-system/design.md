# Design Document: Simple Accounting System

## Overview

Simple Accounting System records personal finance as double-entry journal entries. Each account has a type (Asset, Liability, Equity, Revenue, Expense). Asset and Liability accounts also carry a Current or Non-Current classification. The classification is copied onto each journal line when the line is posted, so reports group balances from the journal, not from the live account master.

Key decisions:

1. **Classification from the Chart of Accounts.** An Account stores its Classification. A Journal_Line copies it at posting time. Changing an Account later does not rewrite history. Per-line overrides are allowed only on accounts flagged `allow_override`, and each override needs a reason.
2. **Balanced entries only.** A Journal_Entry is rejected unless total debit equals total credit. This is enforced in the service layer and backed by a database check on the entry totals.
3. **Reconciliation compares book balance with an external balance.** The book balance is `sum(debit) - sum(credit)` up to the reconciliation date, for Asset accounts.
4. **Adjustments are postings, not edits.** An Adjustment creates a Journal_Entry that clears the Reconciliation_Difference. A posted Adjustment is never changed. Cancelling it creates a Reversal.
5. **Balance Sheet is computed from journal lines.** Assets are grouped by line Classification, Liabilities likewise, and Equity includes the period result from Revenue and Expense.
6. **Monetary values use `Decimal`.** IDR amounts are stored as `NUMERIC(18,2)` in PostgreSQL. Foreign amounts and units use more decimals (`NUMERIC(18,6)`). Floats are not used.
7. **Base currency is IDR.** Every Journal_Line has an IDR amount. A line on a Foreign_Currency_Account also stores its foreign amount, computed as IDR divided by the Exchange_Rate of the posting date.
8. **Revaluation is cumulative.** A revaluation posts `target IDR value - current IDR book balance`. Running it again on the same date, or after a later rate change, posts only the new difference. No automatic reversal is needed.
9. **Investment valuation is a fair-value adjustment.** Investment units are tracked as Investment_Lots outside the journal. The journal holds only the IDR book balance, which is adjusted to Market_Value. The Transaction_Fee is an expense, not part of Acquisition_Cost.

Scope note: impairment, depreciation, and sale of investments (realized gain) are excluded from this iteration. Foreign currency handling covers the currencies stored in the Exchange_Rate table, with USD as the example in use.

## Architecture

The application is a layered FastAPI service:

```mermaid
flowchart TD
  UI[Input and View endpoints] --> API[FastAPI routers]
  API --> SVC[Service layer]
  SVC --> DOM[Domain rules: balance, classification, reconciliation]
  SVC --> REPO[Repositories: SQLAlchemy]
  REPO --> DB[(PostgreSQL)]
```

- **Routers** (`fynsys_py/api/`) validate request shape with Pydantic models and map domain errors to HTTP responses.
- **Services** (`fynsys_py/services/`) hold the business rules and run each write inside one database transaction.
- **Domain rules** (`fynsys_py/domain/`) are pure Python functions with no I/O. Balance checks, classification resolution, and difference calculation live here so they can be tested without a database.
- **Repositories** (`fynsys_py/repositories/`) use SQLAlchemy 2.x ORM and Alembic for migrations.

The existing `fynsys_py` package and the `fynsys-py` script entry point stay as they are.

## Components and Interfaces

### Chart of Accounts (Requirement 1)

```python
class AccountType(StrEnum):
    ASSET = "asset"
    LIABILITY = "liability"
    EQUITY = "equity"
    REVENUE = "revenue"
    EXPENSE = "expense"

class Classification(StrEnum):
    CURRENT = "current"
    NON_CURRENT = "non_current"

def validate_new_account(code: str, account_type: AccountType,
                         classification: Classification | None,
                         allow_override: bool) -> None:
    """Raises DomainError when classification presence does not match account_type."""
```

Rules:
- Asset and Liability require a Classification.
- Equity, Revenue, and Expense reject a Classification.
- A duplicate `code` is rejected by the unique constraint, and the service maps it to a domain error.

### Source Account Filter (Requirement 13)

`Account.is_cash` is a boolean. It is valid only for Asset accounts. The Journal_Entry form keeps an `is_cash_default` setting, which defaults to `true` for each new form. It is a form setting, not stored on the account.

```python
def search_accounts(query: str, limit: int = 20, cash_only: bool = False) -> list[Account]:
    """
    cash_only=True adds the filter account.is_cash = true (Requirement 13.3).
    The Source_Account field passes cash_only = form.is_cash_default.
    """
```

When `cash_only` is true and the result is empty, the UI shows "Tidak ada kas yang cocok" with an action that sets `is_cash_default` to false and reruns the search (Requirement 13.5).

### Inline Account Creation (Requirement 11)

Default code ranges, stored in a configuration table so they can change later:

| Account_Type | Range |
|---|---|
| Asset | 1000 to 1999 |
| Liability | 2000 to 2999 |
| Equity | 3000 to 3999 |
| Revenue | 4000 to 4999 |
| Expense | 5000 to 5999 |

```python
@dataclass(frozen=True)
class ProposedAccount:
    name: str
    account_type: AccountType              # any of the five types (Requirement 11.1)
    classification: Classification | None  # required for Asset and Liability at confirmation (Requirement 11.6)
    proposed_code: str                     # next unused code in the range (Requirement 11.2)

def find_similar_account(name: str) -> Account | None:
    """Case-insensitive match on trimmed name (Requirement 11.5)."""

def propose_account(name: str, account_type: AccountType) -> ProposedAccount:
    """Returns the lowest unused code in the range. Writes nothing to the database (Requirement 11.2)."""

def confirm_proposal(proposal: ProposedAccount, confirmed: bool) -> Account:
    """
    Raises NewAccountNotConfirmed when confirmed is False (Requirement 11.4).
    Raises ClassificationRequired when type is Asset or Liability and classification is missing (Requirement 11.6).
    Raises ProposedCodeTaken with a fresh proposal when the code was used meanwhile (Requirement 11.7).
    """

def post_with_new_accounts(posting_date: date, description: str,
                           lines: Sequence[LineInput],
                           new_accounts: Sequence[ProposedAccount],
                           confirmed: bool) -> JournalEntry:
    """
    Inserts the accounts and the journal entry in one transaction (Requirement 11.3).
    Codes are re-checked inside the transaction with a row lock on the range counter, so two
    concurrent posts cannot receive the same code.
    """
```

The two-step flow maps to two API calls. The first returns the proposal. The second posts with `confirmed: true`, plus the classification for Asset or Liability. The UI shows the proposal, collects the classification when needed, and then asks the user to confirm.

### Journal Posting (Requirements 2 and 3)

```python
@dataclass(frozen=True)
class LineInput:
    account_code: str
    side: Literal["debit", "credit"]
    amount: Decimal
    classification_override: Classification | None = None
    override_reason: str | None = None

def resolve_line_classification(account: Account, line: LineInput) -> Classification | None:
    """Returns the account classification, or the override when allowed and reasoned."""

def check_entry_balanced(lines: Sequence[LineInput]) -> None:
    """Raises UnbalancedEntryError(difference) when total debit != total credit."""

def post_journal_entry(posting_date: date, description: str,
                       lines: Sequence[LineInput]) -> JournalEntry: ...
```

The Journal_Entry form sends one or more Journal_Lines. Each line selects any Account and a debit or credit amount. No transaction type or category is stored, so income, expense, debt, and receivable postings all use the same path (Requirement 3.1). `post_journal_entry` rejects any line with an amount of zero or less (Requirement 3.4). The period summary takes its totals from the accounts that the lines selected (Requirement 3.2).

### Account Search (Requirement 12)

```python
def search_accounts(query: str, limit: int = 20) -> list[Account]:
    """
    Case-insensitive contains-match on code or name. LIKE wildcards in the query are escaped (Requirement 12.6).
    An exact code match is returned first (Requirement 12.2). Result count is capped at limit (Requirement 12.1).
    An empty query returns recently_used_accounts(10) (Requirement 12.3).
    """

def recently_used_accounts(limit: int = 10) -> list[Account]:
    """Accounts ordered by the latest posting_date of their journal lines."""
```

Every account reference returned by the server uses one object, `AccountRef`, with both `gl` and `account_name` set (Requirement 12.7). Search results, recent-account results, journal lines, and the selected field all use this object. Pydantic response models make both fields required, so the server cannot return one without the other. The client joins them for display, for example `5103` and `Makan` shown as `5103-Makan`.

```python
class AccountRef(BaseModel):
    gl: str             # e.g. "5103"
    account_name: str   # e.g. "Makan", always returned with gl
```

Search runs on PostgreSQL with a `btree` index on `account.code` and a `pg_trgm` GIN index on `account.name`. The API exposes `GET /accounts/search?q=&limit=`. If the result is empty, the client shows the create action from Requirement 11.1 with the typed text as the proposed name.

`summarize_period(start, end)` returns totals per Revenue and Expense account, using `Σ(credit) - Σ(debit)` for Revenue and `Σ(debit) - Σ(credit)` for Expense.

### Reconciliation (Requirement 4)

```python
def book_balance(lines: Iterable[JournalLine], as_of: date) -> Decimal:
    """sum(debit) - sum(credit) for lines with posting_date <= as_of."""

def reconciliation_difference(external_balance: Decimal, book: Decimal) -> Decimal:
    return external_balance - book

def reconciliation_status(difference: Decimal) -> Literal["reconciled", "unreconciled"]:
    return "reconciled" if difference == 0 else "unreconciled"
```

### Adjustment (Requirement 5)

```python
@dataclass(frozen=True)
class AdjustmentInput:
    reconciliation_id: int
    offset_account_code: str
    investigation_notes: str

def create_adjustment(data: AdjustmentInput) -> Adjustment:
    """
    Requires non-empty notes, a non-zero difference, and an unreconciled reconciliation.
    Posts a Journal_Entry:
      difference > 0  -> debit Asset account, credit offset account
      difference < 0  -> credit Asset account, debit offset account
    Amount is abs(difference). Then recalculates the reconciliation.
    """

def cancel_adjustment(adjustment_id: int) -> Reversal:
    """Posts a Reversal of the adjustment's Journal_Entry and marks the adjustment cancelled."""
```

Adjustments have no update or delete method. The database also blocks `UPDATE` and `DELETE` on posted adjustment rows through a trigger (see Data Models).

### Balance Sheet (Requirement 6)

```python
@dataclass(frozen=True)
class BalanceSheet:
    as_of: date
    current_assets: Decimal
    non_current_assets: Decimal
    current_liabilities: Decimal
    non_current_liabilities: Decimal
    equity_capital: Decimal          # Equity accounts
    period_result: Decimal           # Revenue - Expense up to as_of
    total_assets: Decimal
    total_liabilities: Decimal
    total_equity: Decimal
    is_balanced: bool                # total_assets == total_liabilities + total_equity
    imbalance: Decimal               # total_assets - (total_liabilities + total_equity)

def build_balance_sheet(lines: Iterable[JournalLine], accounts: Mapping[str, Account],
                        as_of: date) -> BalanceSheet: ...
```

Grouping uses each `JournalLine.classification` (Requirements 6.1, 6.2, 6.6). Asset balances are `debit - credit`. Liability and Equity balances are `credit - debit`. `period_result` is Revenue credits minus Expense debits, so Equity in the report includes it (Requirement 6.3).

Assets are shown in the report as positive values. Liabilities and Equity are also shown as positive values, which is standard for a Balance Sheet view.

### Currency and Exchange Rates (Requirement 7)

```python
@dataclass(frozen=True)
class ExchangeRate:
    currency: str          # ISO 4217, e.g. "USD"
    rate_date: date
    idr_per_unit: Decimal

def save_exchange_rate(currency: str, idr_per_unit: Decimal,
                       rate_date: date | None = None) -> ExchangeRate:
    """rate_date defaults to date.today() (system date). Rejects a duplicate (currency, rate_date)."""

def get_exchange_rate(currency: str, on: date) -> Decimal:
    """Raises MissingRateError when no rate is stored for that date."""

def to_foreign_amount(idr_amount: Decimal, rate: Decimal) -> Decimal:
    """idr_amount / rate, quantized to 6 decimal places (ROUND_HALF_UP)."""
```

`post_journal_entry` receives IDR amounts for every line. For a Foreign_Currency_Account, it calls `get_exchange_rate` on the posting date and stores `foreign_amount = to_foreign_amount(idr, rate)`. A missing rate rejects the whole entry (Requirement 7.7).

### Foreign Currency Revaluation (Requirement 8)

```python
@dataclass(frozen=True)
class RevaluationLine:
    account_code: str
    currency: str
    foreign_balance: Decimal     # sum(foreign_amount) up to as_of, signed debit positive
    target_idr: Decimal          # foreign_balance * rate(as_of)
    book_idr: Decimal            # sum(debit) - sum(credit) in IDR up to as_of
    difference: Decimal          # target_idr - book_idr

def revaluation_plan(as_of: date) -> list[RevaluationLine]:
    """
    For each Foreign_Currency_Account that is not an Investment_Account.
    Raises MissingRateError if any such currency has no rate on as_of (Requirement 8.5).
    Lines with difference == 0 are returned but not posted (Requirement 8.4).
    """

def post_revaluation(as_of: date, exchange_difference_account_code: str) -> list[JournalEntry]:
    """
    One Journal_Entry per line with non-zero difference (Requirement 8.3).
    Difference > 0: debit the foreign account, credit the exchange account.
    Difference < 0: credit the foreign account, debit the exchange account.
    """
```

### Investment Purchase and Valuation (Requirement 9)

```python
@dataclass(frozen=True)
class InvestmentPurchase:
    investment_account_code: str
    cash_account_code: str
    fee_expense_account_code: str
    purchase_date: date
    acquisition_cost_idr: Decimal      # > 0
    transaction_fee_idr: Decimal       # >= 0

def save_unit_price(account_code: str, unit_price_usd: Decimal,
                    price_date: date | None = None) -> UnitPrice:
    """price_date defaults to date.today(). Rejects a duplicate (account, price_date)."""

def record_investment_purchase(p: InvestmentPurchase) -> InvestmentLot:
    """
    Requires Unit_Price and Exchange_Rate on purchase_date (Requirement 9.7).
    units = acquisition_cost_idr / (unit_price * rate), quantized to 6 decimals.
    Posts: Dr investment (acquisition_cost), Dr fee expense (fee), Cr cash (acquisition + fee).
    Stores the Investment_Lot with units, cost, fee, unit price, and rate.
    """

@dataclass(frozen=True)
class LotValuation:
    lot_id: int
    market_value_idr: Decimal          # units * price(as_of) * rate(as_of)
    acquisition_cost_idr: Decimal
    unrealized_gain_idr: Decimal       # market_value_idr - acquisition_cost_idr
    price_effect_idr: Decimal          # units * (price(as_of) - purchase_price) * rate(as_of)
    currency_effect_idr: Decimal       # unrealized_gain_idr - price_effect_idr

def valuate_investment(account_code: str, as_of: date) -> list[LotValuation]:
    """Requires Unit_Price and Exchange_Rate on as_of (Requirement 9.7)."""

def post_investment_valuation(account_code: str, as_of: date,
                              gain_loss_account_code: str) -> JournalEntry | None:
    """
    book = IDR book balance of the investment account up to as_of.
    difference = sum(lot market values) - book.
    Returns None when difference is zero (Requirement 9.10).
    Otherwise posts Dr investment / Cr gain-loss account when positive, the reverse when negative.
    """
```

Currency effect is computed as the remainder. Its value matches `USD cost × (rate on as_of − purchase rate)`, up to the rounding of units. Property 19 checks this within a tolerance.

### Receipt Attachment (Requirement 10)

Receipts are stored in Cloudinary, the External_Image_Storage. The database keeps only the identifier and metadata. The Cloudinary API secret stays in `.env`, which is already listed in `.gitignore`.

```python
ALLOWED_RECEIPT_TYPES = {"image/jpeg", "image/png", "application/pdf"}
MAX_RECEIPT_BYTES = 5 * 1024 * 1024

@dataclass(frozen=True)
class ReceiptFile:
    filename: str
    content: bytes

def detect_receipt_type(content: bytes) -> str | None:
    """Identifies the type from file signatures (magic bytes), not from the file extension."""

def validate_receipt(file: ReceiptFile) -> str:
    """Returns the detected MIME type. Raises ReceiptRejectedError for size or type (Requirements 10.2 to 10.4)."""

def post_journal_entry_with_receipt(posting_date: date, description: str,
                                    lines: Sequence[LineInput],
                                    receipt: ReceiptFile | None) -> JournalEntry:
    """
    1. Validate the receipt and the lines (balance, classification, rates).
    2. Upload the receipt to Cloudinary as an authenticated (non-public) asset in folder "fynsys/receipts".
    3. Insert journal_entry, journal_line rows, and the receipt row in one database transaction.
    4. If step 3 fails, destroy the uploaded Cloudinary asset so no orphan file remains.
    """

def receipt_view_url(receipt_id: int, user) -> str:
    """Returns a short-lived signed URL for an authenticated Cloudinary asset (Requirement 10.8)."""
```

Cloudinary is called through its Python SDK. The SDK reads the connection from the `CLOUDINARY_URL` environment variable. Keep the Cloudinary free-plan credit pool in mind: storage, bandwidth, and transformations all use the same credits, so the app never requests image transformations, only the original file.

## Data Models

PostgreSQL schema (SQLAlchemy models; Alembic migration is the source of truth):

```mermaid
erDiagram
  ACCOUNT ||--o{ JOURNAL_LINE : "posted to"
  JOURNAL_ENTRY ||--|{ JOURNAL_LINE : contains
  JOURNAL_ENTRY ||--o| JOURNAL_ENTRY : "reversal of"
  RECONCILIATION ||--o{ ADJUSTMENT : has
  ADJUSTMENT ||--|| JOURNAL_ENTRY : "posted as"
  ACCOUNT ||--o{ RECONCILIATION : "reconciled"
  ACCOUNT ||--o{ ADJUSTMENT : "offset account"
```

| Table | Key columns | Constraints |
|---|---|---|
| `account` | `id`, `code` (unique), `name`, `account_type`, `classification` (nullable), `allow_override` (bool), `currency` (default `IDR`), `is_investment` (bool), `is_cash` (bool, default false) | `classification` IS NULL unless type is asset or liability; for asset/liability it is NOT NULL; `is_investment` and `is_cash` only for asset accounts |
| `journal_entry` | `id`, `posting_date`, `description`, `reversal_of_id` (nullable FK) | `reversal_of_id` unique when not null |
| `journal_line` | `id`, `entry_id` (FK), `account_id` (FK), `debit`, `credit` (IDR), `foreign_amount` (nullable, signed, NUMERIC(18,6)), `exchange_rate` (nullable), `classification` (nullable), `override_reason` (nullable) | `debit >= 0`, `credit >= 0`, exactly one of them > 0; `foreign_amount` NOT NULL only when the account currency is not IDR; `override_reason` NOT NULL when override is present |
| `exchange_rate` | `id`, `currency`, `rate_date`, `idr_per_unit` | unique (`currency`, `rate_date`); `idr_per_unit > 0` |
| `unit_price` | `id`, `account_id` (FK, investment only), `price_date`, `unit_price` (in account currency) | unique (`account_id`, `price_date`); `unit_price > 0` |
| `investment_lot` | `id`, `account_id` (FK), `journal_entry_id` (FK), `purchase_date`, `units` (NUMERIC(18,6)), `acquisition_cost` (IDR), `transaction_fee` (IDR), `purchase_unit_price`, `purchase_rate` | `units > 0`, `acquisition_cost > 0`, `transaction_fee >= 0` |
| `reconciliation` | `id`, `account_id` (FK, asset only), `as_of_date`, `external_balance`, `book_balance`, `difference`, `status` | status is `unreconciled` or `reconciled` |
| `adjustment` | `id`, `reconciliation_id` (FK), `journal_entry_id` (FK, unique), `offset_account_id` (FK), `amount`, `investigation_notes` (NOT NULL, non-empty), `status` (`posted` or `cancelled`), `reversal_entry_id` (nullable FK) | `investigation_notes <> ''`; trigger blocks UPDATE and DELETE except the `status` and `reversal_entry_id` transition to cancelled |

| `receipt` | `id`, `journal_entry_id` (FK, unique), `external_id` (Cloudinary public_id), `file_format`, `file_bytes`, `original_filename`, `uploaded_at` | one receipt per journal entry; `file_bytes <= 5242880`; no UPDATE or DELETE after the journal entry is posted (same trigger style as `adjustment`) |

Balance rule across `journal_entry`: the service layer enforces that `SUM(debit) = SUM(credit)` before commit. A deferred constraint trigger performs the same check in PostgreSQL as a second guard.

Classification is stored on `journal_line` as a snapshot. The Account record is the default source only.

## Error Handling

| Situation | Behavior | Requirement |
|---|---|---|
| Asset or Liability account without classification | Reject with 422, `classification_required` | 1.2 |
| Equity, Revenue, or Expense account with classification | Reject with 422, `classification_not_allowed` | 1.3 |
| Duplicate account code | Reject with 409, `account_code_exists`, existing account unchanged | 1.4 |
| Override on account where `allow_override` is false | Reject entry with 422, `override_not_allowed` | 2.3 |
| Override with empty reason | Reject entry with 422, `override_reason_required` | 2.2, 2.4 |
| Entry debit differs from credit | Reject entry with 422, response includes `difference` | 2.6 |
| Amount zero or negative | Reject with 422, `amount_must_be_positive` | 3.4 |
| Adjustment with empty notes | Reject with 422, `investigation_notes_required` | 5.3 |
| Adjustment on reconciled reconciliation | Reject with 409, `reconciliation_already_closed` | 5.1 |
| Update or delete of posted adjustment | Blocked by service and DB trigger; returns 409 | 5.6 |
| Balance sheet imbalance | Return 200 with `is_balanced: false` and `imbalance`; UI shows warning | 6.4, 6.5 |
| Entry on foreign account with no rate on posting date | Reject with 422, `exchange_rate_missing` | 7.7 |
| Duplicate exchange rate for currency and date | Reject with 409, `exchange_rate_exists`, existing rate kept | 7.4 |
| Revaluation with no rate on revaluation date | Reject with 422, `exchange_rate_missing`; no entries posted | 8.5 |
| Investment purchase with amount ≤ 0 or fee < 0 | Reject with 422, `invalid_purchase_amount` | 9.3 |
| Purchase or valuation with no Unit_Price or Exchange_Rate on that date | Reject with 422, `price_or_rate_missing` | 9.7 |
| Duplicate Unit_Price for account and date | Reject with 409, `unit_price_exists`, existing price kept | 9.5 |
| Posting with a new account and no confirmation | Reject with 409, `new_account_not_confirmed`; nothing written | 11.4 |
| Asset or Liability confirmed without classification | Reject with 422, `classification_required`; nothing written | 11.6 |
| Proposed code taken before confirmation | Reject with 409, `proposed_code_taken`, body includes a new proposal | 11.7 |
| Code range exhausted | Reject with 422, `code_range_exhausted` | 11.2 |
| Receipt larger than 5 MB | Reject with 422, `receipt_too_large`; entry not posted | 10.3 |
| Receipt content not JPG, PNG, or PDF | Reject with 422, `receipt_type_not_allowed`; entry not posted | 10.2, 10.4 |
| Cloudinary unavailable during posting | Reject with 503, `receipt_storage_unavailable`; no journal line written | 10.6 |
| Database failure after receipt upload | Roll back, destroy the uploaded asset, return 500 | 10.5 |

All write operations run in a single transaction. If any step fails, the transaction rolls back. A failed adjustment never leaves a partial journal entry behind.

Errors use one shape: `{"error": "<code>", "message": "<text>", "details": {...}}`.

## API Design

The API is JSON over HTTP under the prefix `/api/v1`. The conventions are:

- **Amounts** are strings with two decimals for IDR (`"12000.00"`) and six decimals for units and foreign amounts. Clients never send or receive floats for money.
- **Dates** use ISO 8601 (`"2026-12-11"`). A missing `posting_date` means the current system date.
- **Account references** always use the `AccountRef` object (`gl` and `account_name` together, Requirement 12.7). Requests may send only `gl` for an existing account. Responses always return both fields.
- **Field names** are English and snake_case. The API does not have `type` or `category` fields for journal lines.
- **Errors** use one envelope: `{"error": "<code>", "message": "<text>", "details": {...}}`.
- **Receipts** are sent as `multipart/form-data`. The JSON part is named `entry` and the file part is named `receipt`.

### Endpoint summary

| Method | Path | Purpose | Requirements |
|---|---|---|---|
| GET | `/api/v1/accounts/search?q=&limit=&cash_only=` | Search accounts | 12.1, 12.2, 13.3, 13.4 |
| GET | `/api/v1/accounts/recent?limit=` | Recently used accounts | 12.3 |
| POST | `/api/v1/account-proposals` | Propose a new account, no write | 11.2 |
| POST | `/api/v1/journal-entries` | Post a journal entry, with optional new accounts and receipt | 2.5, 3.1, 3.4, 10.1, 11.3, 11.4 |
| GET | `/api/v1/journal-entries/{id}` | Read a posted journal entry | 10.8 |
| POST | `/api/v1/exchange-rates` | Save an exchange rate | 7.3, 7.4, 7.5 |
| POST | `/api/v1/unit-prices` | Save a unit price | 9.4, 9.5 |
| POST | `/api/v1/investment-purchases` | Record an index purchase | 9.1, 9.2, 9.3, 9.7 |
| POST | `/api/v1/revaluations` | Preview or post a revaluation | 8.1 to 8.5 |
| POST | `/api/v1/investment-valuations` | Preview or post a valuation | 9.6, 9.8, 9.9, 9.10 |
| GET | `/api/v1/reports/balance-sheet?as_of=` | Balance sheet | 6.1 to 6.5 |
| GET | `/api/v1/reports/income-expense?from=&to=` | Income and expense summary | 3.3 |

### Account search

`GET /api/v1/accounts/search?q=makan&limit=20&cash_only=false`

```json
{
  "query": "makan",
  "cash_only": false,
  "results": [
    {
      "account": { "gl": "5103", "account_name": "Makan" },
      "account_type": "expense",
      "classification": null,
      "is_cash": false
    },
    {
      "account": { "gl": "5104", "account_name": "Makan Siang Kantor" },
      "account_type": "expense",
      "classification": null,
      "is_cash": false
    }
  ]
}
```

With `cash_only=true` and no match, `results` is empty. The client then shows the option to search all accounts (Requirement 13.5).

### Propose a new account

`POST /api/v1/account-proposals`

```json
{ "name": "Minum", "account_type": "expense" }
```

```json
{
  "account": { "gl": "5105", "account_name": "Minum" },
  "account_type": "expense",
  "classification": null,
  "requires_classification": false
}
```

For `account_type` `asset` or `liability`, `requires_classification` is `true`. The client then asks the user for Current or Non-current before confirmation.

### Post a journal entry

`POST /api/v1/journal-entries` with `multipart/form-data`.

Part `entry`:

```json
{
  "posting_date": "2026-12-11",
  "description": "Minum es teh",
  "new_accounts": [
    {
      "proposed_gl": "5105",
      "account_name": "Minum",
      "account_type": "expense",
      "classification": null,
      "confirmed": true
    }
  ],
  "lines": [
    { "side": "debit", "account": { "gl": "5105" }, "amount": "12000.00" },
    { "side": "credit", "account": { "gl": "1101" }, "amount": "12000.00" }
  ]
}
```

Part `receipt` is optional and holds one JPG, PNG, or PDF file of at most 5 MB.

Success, status `201`:

```json
{
  "id": 1042,
  "posting_date": "2026-12-11",
  "description": "Minum es teh",
  "lines": [
    {
      "side": "debit",
      "account": { "gl": "5105", "account_name": "Minum" },
      "amount": "12000.00",
      "classification": null,
      "foreign_amount": null,
      "exchange_rate": null
    },
    {
      "side": "credit",
      "account": { "gl": "1101", "account_name": "Kas Brimo 1" },
      "amount": "12000.00",
      "classification": "current",
      "foreign_amount": null,
      "exchange_rate": null
    }
  ],
  "receipt": null
}
```

When `receipt` is present, it returns `{ "file_format": "jpg", "file_bytes": 204800, "view_url": "..." }`. The URL is signed and expires.

Error, status `409`, when the proposed code was taken before confirmation:

```json
{
  "error": "proposed_code_taken",
  "message": "GL 5105 sudah dipakai. Gunakan usulan baru.",
  "details": {
    "new_proposal": {
      "account": { "gl": "5106", "account_name": "Minum" },
      "account_type": "expense",
      "classification": null,
      "requires_classification": false
    }
  }
}
```

Other errors use the same envelope. Examples are `unbalanced_entry` with `details.difference`, `exchange_rate_missing` with `details.currency` and `details.posting_date`, and `receipt_too_large`.

### Exchange rate and unit price

`POST /api/v1/exchange-rates`

```json
{ "currency": "USD", "idr_per_unit": "15000.00", "rate_date": "2026-12-11" }
```

`rate_date` is optional and defaults to the current system date. A duplicate date returns `409` with `exchange_rate_exists`.

`POST /api/v1/unit-prices`

```json
{
  "account": { "gl": "1501" },
  "unit_price": "120.000000",
  "price_date": "2026-12-11"
}
```

### Investment purchase

`POST /api/v1/investment-purchases`

```json
{
  "posting_date": "2026-12-11",
  "investment_account": { "gl": "1501" },
  "cash_account": { "gl": "1101" },
  "fee_expense_account": { "gl": "5106" },
  "acquisition_cost": "10000000.00",
  "transaction_fee": "50000.00"
}
```

Response, status `201`:

```json
{
  "lot_id": 7,
  "units": "83.333333",
  "acquisition_cost": "10000000.00",
  "transaction_fee": "50000.00",
  "purchase_unit_price": "120.000000",
  "purchase_rate": "15000.00",
  "journal_entry_id": 1043
}
```

### Revaluation

`POST /api/v1/revaluations` with `"mode": "preview"` returns lines without writing anything. `"mode": "post"` writes one journal entry per line with a non-zero difference.

```json
{
  "as_of": "2026-12-31",
  "mode": "preview",
  "exchange_difference_account": { "gl": "4900" }
}
```

```json
{
  "as_of": "2026-12-31",
  "mode": "preview",
  "lines": [
    {
      "account": { "gl": "1201", "account_name": "Tabungan Valas" },
      "currency": "USD",
      "foreign_balance": "1000.000000",
      "target_idr": "15000000.00",
      "book_idr": "10000000.00",
      "difference_idr": "5000000.00"
    }
  ]
}
```

### Investment valuation

`POST /api/v1/investment-valuations` takes `as_of`, `mode` (`preview` or `post`), and `gain_loss_account`. Preview returns each lot with `market_value`, `unrealized_gain`, `price_effect`, and `currency_effect`. Post also returns the created `journal_entry_id`, or `null` when the difference is zero (Requirement 9.10).

### Balance sheet

`GET /api/v1/reports/balance-sheet?as_of=2026-12-31`

```json
{
  "as_of": "2026-12-31",
  "assets": {
    "current": "25000000.00",
    "non_current": "10050000.00",
    "total": "35050000.00"
  },
  "liabilities": {
    "current": "2000000.00",
    "non_current": "0.00",
    "total": "2000000.00"
  },
  "equity": {
    "capital": "30000000.00",
    "period_result": "3050000.00",
    "total": "33050000.00"
  },
  "is_balanced": true,
  "imbalance": "0.00"
}
```

## Testing Strategy

- **Property-based tests (Hypothesis)** cover the domain rules in `fynsys_py/domain/`. These are pure functions, so each test can run at least 100 generated examples without a database.
- **Example-based unit tests (pytest)** cover the specific messages, the income and expense helpers, and the error codes listed above.
- **Integration tests (pytest with a PostgreSQL test container)** cover the database constraints, the immutability trigger on adjustments, and the full flow: create accounts, post income and expense, reconcile, adjust, cancel, and view the balance sheet.
- **API tests (FastAPI `TestClient`)** cover request validation and HTTP status mapping.

Correctness properties are listed below. Each maps to one property-based test.

## Correctness Properties

*A property is a characteristic or behavior that should hold across all valid executions of a system. Properties bridge human-readable specifications and machine-verifiable correctness guarantees.*

### Property 1: Classification presence matches account type

*For any* account creation input, the account is accepted if and only if its Classification is present when its Account_Type is Asset or Liability, and absent for Equity, Revenue, or Expense.

**Validates: Requirements 1.2, 1.3**

### Property 2: Line classification is inherited from the account

*For any* Asset or Liability account with allow_override false or no override given, and *for any* posted Journal_Line to that account, the stored Journal_Line Classification equals the Classification of the account at posting time.

**Validates: Requirements 2.1**

### Property 3: Overrides require permission and a reason

*For any* Journal_Line with a Classification_Override, the entry is accepted if and only if the account has allow_override true and the override_reason is a non-blank string.

**Validates: Requirements 1.5, 2.2, 2.3, 2.4**

### Property 4: Entries balance exactly

*For any* list of Journal_Lines, the entry is accepted if and only if the sum of debit amounts equals the sum of credit amounts, and when rejected, the reported difference equals total debit minus total credit.

**Validates: Requirements 2.5, 2.6**

### Property 5: Two-account entries are accepted and appear in the period summary

*For any* Expense Account, any Asset or Liability Account, and any positive amount, posting a debit line to the Expense Account and a credit line to the other Account with that amount creates a balanced two-line Journal_Entry, and the amount appears in the Expense total of the period summary for that posting date.

**Validates: Requirements 3.1, 3.2**

### Property 6: Non-positive amounts are rejected

*For any* amount less than or equal to zero, recording an income or an expense is rejected and no Journal_Entry is created.

**Validates: Requirements 3.4**

### Property 7: Period summary matches a reference model

*For any* set of Journal_Entries and any period, the summary total for each Revenue account equals the sum of its credits minus its debits within the period, and the summary total for each Expense account equals the sum of its debits minus its credits within the period.

**Validates: Requirements 3.3**

### Property 8: Book balance matches a reference model

*For any* set of Journal_Lines and any as-of date, the book balance equals the sum of debits minus the sum of credits for lines with posting date on or before that date.

**Validates: Requirements 4.1**

### Property 9: Reconciliation difference and status are consistent

*For any* external balance and book balance, the Reconciliation_Difference equals external minus book, and the status is reconciled if and only if the difference equals zero, otherwise unreconciled.

**Validates: Requirements 4.2, 4.3, 4.4**

### Property 10: Blank investigation notes are rejected

*For any* string composed only of whitespace or empty, creating an Adjustment with that string as Investigation_Notes is rejected and no Journal_Entry is posted.

**Validates: Requirements 5.2, 5.3**

### Property 11: Posted adjustment closes the reconciliation difference

*For any* Unreconciled reconciliation with a non-zero Reconciliation_Difference, posting an Adjustment for that difference and an offsetting Account results in a recalculated Reconciliation_Difference of zero and a status of reconciled.

**Validates: Requirements 5.4, 5.5**

### Property 12: Cancelling an adjustment restores the original balances

*For any* posted Adjustment, after cancellation, the book balance of every Account equals its balance before the Adjustment was posted, both the original Journal_Entry and its Reversal exist, and the original Adjustment record is still present with status cancelled.

**Validates: Requirements 5.7**

### Property 13: Each balance sheet line is grouped into exactly one current or non-current bucket

*For any* set of balanced Journal_Entries and any as-of date, total current assets plus total non-current assets equals total assets, total current liabilities plus total non-current liabilities equals total liabilities, and each Journal_Line contributes to the bucket named by its own Classification, including overridden classifications.

**Validates: Requirements 6.1, 6.2, 6.6**

### Property 14: Equity includes the period result

*For any* set of balanced Journal_Entries and any as-of date, the reported total equity equals the sum of Equity account balances plus the sum of Revenue credits minus Revenue debits minus Expense debits plus Expense credits up to that date.

**Validates: Requirements 6.3**

### Property 15: Accounting equation holds for balanced journals

*For any* set of balanced Journal_Entries and any as-of date, total assets equals total liabilities plus total equity, and the reported `is_balanced` flag is true with `imbalance` equal to zero.

**Validates: Requirements 6.4**

### Property 16: Foreign amount converts back to the IDR amount

*For any* IDR amount and any positive Exchange_Rate, posting that IDR amount to a Foreign_Currency_Account stores a foreign amount F such that F multiplied by the Exchange_Rate differs from the IDR amount by at most the rounding tolerance of 0.5 × 10⁻⁶ multiplied by the Exchange_Rate.

**Validates: Requirements 7.6**

### Property 17: Revaluation closes the difference and is idempotent

*For any* set of Journal_Entries on non-investment Foreign_Currency_Accounts and any Exchange_Rate on the revaluation date, after posting the revaluation, the target IDR value minus the IDR book balance equals zero for every such account, and running the revaluation again for the same date posts no Journal_Entry.

**Validates: Requirements 8.1, 8.2, 8.3, 8.4**

### Property 18: Purchase entry and units are consistent

*For any* Acquisition_Cost greater than zero, Transaction_Fee of zero or more, Unit_Price greater than zero, and Exchange_Rate greater than zero, the purchase entry balances, the Investment_Account is debited exactly the Acquisition_Cost, the fee expense is debited exactly the Transaction_Fee, the cash account is credited the sum of both, and the stored units multiplied by Unit_Price and Exchange_Rate differ from the Acquisition_Cost by at most the rounding tolerance of the units.

**Validates: Requirements 9.1, 9.2**

### Property 19: Market value and unrealized gain decompose into price and currency effects

*For any* Investment_Lot and any valuation date with a Unit_Price and Exchange_Rate, the market value equals units multiplied by the valuation Unit_Price and the valuation Exchange_Rate, the price effect plus the currency effect equals the market value minus the Acquisition_Cost, and the currency effect is within rounding tolerance of the USD cost of the lot multiplied by the change in Exchange_Rate.

**Validates: Requirements 9.6, 9.8**

### Property 20: Valuation posting sets the book value to market value and is idempotent

*For any* Investment_Account with lots and any valuation date with a Unit_Price and Exchange_Rate, after posting the valuation, the IDR book balance of the investment account equals the total Market_Value, and posting the valuation again for the same date posts no Journal_Entry.

**Validates: Requirements 9.9, 9.10**

### Property 21: Invalid purchase amounts are rejected

*For any* Acquisition_Cost less than or equal to zero, or any Transaction_Fee less than zero, recording a purchase is rejected and no Journal_Entry or Investment_Lot is created.

**Validates: Requirements 9.3**

### Property 24: Account search is sound, complete up to the limit, and exact-code first

*For any* Chart_of_Accounts and any query string, every returned Account has a code or name that contains the query ignoring letter case, the number of results equals the smaller of the limit and the number of matching Accounts, and when an Account's code equals the query exactly, that Account is the first result.

**Validates: Requirements 12.1, 12.2**

### Property 25: Cash filter returns only cash accounts and is a subset of the unfiltered search

*For any* Chart_of_Accounts and any query, the results with `cash_only` true contain only Accounts whose `is_cash` is true, and every such result also appears in the results with `cash_only` false.

**Validates: Requirements 13.3, 13.4**

### Property 23: Inline account codes are unique and stay in their range

*For any* sequence of inline account creations with any mix of Account_Types, every confirmed code is unique among all Accounts, and each code falls inside the Account_Code_Range of its Account_Type.

**Validates: Requirements 11.2**

### Property 22: Receipt acceptance matches type and size rules

*For any* file content and filename, the receipt is accepted if and only if the content signature identifies JPEG, PNG, or PDF and the size is at most 5 MB. The filename extension does not change the result.

**Validates: Requirements 10.2, 10.3, 10.4**

## Testing Notes for Property-Based Tests

- Library: Hypothesis, with `@settings(max_examples=100)` or higher.
- Generators build random Account sets (type, classification, allow_override), random balanced journal entries, and random amounts as `Decimal` with two decimal places.
- Properties 1 to 12 and 16 to 25 run on the pure domain functions. Property 24 runs on the search function against a generated in-memory Chart_of_Accounts. Property 22 uses generated byte strings and does not call Cloudinary. Properties 13 to 15 run on `build_balance_sheet` with in-memory journal lines. Tests for revaluation and investment valuation use in-memory exchange rates and unit prices as inputs.
- Each property test is tagged with a comment `# Feature: simple-accounting-system, Property N: <title>`.

## Out of Scope for this Iteration

- Impairment of assets and depreciation schedules.
- Selling investment units and realized gain or loss (next iteration; lot-based FIFO or average cost to be decided then).
- Automatic price or exchange rate fetching from external sources. Prices and rates are entered manually in this iteration.
- Multi-user authorization and audit trail beyond the posted-adjustment history.
- Reconciliation of Liability accounts. Reconciliation applies to Asset accounts only in this iteration.
