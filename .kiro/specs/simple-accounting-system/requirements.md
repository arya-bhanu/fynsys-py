# Requirements Document

## Introduction

Simple Accounting System adalah aplikasi keuangan pribadi yang mengikuti prinsip dasar akuntansi, dengan pola yang sebisa mungkin mirip SAP FI (Chart of Accounts, klasifikasi akun, double entry, rekonsiliasi, dan laporan posisi keuangan). Kompleksitasnya sengaja dibatasi.

Iterasi ini mencakup:
- Master data Chart of Accounts dengan klasifikasi Current / Non-Current untuk akun Aset dan Liability.
- Pencatatan jurnal berimbang dengan memilih akun langsung untuk setiap baris, termasuk pencarian akun dan pembuatan akun baru dari form jurnal.
- Rekening asal kas yang default ke akun kas.
- Lampiran satu struk per pencatatan.
- Rekonsiliasi saldo buku terhadap saldo eksternal (misalnya rekening koran).
- Adjustment untuk selisih rekonsiliasi, lengkap dengan catatan penyelidikan.
- Akun mata uang asing (USD) untuk tabungan valas, dengan kurs harian dan revaluasi saldo ke kurs tanggal laporan.
- Pembelian unit investasi indeks AS dalam IDR, dengan pencatatan lot, fee sebagai beban, input harga unit harian, dan valuasi nilai IDR beserta laba belum terealisasi.
- Laporan posisi keuangan (Neraca) yang menampilkan Aset, Liability, dan Ekuitas.

Di luar cakupan iterasi ini: penjualan investasi dan laba terealisasi (iterasi berikutnya), penurunan nilai aset (impairment), penyusutan (depreciation), pengambilan harga indeks otomatis dari sumber data eksternal, dan multi-pengguna dengan otorisasi.

Aplikasi menggunakan Python dengan FastAPI dan PostgreSQL sebagai penyimpanan data.

## Glossary

- **System**: Aplikasi Simple Accounting System secara keseluruhan.
- **Chart_of_Accounts**: Master data seluruh akun yang digunakan System.
- **Account**: Satu entri di Chart_of_Accounts, dengan kode, nama, tipe akun, dan klasifikasi.
- **Account_Type**: Salah satu dari Asset, Liability, Equity, Revenue, atau Expense.
- **Account_Code_Range**: Rentang kode akun per Account_Type, misalnya 4000-4999 untuk Revenue dan 5000-5999 untuk Expense.
- **Classification**: Penanda Current atau Non-Current. Wajib untuk Account_Type Asset dan Liability, tidak berlaku untuk tipe lainnya.
- **Classification_Override**: Perubahan Classification pada satu baris jurnal yang berbeda dari Classification di Account, dengan alasan tertulis.
- **Journal_Entry**: Satu transaksi yang terdiri dari dua baris atau lebih dengan total debit sama dengan total kredit.
- **Journal_Line**: Satu baris di Journal_Entry yang berisi Account, jumlah IDR, sisi debit atau kredit, dan Classification.
- **Reconciliation**: Proses membandingkan saldo buku suatu Account dengan saldo eksternal pada tanggal tertentu.
- **Reconciliation_Difference**: Selisih antara saldo buku dan saldo eksternal pada Reconciliation.
- **Adjustment**: Journal_Entry yang dibuat untuk menyelesaikan Reconciliation_Difference, dilengkapi catatan penyelidikan.
- **Investigation_Notes**: Teks bebas yang menjelaskan penyebab selisih dan tindakan yang diambil.
- **Balance_Sheet**: Laporan posisi keuangan pada satu tanggal, berisi Aset, Liability, dan Ekuitas.
- **Reversal**: Journal_Entry baru yang membalik Journal_Entry lain dengan jumlah sama dan sisi berlawanan.
- **Base_Currency**: IDR, mata uang pelaporan untuk seluruh nilai di System.
- **Currency**: Kode mata uang ISO 4217 selain Base_Currency, misalnya USD.
- **Foreign_Currency_Account**: Account yang Currency-nya bukan IDR. Saldonya dicatat dalam Currency tersebut dan dalam IDR.
- **Exchange_Rate**: Nilai IDR untuk satu unit Currency pada satu tanggal kurs.
- **Revaluation**: Penyesuaian nilai IDR suatu Foreign_Currency_Account ke Exchange_Rate pada tanggal tertentu. Selisihnya masuk ke Account selisih kurs.
- **Investment_Account**: Foreign_Currency_Account asset yang mewakili kepemilikan unit investasi, misalnya indeks AS.
- **Unit_Price**: Harga satu unit Investment_Account dalam Currency asingnya pada satu tanggal harga.
- **Investment_Lot**: Satu pembelian unit Investment_Account, berisi tanggal beli, jumlah unit, Acquisition_Cost, Transaction_Fee, Unit_Price, dan Exchange_Rate yang dipakai.
- **Acquisition_Cost**: Jumlah IDR harga beli unit, tidak termasuk Transaction_Fee. Ini menjadi nilai awal Investment_Lot.
- **Transaction_Fee**: Biaya pembelian dalam IDR yang dibayar terpisah dari Acquisition_Cost dan dicatat sebagai beban.
- **Market_Value**: Jumlah unit dikali Unit_Price dikali Exchange_Rate pada tanggal valuasi, dalam IDR.
- **Unrealized_Gain**: Selisih Market_Value dan Acquisition_Cost untuk unit yang belum dijual.
- **Cash_Account**: Asset Account yang ditandai `is_cash`, misalnya kas, rekening bank, atau dompet digital.
- **Source_Account**: Akun lawan yang dipilih pengguna untuk sisi lain dari baris jurnal, misalnya kas atau rekening yang dipakai membayar.
- **is_cash_default**: Pengaturan form jurnal. Saat aktif (default), pencarian Source_Account hanya menampilkan Cash_Account.
- **Posting_Date**: Tanggal yang menentukan periode pencatatan suatu Journal_Entry. Default-nya tanggal sistem saat ini, dan dapat diubah pengguna.
- **Receipt**: Satu file gambar atau PDF struk yang dilampirkan ke satu Journal_Entry.
- **External_Image_Storage**: Layanan pihak ketiga tempat file Receipt disimpan. Dalam iterasi ini adalah Cloudinary.

## Requirements

### Requirement 1: Chart of Accounts dan Klasifikasi

**User Story:** Sebagai pengguna, saya ingin mengelola Chart of Accounts dengan klasifikasi yang jelas, sehingga setiap akun Aset dan Liability otomatis masuk ke kelompok Current atau Non-Current yang benar.

#### Acceptance Criteria

1. THE System SHALL store each Account with a unique code, a name, an Account_Type, and a Classification when the Account_Type is Asset or Liability.
2. WHEN a user creates an Account with an Account_Type of Asset or Liability, THE System SHALL require a Classification of Current or Non-Current.
3. IF a user creates an Account with an Account_Type of Equity, Revenue, or Expense and provides a Classification, THEN THE System SHALL reject the Account.
4. IF a user creates an Account with a code that already exists in the Chart_of_Accounts, THEN THE System SHALL reject the Account and keep the existing Account unchanged.
5. WHERE an Account is marked as allowing override, THE System SHALL permit Classification_Override on its Journal_Lines.

### Requirement 2: Pewarisan Klasifikasi pada Jurnal

**User Story:** Sebagai pengguna, saya ingin saat mencatat transaksi, klasifikasi Current atau Non-Current terisi otomatis dari akun yang saya pilih, sehingga saya tidak perlu menentukannya setiap kali.

#### Acceptance Criteria

1. WHEN a user adds a Journal_Line to an Account with an Account_Type of Asset or Liability, THE System SHALL set the Journal_Line Classification to the Classification of that Account.
2. WHEN a user provides a Classification_Override on a Journal_Line, THE System SHALL require a non-empty reason text for that override.
3. IF a user provides a Classification_Override on an Account that does not allow override, THEN THE System SHALL reject the Journal_Entry.
4. IF a user provides a Classification_Override with an empty reason text, THEN THE System SHALL reject the Journal_Entry.
5. THE System SHALL accept a Journal_Entry only when the total debit amount equals the total credit amount.
6. IF a user submits a Journal_Entry whose total debit amount differs from its total credit amount, THEN THE System SHALL reject the Journal_Entry and report the difference.

### Requirement 3: Pencatatan Baris Jurnal dan Ringkasan Periode

**User Story:** Sebagai pengguna, saya ingin memilih akun langsung untuk setiap baris jurnal, lalu melihat ringkasannya per periode, sehingga saya tahu arus kas dan hasil usaha saya.

#### Acceptance Criteria

1. WHEN a user posts a Journal_Entry, THE System SHALL accept Journal_Lines that each select any Account from the Chart_of_Accounts, without requiring a transaction type or category.
2. WHEN a user posts a Journal_Entry that debits an Expense Account and credits an Asset or Liability Account for the same amount, THE System SHALL include that amount in the Expense total of the period summary.
3. WHEN a user requests the income and expense summary for a period, THE System SHALL display the total of each Revenue Account and each Expense Account posted within that period.
4. IF a user records a transaction with an amount of zero or less, THEN THE System SHALL reject the transaction.

### Requirement 4: Rekonsiliasi

**User Story:** Sebagai pengguna, saya ingin membandingkan saldo buku dengan saldo rekening koran, sehingga saya tahu apakah catatan saya sudah sesuai.

#### Acceptance Criteria

1. WHEN a user starts a Reconciliation for an Asset Account and a date, THE System SHALL calculate the book balance of that Asset Account on that date.
2. WHEN a user enters the external statement balance for a Reconciliation, THE System SHALL calculate the Reconciliation_Difference as the external statement balance minus the book balance.
3. WHILE a Reconciliation_Difference is not zero, THE System SHALL keep the Reconciliation status as Unreconciled.
4. WHEN a Reconciliation_Difference is zero, THE System SHALL set the Reconciliation status to Reconciled.

### Requirement 5: Adjustment Selisih Rekonsiliasi

**User Story:** Sebagai pengguna, saya ingin membuat adjustment untuk selisih rekonsiliasi dengan catatan penyelidikan, sehingga selisih tercatat dan dapat dipertanggungjawabkan.

#### Acceptance Criteria

1. WHILE a Reconciliation is Unreconciled, THE System SHALL allow the user to create an Adjustment for its Reconciliation_Difference.
2. WHEN a user creates an Adjustment, THE System SHALL require non-empty Investigation_Notes.
3. IF a user creates an Adjustment with empty Investigation_Notes, THEN THE System SHALL reject the Adjustment.
4. WHEN a user saves an Adjustment, THE System SHALL post a Journal_Entry for the Reconciliation_Difference against a user-selected offsetting Account, and link that Journal_Entry to the Reconciliation.
5. WHEN an Adjustment is posted, THE System SHALL recalculate the Reconciliation_Difference and update the Reconciliation status.
6. THE System SHALL NOT modify or delete a posted Adjustment.
7. WHEN a user cancels a posted Adjustment, THE System SHALL create a Reversal of its Journal_Entry and keep the original Adjustment in the history.
8. WHEN a user requests the adjustment list for a Reconciliation, THE System SHALL display the date, amount, offsetting Account, and Investigation_Notes of each Adjustment.

### Requirement 6: Balance Sheet

**User Story:** Sebagai pengguna, saya ingin melihat Balance Sheet dengan Aset, Liability, dan Ekuitas yang dikelompokkan Current dan Non-Current, sehingga posisi keuangan saya terlihat jelas pada tanggal tertentu.

#### Acceptance Criteria

1. WHEN a user requests the Balance_Sheet for a date, THE System SHALL group Asset Accounts into Current assets and Non-Current assets using each Journal_Line Classification.
2. WHEN a user requests the Balance_Sheet for a date, THE System SHALL group Liability Accounts into Current liabilities and Non-Current liabilities using each Journal_Line Classification.
3. WHEN a user requests the Balance_Sheet for a date, THE System SHALL show Equity as the sum of Equity Accounts plus the result of Revenue Accounts minus Expense Accounts up to that date.
4. THE System SHALL verify that total Assets equals total Liabilities plus total Equity on the Balance_Sheet.
5. IF total Assets differs from total Liabilities plus total Equity, THEN THE System SHALL display the Balance_Sheet with a warning that shows the difference.
6. WHEN a Journal_Line is affected by a Classification_Override, THE System SHALL use the overridden Classification in the Balance_Sheet.

### Requirement 7: Mata Uang Asing dan Kurs

**User Story:** Sebagai pengguna, saya ingin menyimpan kurs harian USD ke IDR dan mencatat saldo valas dalam IDR dan USD, sehingga nilai tabungan valas saya selalu dapat ditelusuri.

#### Acceptance Criteria

1. THE System SHALL record all monetary amounts in the Base_Currency IDR.
2. WHEN a user creates an Account with a Currency other than IDR, THE System SHALL store that Currency code on the Account and treat the Account as a Foreign_Currency_Account.
3. WHEN a user saves an Exchange_Rate with a rate date, THE System SHALL store the Exchange_Rate as IDR per one unit of the Currency for that rate date.
4. IF a user saves an Exchange_Rate for a Currency and rate date that already has an Exchange_Rate, THEN THE System SHALL reject the Exchange_Rate and keep the existing Exchange_Rate.
5. WHEN a user saves an Exchange_Rate without a rate date, THE System SHALL use the current system date as the rate date.
6. WHEN a user records a Journal_Line to a Foreign_Currency_Account, THE System SHALL store the foreign-currency amount as the IDR amount divided by the Exchange_Rate of the posting date.
7. IF no Exchange_Rate exists for a Currency on the posting date, THEN THE System SHALL reject the Journal_Entry.

### Requirement 8: Revaluasi Saldo Valas

**User Story:** Sebagai pengguna, saya ingin merevaluasi tabungan valas ke kurs tanggal laporan, sehingga nilai IDR di Neraca mengikuti kurs terkini dan selisihnya tercatat sebagai laba atau rugi kurs.

#### Acceptance Criteria

1. WHEN a user runs a Revaluation for a date, THE System SHALL calculate, for each Foreign_Currency_Account that is not an Investment_Account, the target IDR value as its foreign-currency balance up to that date multiplied by the Exchange_Rate on that date.
2. WHEN a user runs a Revaluation for a date, THE System SHALL calculate the revaluation difference as the target IDR value minus the IDR book balance of that account up to that date.
3. WHEN a user saves a Revaluation, THE System SHALL post one Journal_Entry for each account with a non-zero revaluation difference, against a user-selected Account of type Revenue or Expense for exchange differences.
4. IF the revaluation difference of an account is zero, THEN THE System SHALL post no Journal_Entry for that account.
5. IF no Exchange_Rate exists for a Currency on the revaluation date, THEN THE System SHALL reject the Revaluation.

### Requirement 9: Pembelian dan Valuasi Investasi Indeks

**User Story:** Sebagai pengguna, saya ingin mencatat setiap pembelian unit indeks AS beserta IDR yang keluar dan fee-nya, lalu melihat nilai IDR dan laba belum terealisasi per tanggal, sehingga saya tahu sumber kenaikan nilai investasi saya.

#### Acceptance Criteria

1. WHEN a user records a purchase of an Investment_Account, THE System SHALL create a Journal_Entry that debits the Investment_Account with the Acquisition_Cost, debits an Expense Account with the Transaction_Fee, and credits a cash or bank Asset Account with the sum of both.
2. WHEN a user records a purchase of an Investment_Account, THE System SHALL store an Investment_Lot with the purchase date, the number of units, the Acquisition_Cost, the Transaction_Fee, the Unit_Price used, and the Exchange_Rate used, where the number of units equals the Acquisition_Cost divided by the product of the Unit_Price and the Exchange_Rate.
3. IF a user records a purchase with an Acquisition_Cost less than or equal to zero or a Transaction_Fee less than zero, THEN THE System SHALL reject the purchase.
4. WHEN a user saves a Unit_Price for an Investment_Account without a price date, THE System SHALL use the current system date as the price date.
5. IF a user saves a Unit_Price for an Investment_Account on a price date that already has a Unit_Price, THEN THE System SHALL reject the new Unit_Price and keep the existing Unit_Price.
6. WHEN a user requests the valuation of an Investment_Account for a date, THE System SHALL calculate the Market_Value of each Investment_Lot as its units multiplied by the Unit_Price and by the Exchange_Rate on that date.
7. IF no Unit_Price or Exchange_Rate exists on a purchase date or valuation date, THEN THE System SHALL reject the purchase or valuation.
8. WHEN a user requests the valuation, THE System SHALL show the Unrealized_Gain of each Investment_Lot split into a price effect and a currency effect, where the price effect equals the units multiplied by the difference between the valuation Unit_Price and the purchase Unit_Price, and then multiplied by the Exchange_Rate on the valuation date.
9. WHEN a user posts the valuation for a date, THE System SHALL post a Journal_Entry that adjusts the IDR book balance of the Investment_Account to its total Market_Value, against a user-selected Account of type Revenue or Expense for unrealized gains and losses.
10. IF the valuation difference for a date is zero, THEN THE System SHALL post no Journal_Entry.

### Requirement 10: Lampiran Struk

**User Story:** Sebagai pengguna, saya ingin melampirkan foto struk pada setiap pencatatan, sehingga bukti transaksi tersimpan bersama jurnalnya.

#### Acceptance Criteria

1. WHERE a user records a Journal_Entry, THE System SHALL allow at most one Receipt to be attached to that Journal_Entry.
2. WHEN a user attaches a Receipt, THE System SHALL accept only files in JPG, PNG, or PDF format.
3. IF a user attaches a file larger than 5 MB, THEN THE System SHALL reject the Receipt and keep the Journal_Entry unposted.
4. IF a user attaches a file whose content is not JPG, PNG, or PDF, THEN THE System SHALL reject the Receipt and keep the Journal_Entry unposted.
5. WHEN a user posts a Journal_Entry with a Receipt, THE System SHALL store the file in the External_Image_Storage and keep the returned file identifier and file metadata with the Journal_Entry.
6. IF the External_Image_Storage is unavailable when a user posts a Journal_Entry with a Receipt, THEN THE System SHALL reject the Journal_Entry and post no Journal_Line.
7. THE System SHALL NOT delete or replace the Receipt of a posted Journal_Entry.
8. WHEN a user requests a posted Journal_Entry that has a Receipt, THE System SHALL display the Receipt through a link that is accessible only to the user.

### Requirement 11: Pembuatan Akun Baru dari Form Jurnal

**User Story:** Sebagai pengguna, saya ingin membuat akun baru langsung dari form jurnal dengan memilih jenisnya sendiri, sehingga saya tidak perlu berpindah ke menu master data saat mencatat transaksi.

#### Acceptance Criteria

1. WHEN a user searches for an account name in a Journal_Line and no existing Account matches, THE System SHALL offer a create action where the user chooses the Account_Type from Asset, Liability, Equity, Revenue, or Expense.
2. WHEN a user requests creation of a new Account, THE System SHALL return a proposal containing the new Account name, the chosen Account_Type, and the next unused code in the Account_Code_Range of that Account_Type, and SHALL save no Account at this step.
3. WHEN a user confirms a proposal, THE System SHALL create the Account and post the Journal_Entry in one transaction.
4. IF a user does not confirm a proposal, THEN THE System SHALL create no Account and post no Journal_Entry.
5. IF the entered account name matches an existing Account when ignoring letter case and surrounding spaces, THEN THE System SHALL use the existing Account and create no duplicate.
6. WHEN a user confirms a proposal for an Account_Type of Asset or Liability, THE System SHALL require a Classification of Current or Non-Current as part of the confirmation.
7. IF the proposed code is taken by another Account before the user confirms, THEN THE System SHALL reject the confirmation and return a new proposal with the next unused code.

### Requirement 12: Pencarian Akun

**User Story:** Sebagai pengguna, saya ingin mencari akun dengan mengetik nama atau kodenya, sehingga saya cepat memilih akun yang tepat saat mengisi jurnal.

#### Acceptance Criteria

1. WHEN a user types text in the account search field, THE System SHALL return the Accounts whose code or name contains that text, ignoring letter case, up to 20 results.
2. WHEN a user types an exact Account code, THE System SHALL place that Account first in the results.
3. WHEN the account search field is empty, THE System SHALL show the 10 most recently used Accounts.
4. IF the account search returns no Account, THEN THE System SHALL show the create action of Requirement 11.1 with the typed text as the proposed name.
5. WHEN a user selects an Account from the search results, THE System SHALL show its code, name, Account_Type, and Classification when the Account has a Classification.
6. THE System SHALL treat the characters `%` and `_` in the search text as ordinary characters.
7. WHEN the System returns an Account in search results, a journal line, or a selected field, THE System SHALL return the GL code and the Account name together in the same object, and SHALL NOT return the GL code without the Account name or the Account name without the GL code.

### Requirement 13: Rekening Asal Kas

**User Story:** Sebagai pengguna, saya ingin pencarian rekening asal langsung menampilkan akun kas saya, sehingga saya tidak perlu memilih dari seluruh daftar akun setiap kali mencatat transaksi.

#### Acceptance Criteria

1. THE System SHALL allow an Account to be marked as a Cash_Account only when its Account_Type is Asset.
2. WHEN a user opens a new Journal_Entry form, THE System SHALL set is_cash_default to true.
3. WHILE is_cash_default is true, THE System SHALL limit the Source_Account search results to Cash_Accounts.
4. WHERE is_cash_default is false, THE System SHALL include every Account of the Chart_of_Accounts in the Source_Account search results.
5. IF the Source_Account search returns no Cash_Account while is_cash_default is true, THEN THE System SHALL offer to search all Accounts.
