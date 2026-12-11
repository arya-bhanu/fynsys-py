# Implementation Plan: Simple Accounting System

## Overview

Tasks build the system from the data layer up. Pure domain rules come first so they can be tested with property-based tests before the database and API layers depend on them. Currency handling comes before revaluation and investment valuation because both depend on exchange rates and posting. Tasks marked with `*` are optional test tasks.

## Tasks

- [x] 1. Set up project and data layer
  - [x] 1.1 Configure dependencies and project layout
    - Add FastAPI, SQLAlchemy 2.x, Alembic, psycopg, Pydantic settings, pytest, Hypothesis, and testcontainers to `pyproject.toml`
    - Create packages `fynsys_py/domain`, `fynsys_py/services`, `fynsys_py/repositories`, `fynsys_py/api`
    - Load the PostgreSQL URL from an environment variable
    - _Requirements: 7.1_

  - [x] 1.2 Define SQLAlchemy models and Alembic migration
    - Create tables `account`, `journal_entry`, `journal_line`, `reconciliation`, `adjustment`, `exchange_rate`, `unit_price`, `investment_lot`, and `receipt`
    - Add `currency`, `is_investment`, and `is_cash` to `account`, and `foreign_amount` and `exchange_rate` to `journal_line`
    - Add a check constraint that `is_cash` and `is_investment` are true only for Asset accounts
    - Add unique constraint on `account.code`, unique constraints on `exchange_rate` (currency, rate_date) and `unit_price` (account_id, price_date), and the check constraints from the design
    - _Requirements: 1.1, 1.2, 1.3, 1.4, 7.2, 7.3, 9.4, 9.5_

  - [x] 1.3 Add immutability trigger and balance guard in the database
    - Block UPDATE and DELETE on posted `adjustment` rows, except the transition to `cancelled` with `reversal_entry_id`
    - Add a deferred constraint trigger that rejects a `journal_entry` whose debit and credit totals differ
    - _Requirements: 2.5, 5.6_

  - [x]* 1.4 Write integration tests for database constraints and triggers
    - Test the account classification rules, duplicate code rejection, duplicate exchange rate and unit price rejection, the balance guard, and the adjustment immutability trigger against a PostgreSQL test container
    - _Requirements: 1.3, 1.4, 2.5, 5.6, 7.4, 9.5_

- [x] 2. Implement Chart of Accounts and journal rules
  - [x] 2.1 Implement account types, classification, and account validation
    - Define `AccountType` and `Classification` enums
    - Implement `validate_new_account` that requires classification for Asset and Liability and rejects it for Equity, Revenue, and Expense
    - _Requirements: 1.1, 1.2, 1.3_

  - [ ]* 2.2 Write property test for classification presence
    - **Property 1: Classification presence matches account type**
    - **Validates: Requirements 1.2, 1.3**
    - Use Hypothesis to generate account types, optional classifications, and override flags; run at least 100 examples

  - [x] 2.3 Implement journal line input and classification resolution
    - Define `LineInput` dataclass
    - Implement `resolve_line_classification` that returns the account classification by default, and the override only when `allow_override` is true and a non-blank reason exists
    - Implement `check_entry_balanced` that raises `UnbalancedEntryError` with the difference when debit and credit totals differ
    - _Requirements: 1.5, 2.1, 2.2, 2.3, 2.4, 2.5, 2.6_

  - [ ]* 2.4 Write property test for line classification inheritance
    - **Property 2: Line classification is inherited from the account**
    - **Validates: Requirements 2.1**
    - Generate Asset and Liability accounts and lines without override; run at least 100 examples

  - [ ]* 2.5 Write property test for override permission and reason
    - **Property 3: Overrides require permission and a reason**
    - **Validates: Requirements 1.5, 2.2, 2.3, 2.4**
    - Generate overrides with blank, whitespace, and valid reasons, on accounts with both flag values; run at least 100 examples

  - [ ]* 2.6 Write property test for entry balance
    - **Property 4: Entries balance exactly**
    - **Validates: Requirements 2.5, 2.6**
    - Generate random line lists and check acceptance equals balance and that the reported difference equals debit minus credit; run at least 100 examples

- [x] 3. Implement posting, income and expense, and period summary
  - [x] 3.1 Implement `post_journal_entry` and account creation service
    - Run each write in one transaction and roll back on any failure
    - Snapshot the resolved classification onto each `journal_line`
    - Map duplicate account codes to a domain error
    - _Requirements: 1.4, 2.1, 2.5, 2.6_

  - [x] 3.2 Implement line-based posting from the journal form
    - Accept Journal_Lines that each select any Account, with no transaction type or category field
    - Reject any Journal_Line with an amount less than or equal to zero
    - _Requirements: 3.1, 3.2, 3.4_

  - [ ]* 3.3 Write property test for two-account entries
    - **Property 5: Two-account entries are accepted and appear in the period summary**
    - **Validates: Requirements 3.1, 3.2**
    - Generate Expense and Asset or Liability accounts with positive `Decimal` amounts; run at least 100 examples

  - [ ]* 3.4 Write property test for non-positive amount rejection
    - **Property 6: Non-positive amounts are rejected**
    - **Validates: Requirements 3.4**
    - Generate amounts less than or equal to zero; run at least 100 examples

  - [x] 3.5 Implement `summarize_period`
    - Compute Revenue totals as credits minus debits and Expense totals as debits minus credits within the period
    - _Requirements: 3.3_

  - [ ]* 3.6 Write property test for period summary reference model
    - **Property 7: Period summary matches a reference model**
    - **Validates: Requirements 3.3**
    - Compare `summarize_period` with a simple reference implementation over random entries; run at least 100 examples

  - [x] 3.7 Implement receipt validation and attachment during posting
    - Detect file type from magic bytes (JPEG, PNG, PDF) and reject files above 5 MB or with other types
    - Load the Cloudinary connection from `CLOUDINARY_URL` in `.env`
    - Upload the receipt as an authenticated asset in folder `fynsys/receipts` before the database transaction
    - Insert the `receipt` row in the same transaction as the journal entry; if that transaction fails, destroy the uploaded asset
    - Reject the posting with `receipt_storage_unavailable` when Cloudinary cannot be reached
    - _Requirements: 10.1, 10.2, 10.3, 10.4, 10.5, 10.6_

  - [ ]* 3.8 Write property test for receipt acceptance
    - **Property 22: Receipt acceptance matches type and size rules**
    - **Validates: Requirements 10.2, 10.3, 10.4**
    - Generate byte strings with random signatures, sizes around 5 MB, and filenames with random extensions; run at least 100 examples

  - [x] 3.9 Implement inline account creation from the journal form
    - Store the default Account_Code_Range table as configuration
    - Implement `find_similar_account` with case-insensitive matching on the trimmed name
    - Implement `propose_account` that returns the lowest unused code in the range without writing
    - Implement `post_with_new_accounts` that raises `NewAccountNotConfirmed` when not confirmed, and otherwise creates the accounts and the entry in one transaction
    - Allocate codes under a row lock on the range counter so concurrent posts cannot share a code
    - Require a Classification for Asset and Liability at confirmation (`classification_required`), and reject a Classification for Equity, Revenue, and Expense using the Requirement 1.3 rule
    - Return a fresh proposal with `proposed_code_taken` when the proposed code was used before confirmation
    - _Requirements: 11.1, 11.2, 11.3, 11.4, 11.5, 11.6, 11.7_

  - [x] 3.11 Implement account search and recently used accounts
    - Implement `search_accounts` with case-insensitive contains-match on code or name, escaping `%` and `_`, exact code first, a result cap of 20, and the `cash_only` filter for `is_cash` accounts
    - Implement `recently_used_accounts` ordered by the latest `posting_date` of each account's journal lines
    - Return every account reference as an `AccountRef` object (`gl` and `account_name` together) in search, recent-account, and journal line responses
    - Add the `pg_trgm` extension and GIN index on `account.name`
    - _Requirements: 12.1, 12.2, 12.3, 12.6, 12.7, 13.3, 13.4__

  - [ ]* 3.13 Write property test for the cash filter
    - **Property 25: Cash filter returns only cash accounts and is a subset of the unfiltered search**
    - **Validates: Requirements 13.3, 13.4**
    - Generate Charts of Accounts with random `is_cash` flags and compare filtered and unfiltered results; run at least 100 examples

  - [ ]* 3.12 Write property test for account search
    - **Property 24: Account search is sound, complete up to the limit, and exact-code first**
    - **Validates: Requirements 12.1, 12.2**
    - Generate random Charts of Accounts and query strings, including `%` and `_`; run at least 100 examples

  - [ ]* 3.10 Write property test for inline account codes
    - **Property 23: Inline account codes are unique and stay in their range**
    - **Validates: Requirements 11.2**
    - Generate sequences of creations with all five Account_Types; check uniqueness and range membership; run at least 100 examples

- [x] 4. Checkpoint: posting layer
  - Ensure all tests pass for tasks 1 to 3. Ask the user if questions arise.

- [x] 5. Implement currency and exchange rates
  - [x] 5.1 Implement exchange rate storage and lookup
    - Implement `save_exchange_rate` with the default rate date set to the system date, and reject a duplicate (currency, rate_date)
    - Implement `get_exchange_rate` that raises `MissingRateError` when no rate exists for that date
    - Implement `to_foreign_amount` that divides an IDR amount by the rate and quantizes to 6 decimals with ROUND_HALF_UP
    - _Requirements: 7.3, 7.4, 7.5, 7.7_

  - [x] 5.2 Convert IDR lines on foreign currency accounts during posting
    - In `post_journal_entry`, compute and store `foreign_amount` for each line on a Foreign_Currency_Account using the rate of the posting date
    - Reject the whole Journal_Entry when no rate exists for that date
    - _Requirements: 7.2, 7.6, 7.7_

  - [ ]* 5.3 Write property test for foreign amount round trip
    - **Property 16: Foreign amount converts back to the IDR amount**
    - **Validates: Requirements 7.6**
    - Generate IDR amounts and positive rates; check that `foreign_amount × rate` is within the rounding tolerance of the IDR amount; run at least 100 examples

- [x] 6. Implement reconciliation and adjustments
  - [x] 6.1 Implement book balance, difference, and status functions
    - `book_balance` returns debit sum minus credit sum up to the as-of date, for Asset accounts
    - `reconciliation_difference` returns external minus book
    - `reconciliation_status` returns reconciled only when the difference is zero
    - _Requirements: 4.1, 4.2, 4.3, 4.4_

  - [ ]* 6.2 Write property test for book balance reference model
    - **Property 8: Book balance matches a reference model**
    - **Validates: Requirements 4.1**
    - Compare with a reference sum over random lines and dates; run at least 100 examples

  - [ ]* 6.3 Write property test for difference and status consistency
    - **Property 9: Reconciliation difference and status are consistent**
    - **Validates: Requirements 4.2, 4.3, 4.4**
    - Generate random external and book balances; run at least 100 examples

  - [x] 6.4 Implement `create_adjustment`, `cancel_adjustment`, and adjustment listing
    - Require non-blank Investigation_Notes and an unreconciled reconciliation
    - Post the entry for the difference: debit the Asset account when the difference is positive, credit it when negative, and use the offset account on the opposite side
    - Link the adjustment to the journal entry and recalculate the reconciliation after posting
    - Cancel by posting a Reversal and marking the adjustment cancelled, without deleting the original
    - List adjustments with date, amount, offset account, and notes
    - _Requirements: 5.1, 5.2, 5.3, 5.4, 5.5, 5.6, 5.7, 5.8_

  - [ ]* 6.5 Write property test for blank notes rejection
    - **Property 10: Blank investigation notes are rejected**
    - **Validates: Requirements 5.2, 5.3**
    - Generate empty and whitespace-only strings; run at least 100 examples

  - [ ]* 6.6 Write property test for adjustment closing the difference
    - **Property 11: Posted adjustment closes the reconciliation difference**
    - **Validates: Requirements 5.4, 5.5**
    - Generate unreconciled states with non-zero differences; run at least 100 examples

  - [ ]* 6.7 Write property test for cancellation round trip
    - **Property 12: Cancelling an adjustment restores the original balances**
    - **Validates: Requirements 5.7**
    - Generate posted adjustments, cancel them, and compare balances before and after; run at least 100 examples

  - [ ]* 6.8 Write example tests for adjustment gating and immutability
    - Test that an adjustment is allowed only while unreconciled, that a posted adjustment cannot be updated or deleted, and that the adjustment list shows all required fields
    - _Requirements: 5.1, 5.6, 5.8_

- [x] 7. Implement Balance Sheet
  - [x] 7.1 Implement `build_balance_sheet`
    - Group assets and liabilities by each line's classification, including overrides
    - Compute equity as equity accounts plus period result (Revenue minus Expense)
    - Compute `is_balanced` and `imbalance`
    - _Requirements: 6.1, 6.2, 6.3, 6.4, 6.5, 6.6_

  - [ ]* 7.2 Write property test for classification partition
    - **Property 13: Each balance sheet line is grouped into exactly one current or non-current bucket**
    - **Validates: Requirements 6.1, 6.2, 6.6**
    - Generate balanced entries with random classifications and overrides; run at least 100 examples

  - [ ]* 7.3 Write property test for equity including period result
    - **Property 14: Equity includes the period result**
    - **Validates: Requirements 6.3**
    - Compare with a reference equity calculation over random entries; run at least 100 examples

  - [ ]* 7.4 Write property test for the accounting equation
    - **Property 15: Accounting equation holds for balanced journals**
    - **Validates: Requirements 6.4**
    - Generate random balanced journals and verify assets equal liabilities plus equity; run at least 100 examples

  - [ ]* 7.5 Write example test for imbalance warning
    - Inject unbalanced data and verify `is_balanced` is false and `imbalance` shows the difference
    - _Requirements: 6.5_

- [x] 8. Implement foreign currency revaluation
  - [x] 8.1 Implement `revaluation_plan` and `post_revaluation`
    - For each non-investment Foreign_Currency_Account, compute target IDR as foreign balance times the rate on the revaluation date, and the difference against the IDR book balance
    - Reject the whole run with `MissingRateError` when any currency has no rate on that date
    - Post one Journal_Entry per account with a non-zero difference, against the user-selected exchange difference account, on the side that offsets the difference
    - _Requirements: 8.1, 8.2, 8.3, 8.4, 8.5_

  - [ ]* 8.2 Write property test for revaluation closing the difference
    - **Property 17: Revaluation closes the difference and is idempotent**
    - **Validates: Requirements 8.1, 8.2, 8.3, 8.4**
    - Generate foreign account states and rates, post revaluation, check that the recalculated difference is zero, and that a second run posts nothing; run at least 100 examples

  - [ ]* 8.3 Write example test for revaluation without a rate
    - Verify that a revaluation on a date with no rate for a currency is rejected and that no Journal_Entry is posted
    - _Requirements: 8.5_

- [x] 9. Implement investment purchase and valuation
  - [x] 9.1 Implement `record_investment_purchase` and lot storage
    - Require a Unit_Price and Exchange_Rate on the purchase date
    - Compute units as Acquisition_Cost divided by the product of Unit_Price and Exchange_Rate, quantized to 6 decimals
    - Post Dr investment (Acquisition_Cost), Dr fee expense (Transaction_Fee), Cr cash (sum of both) in one transaction, and store the Investment_Lot
    - Reject amounts where Acquisition_Cost is less than or equal to zero or Transaction_Fee is less than zero
    - _Requirements: 9.1, 9.2, 9.3, 9.7_

  - [x] 9.2 Implement `save_unit_price`
    - Default `price_date` to the system date
    - Reject a duplicate (account, price_date) and keep the existing price
    - _Requirements: 9.4, 9.5_

  - [x] 9.3 Implement `valuate_investment` with price and currency effects
    - Compute Market_Value per lot as units times Unit_Price times Exchange_Rate on the valuation date
    - Compute Unrealized_Gain as Market_Value minus Acquisition_Cost
    - Compute price effect as units times (valuation Unit_Price minus purchase Unit_Price) times the valuation rate, and currency effect as the remainder
    - Reject the valuation when a Unit_Price or Exchange_Rate is missing on the valuation date
    - _Requirements: 9.6, 9.7, 9.8_

  - [x] 9.4 Implement `post_investment_valuation`
    - Compute the difference between total Market_Value and the IDR book balance of the investment account
    - Return no entry when the difference is zero
    - Otherwise post Dr investment and Cr gain-loss account for a positive difference, and the reverse for a negative difference
    - _Requirements: 9.9, 9.10_

  - [ ]* 9.5 Write property test for purchase entry and units
    - **Property 18: Purchase entry and units are consistent**
    - **Validates: Requirements 9.1, 9.2**
    - Generate positive costs, fees of zero or more, and positive prices and rates; check balance, debit split, and unit rounding tolerance; run at least 100 examples

  - [ ]* 9.6 Write property test for market value and gain decomposition
    - **Property 19: Market value and unrealized gain decompose into price and currency effects**
    - **Validates: Requirements 9.6, 9.8**
    - Generate lots and valuation prices and rates; check market value, that price effect plus currency effect equals the gain, and the currency effect tolerance; run at least 100 examples

  - [ ]* 9.7 Write property test for valuation posting idempotence
    - **Property 20: Valuation posting sets the book value to market value and is idempotent**
    - **Validates: Requirements 9.9, 9.10**
    - Generate investment accounts with lots, post valuation, check that the book equals total Market_Value and that a second posting returns no entry; run at least 100 examples

  - [ ]* 9.8 Write property test for invalid purchase amounts
    - **Property 21: Invalid purchase amounts are rejected**
    - **Validates: Requirements 9.3**
    - Generate costs less than or equal to zero and negative fees; check that the purchase is rejected and no entry or lot is created; run at least 100 examples

  - [ ]* 9.9 Write example tests for default dates and duplicate prices
    - Verify that a Unit_Price saved without a date uses the system date, that a duplicate price date is rejected, and that a fee is posted to the expense account only
    - _Requirements: 9.1, 9.4, 9.5_

- [x] 10. Checkpoint: revaluation, investment, and balance sheet
  - Ensure all tests pass for tasks 5 to 9. Ask the user if questions arise.

- [x] 11. Implement API layer
  - [x] 11.1 Implement routers for accounts, postings, and period summary
    - Expose endpoints for creating accounts, account search (`GET /accounts/search`), posting journal entries from lines, and the period summary
    - Map domain errors to the error shape `{"error", "message", "details"}` with the status codes in the design
    - Validate request bodies with Pydantic models
    - Accept posting requests as multipart form data with an optional receipt file, and return a signed receipt link for posted entries
    - Use a two-step API for inline accounts: one call returns the proposed code, and a second call posts with `confirmed: true`
    - _Requirements: 1.1, 1.2, 1.3, 1.4, 2.6, 3.3, 3.4, 10.1, 10.8, 11.1, 11.2, 11.4_

  - [x] 11.2 Implement routers for reconciliation, adjustments, currency, revaluation, investment, and balance sheet
    - Expose endpoints to save exchange rates and unit prices, start a reconciliation, enter the external balance, create and cancel adjustments, list adjustments, run revaluation, record investment purchases, post investment valuation, and request the balance sheet
    - _Requirements: 4.1, 4.2, 5.1, 5.7, 5.8, 6.1, 7.3, 8.3, 9.1, 9.4, 9.9_

  - [ ]* 11.3 Write API tests with FastAPI TestClient
    - Test status codes and error codes for the main flows, including rejected adjustments, missing rates, duplicate prices, and balance sheet warnings
    - _Requirements: 1.2, 1.4, 5.3, 6.5, 7.4, 7.7, 8.5, 9.5, 9.7_

- [x] 12. Final checkpoint
  - Ensure all required and optional tests pass, and that the end-to-end flow works: create accounts including a USD savings account and an index investment account, save exchange rates and unit prices, post income and expense, reconcile, adjust, cancel, revalue savings, buy index units, post a valuation, and view the balance sheet. Ask the user if questions arise.

## Notes

- Investment unit prices and exchange rates are entered manually in this iteration. Default dates use the system date.
- Selling investment units and realized gains are planned for the next iteration. The lot model here is designed to support them.

## Task Dependency Graph

```json
{
"waves": [
  { "id": 0, "tasks": ["1.1"] },
  { "id": 1, "tasks": ["1.2", "2.1"] },
  { "id": 2, "tasks": ["1.3", "2.2", "2.3", "5.1", "9.2"] },
  { "id": 3, "tasks": ["1.4", "2.4", "2.5", "2.6", "3.1", "6.1", "7.1"] },
  { "id": 4, "tasks": ["3.2", "3.5", "3.7", "3.9", "3.11", "5.2", "6.2", "6.3", "6.4", "7.2", "7.3", "7.4", "7.5"] },
  { "id": 5, "tasks": ["3.3", "3.4", "3.6", "3.8", "3.10", "3.12", "3.13", "5.3", "6.5", "6.6", "6.7", "6.8", "8.1", "9.1", "11.1"] },
  { "id": 6, "tasks": ["4", "8.2", "8.3", "9.3", "9.5", "9.8", "9.9"] },
  { "id": 7, "tasks": ["9.4", "9.6"] },
  { "id": 8, "tasks": ["9.7", "11.2"] },
  { "id": 9, "tasks": ["10", "11.3"] },
  { "id": 10, "tasks": ["12"] }
]
}
```
