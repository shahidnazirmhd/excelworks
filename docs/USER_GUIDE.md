# ExcelWorks User Guide

ExcelWorks is an offline Windows toolkit for everyday Excel and CSV work: merge, split, compare, clean,
transform, validate, automate. Nothing leaves your computer and your original files are never changed;
every result is written to a new file.

## Quick start

1. Pick a tool in the left sidebar (or press **Ctrl+K** and type its name).
2. **Select** your file(s) by dragging them in or using the Add button.
3. **Configure** the options, then check the **Preview**.
4. **Execute**. Progress shows at the bottom and you can cancel at any time.
5. **Review** the summary and open the output, or **Export** it in the format you like.

## Keyboard shortcuts

| Keys | Action |
|---|---|
| Ctrl+K | Search operations |
| Ctrl+B | Show or hide the sidebar |
| Ctrl+T | Switch light/dark theme |
| Ctrl+H | Processing history |
| Ctrl+, | Settings |
| F1 | Help for the current screen |
| Ctrl+Q | Quit |

Tab and Shift+Tab move between fields; Enter opens the selected table row.

## Safety

- Originals are never edited. If an output name already exists, ExcelWorks asks before replacing it.
- Logs never contain spreadsheet contents.
- Very large files are checked against the memory limit first (Settings > Performance) and you get a clear message instead of a crash.

## Contents

- **General**: Getting started, The six-step workflow, Safety: your files stay safe, Saved mappings and templates, Large files and troubleshooting, Help & Guide
- **Dashboard**: Overview, Recent Projects, Recent Files, Processing History, Favorites
- **Excel Operations**: Split Excel, Merge Excel, Combine Worksheets, Append Data, Compare Excel, Excel Reconciliation, Remove Duplicates, Find and Replace, Filter and Extract, Sort Data, Column Operations, Row Operations, Data Import and Export
- **Data Transformation**: Column Mapping, Data Cleaning, Data Type Conversion, Text Transformation, Date Transformation, Formula Operations, Lookup and Join, Partial Key Lookup and Join, Group and Aggregate, Pivot and Unpivot
- **Enterprise Tools**: File Batch Processing, Template Management, Audit Reports, Data Validation, Master Data Comparison, Data Standardization
- **Automation**: Workflow Builder, Saved Workflows, Batch Jobs, Scheduled Tasks
- **Administration**: Settings, Processing Logs, Database Management, About

## General

### Getting started

ExcelWorks works completely offline on your own computer. Pick an operation in the left menu, choose your file(s), set the options, look at a preview, then run it. Your original files are never changed.

**How to use it**

1. Open an operation from the left menu (use Ctrl+K to search the menu).
2. Select: drag and drop files onto the screen or use the Add/Browse button.
3. Configure: choose the worksheet, columns and options.
4. Preview: see exactly what will happen. Nothing has been written yet.
5. Execute: press the run button. Long jobs run in the background; you can cancel them.
6. Review: read the summary, warnings and the list of files that were created.

**Example**

> Split a 50,000-row Sales.xlsx into one file per Region:
> Split Excel → add Sales.xlsx → mode 'Unique values' → column Region → Preview → Execute.

**Tips**

- The ? button at the top right of every screen opens the guide for that screen.
- F1 opens the guide for the screen you are on.
- Processing History (Dashboard) lists every operation you ran.

*See also:* The six-step workflow, Safety: your files stay safe

### The six-step workflow

Every operation uses the same steps, shown in the bar at the top of the screen: Select → Configure → Preview → Execute → Review → Export.

**How to use it**

1. Next and Back move between the steps. Next is disabled until the current step is valid.
2. A background task (reading a file, building the plan) shows a progress bar at the bottom.
3. Cancel stops a running task; files written by a cancelled run are removed again.
4. On the preview step, tables can be searched, sorted and filtered. This only changes what you see.

**Example**

> In Remove Duplicates, Preview shows how many duplicate groups exist and the biggest groups, before a single row is removed.

*See also:* Getting started, Safety: your files stay safe

### Safety: your files stay safe

ExcelWorks never edits your original files. Results are written to new files.

**How to use it**

1. Choose an output folder in the Configure step.
2. Choose what happens when a file already exists: keep existing (adds a number), replace, or stop.
3. Files are written to a temporary name first and moved into place only when complete.

**Tips**

- The log never contains spreadsheet contents, only file names, counts and errors.
- Nothing leaves your computer; there are no online services.

**Good to know**

- Output files contain values only: formatting, charts and macros of the source are not copied, except where a screen says otherwise (Combine Worksheets keeps formatting).
- Password-protected workbooks cannot be opened; remove the password in Excel first.

*See also:* Getting started

### Saved mappings and templates

Some screens can save your settings so you can reuse them next time (for example Column Mapping).

**How to use it**

1. Set up the screen as needed.
2. Use the Save button and give it a name.
3. Next time pick it from the saved list; JSON export/import moves it to another computer.

**Example**

> Save 'Customer export → CRM layout' once, then apply it to every monthly export.

*See also:* Column Mapping

### Large files and troubleshooting

Answers to the most common questions about speed, big files and files that will not open.

**How to use it**

1. A file is slow: Excel (.xlsx) files are slower to read and much slower to write than CSV. For very large results choose CSV as the output format; a 500,000 row result takes seconds as CSV and about ten times longer as .xlsx.
2. 'Too large to open completely': the whole file would not fit in the free memory of this computer. Close other programs, or cut the file into smaller parts first with Split Excel or Split by Column, or work on a CSV copy.
3. 'Not a valid Excel workbook': the file is damaged, was only partly downloaded, or is not really an .xlsx (for example a CSV or a web page saved as .xlsx). Open it in Excel and use Save As, or download it again.
4. 'Password-protected': remove the password in Excel (File > Info > Protect Workbook) and try again.
5. 'Access denied' or 'locked': the file is open in Excel or on a read-only folder. Close it or choose another output folder.
6. 'The sheet is empty' or a missing column: check the worksheet name and that the header is in the first non-empty row. Switch off 'first row is a header' if the file has none.

**Example**

> A 400,000 row sales file in a monthly workflow: set the workflow output to CSV, check the result there, and only export the final summary as .xlsx.

**Tips**

- Excel allows 1,048,576 rows per worksheet. Longer results continue on a new worksheet automatically.
- Cells longer than 32,767 characters are cut by Excel itself; ExcelWorks warns you when this happens.
- Formula error cells such as #DIV/0! are kept as text so Data Validation can find them.
- Files that fail in a batch or workflow are reported one by one; the other files are still processed.
- Your files are never changed. If something looks wrong, the original is still there.

**Good to know**

- The log file never contains cell values. If you send a log to support it is safe to share.

*See also:* Getting started, Safety: your files stay safe, File Batch Processing

### Help & Guide

This guide: one page for each screen, with steps and an example.

**How to use it**

1. Pick a topic on the left, or type in the search box.
2. The ? button on any screen opens its page directly; F1 does the same.

## Dashboard

### Overview

Shows a summary of recent activity and quick-start buttons.

**How to use it**

1. Use the quick-start buttons to jump into an operation.
2. Click a recent item to repeat or review it.

*See also:* Processing History

### Recent Projects

Lists recently used templates and workflows so you can reopen them.

**How to use it**

1. Select an entry and open it to continue where you left off.

*See also:* Saved mappings and templates

### Recent Files

Files you opened or processed recently.

**How to use it**

1. Select a file to see details or pin it to Favorites.

**Tips**

- Files that were moved or deleted are marked as missing.

### Processing History

Every operation that was run: when, what, how many files and rows, and the result.

**How to use it**

1. Search or filter the list.
2. Select a row to see the output files and messages.

**Tips**

- Failed and cancelled runs are listed too, with the reason.

### Favorites

Pinned files and operations for one-click access.

**How to use it**

1. Use the star in the top bar to pin the current screen.
2. Click a favorite to open it.

## Excel Operations

### Split Excel

Cuts one big sheet into many files by number of rows, equal parts, file size, unique values of a column, or one file per worksheet.

**How to use it**

1. Select: add the file and choose the worksheet.
2. Configure: pick the split mode and its setting; set the file name pattern, output folder and overwrite option.
3. Preview: the exact list of files (names, rows, estimated size) appears; nothing is written yet.
4. Execute: all files are written; the run is all-or-nothing.
5. Review: open the output folder from the result.

**Example**

> Orders.xlsx has a column 'Country'. Choose 'Unique values' and Country: you get Orders Germany.xlsx, Orders France.xlsx and so on.
> Name pattern: {name} {value}

**Tips**

- Name patterns: {name} {n} {count} {date} {rows} {value} {sheet}; e.g. {n:03d} gives 001, 002.
- 'Maximum number of files' (default 500) protects against runaway splits; raise it if needed.

**Good to know**

- Target size is an estimate; the result warns if files end up more than 15% over.

*See also:* Merge Excel, Filter and Extract

### Merge Excel

Stacks many files or worksheets (also from a ZIP) into one table.

**How to use it**

1. Select: add the files and order them; choose which worksheets to include.
2. Configure: match columns by name or by position, choose union / common / first-file columns, optionally add 'source file' and 'source sheet' columns, and choose what to do with unreadable files.
3. Preview: see every file, its rows and the resulting columns, with type conflicts flagged.
4. Execute and Review.

**Example**

> Twelve monthly files Jan.xlsx … Dec.xlsx with the same columns → one Year.xlsx with a 'Source File' column telling which month each row came from.

**Tips**

- If columns are spelled differently ('Cust Name' vs 'Customer'), enter 'old = new' lines under Column names to rename before matching.

**Good to know**

- Mixed types in one column become text (you are warned). Everything is held in memory.

*See also:* Append Data, Column Mapping, Combine Worksheets

### Combine Worksheets

Edit the worksheets of one workbook (rename, copy, delete, extract, reorder, hide) or combine them into one table.

**How to use it**

1. Select: add one workbook.
2. Edit the worksheet table: rename in place; use the move, duplicate and delete buttons; Reset undoes your edits.
3. Or choose Combine to stack the sheets into one table.
4. Preview shows the resulting workbook, with warnings; then Execute.

**Example**

> Rename 'Sheet1' to 'Raw', duplicate it as 'Raw backup', delete the empty 'Sheet2' and move 'Raw' to the front.

**Good to know**

- Formulas keep their text; values appear after the file is opened and saved in Excel.
- Charts, shapes and pivot tables are not carried over (the plan warns you).
- Sheet names: max 31 characters, none of [ ] : * ? / \ , unique.

*See also:* Merge Excel

### Append Data

Adds the rows of one or more files underneath a base file.

**How to use it**

1. Select: choose the base file, then add the files to append.
2. Configure: match columns by name or position; choose what to do with extra columns (drop, add, stop); optionally skip rows that already exist and add a source column.
3. Preview: the before/after tables and per-file statistics.
4. Execute and Review; the result is a new file.

**Example**

> Master.xlsx (10,000 rows) + NewOrders.xlsx (200 rows) → Master updated.xlsx with 10,200 rows, base rows first.

**Tips**

- Turn on 'skip duplicates' when the new file may repeat rows you already have.

*See also:* Merge Excel

### Compare Excel

Finds added, deleted and modified records between an old and a new version of a file, using key columns.

**How to use it**

1. Select: choose the old file and the new file with their worksheets.
2. Configure: pick one or more key columns (for example Invoice No) and the columns to compare; set normalisation (trim, ignore case, blank = empty, number tolerance).
3. Preview: tabs for Added, Deleted and Modified, with counts; every changed cell is listed with old and new value.
4. Execute: writes a report workbook (Summary, Added, Deleted, Modified, Modified Rows).

**Example**

> Price list January vs February with key 'SKU': 12 SKUs added, 3 removed, 40 changed price; the Modified sheet shows 'SKU 1001 | Price | 9.50 | 9.90'.

**Good to know**

- A key that occurs twice stops the run unless you choose first/last record.
- Only values are compared, not formatting or formulas.

*See also:* Excel Reconciliation

### Excel Reconciliation

Matches two sources (for example bank vs ledger) by key and compares amounts within a tolerance.

**How to use it**

1. Select: choose source A and source B with worksheets.
2. Configure: add key pairs (names may differ) and amount pairs; set absolute and percent tolerance.
3. Preview: tabs Matched, Differences, Only in A, Only in B, with totals per amount.
4. Execute: writes a report workbook.

**Example**

> Bank.xlsx column 'Ref' + 'Amount' vs Ledger.xlsx 'Document No' + 'Value', tolerance 0.01: payments split in two lines are summed per reference before comparing.

**Tips**

- T
- e
- x
- t
-  
- a
- m
- o
- u
- n
- t
- s
-  
- s
- u
- c
- h
-  
- a
- s
-  
- '
- 1
- ,
- 2
- 5
- 0
- .
- 5
- 0
- '
- ,
-  
- '
- $
- 4
- 0
- '
- ,
-  
- '
- (
- 1
- 0
- 0
- )
- '
-  
- a
- r
- e
-  
- r
- e
- a
- d
-  
- a
- s
-  
- n
- u
- m
- b
- e
- r
- s
- .

**Good to know**

- Amounts that cannot be read count as zero and are reported.

*See also:* Compare Excel

### Remove Duplicates

Finds duplicate rows, then removes them or marks them.

**How to use it**

1. Select: add the file and worksheet.
2. Configure: tick the key columns (nothing ticked = whole row); choose keep first / last / none; choose ignore case, trim spaces; choose remove or mark.
3. Preview: number of duplicate groups, biggest groups and samples.
4. Execute: cleaned rows and removed rows are written (two files or two worksheets).

**Example**

> Customers.xlsx with key 'Email', keep first: 'a@x.com' appears 3 times → 1 row stays, 2 rows go to the Removed sheet with their Source Row numbers.

**Good to know**

- 'Keep none' removes every row of a duplicate group, including the first.
- '01' and '1' in a text column are different values.
- If there are no duplicates, Export stays disabled.

*See also:* Data Cleaning

### Find and Replace

Applies an ordered list of replacement rules to chosen sheets and columns.

**How to use it**

1. Select: add the file; tick the worksheets to process.
2. Configure: add rules (Find, Replace with, Whole cell, Aa for case, Pattern for regex); limit to columns if needed.
3. Preview: counts per rule and column and a before/after table of the changes.
4. Execute: writes a new workbook.

**Example**

> Rule 1: find 'Ltd.' replace 'Limited'. Rule 2 (Pattern): find '^\s+|\s+$' replace '' to trim.

**Tips**

- Empty Find + Whole cell fills empty cells with the replacement.
- Rules run in order; later rules see the result of earlier ones.

**Good to know**

- By default only text columns are searched; tick the option to include numbers and dates.
- Regex uses Rust syntax: groups as $1, no look-around.

*See also:* Data Cleaning

### Filter and Extract

Keeps rows that match rules and exports them (and optionally the rest).

**How to use it**

1. Select: file and worksheet.
2. Configure: add rules (column, condition, value) and choose AND / OR; choose which columns to export and whether to also export non-matching rows.
3. Preview: per-rule counts and sample rows.
4. Execute: matching and non-matching output as separate files or worksheets.

**Example**

> Region equals 'North' AND Amount greater than 1000 → HighValueNorth.xlsx.

**Tips**

- 'Is one of' takes values separated by ; or new lines.
- Dates: type 2024-03-31 or 31/03/2024 (day first).

**Good to know**

- Empty cells never match positive rules, but they do match 'does not equal'.

*See also:* Split Excel, Sort Data

### Sort Data

Sorts by several columns, each with its own type and direction.

**How to use it**

1. Select: file and worksheet.
2. Configure: add sort levels; choose Auto/Text/Natural/Number/Date, ascending or descending, blanks first or last.
3. Preview: before/after tables.
4. Execute: writes a new file. Optionally add an 'Original Row' column.

**Example**

> Department A→Z, then Salary high→low: each department's best paid employee comes first.

**Tips**

- Natural sort puts 'File2' before 'File10'.

**Good to know**

- If the data is already in that order, Export stays disabled.

*See also:* Row Operations

### Column Operations

Keep, remove, rename and reorder columns, and add new ones.

**How to use it**

1. Select: file and worksheet.
2. Configure: edit the column list (keep, rename, move up/down) and add columns: blank, fixed value, copy of another column, row number or joined columns.
3. Preview: before/after tables with the new layout.
4. Execute: writes a new file.

**Example**

> Add 'Full Name' = First + ' ' + Last, remove 'Notes', rename 'Cust' to 'Customer'.

**Good to know**

- New column names must be unique (case ignored).

*See also:* Column Mapping, Row Operations

### Row Operations

Delete rows or ranges, delete blank rows, move rows, insert blank rows or reverse the order.

**How to use it**

1. Select: file and worksheet.
2. Configure: add actions using Excel row numbers (header = row 1), for example 'delete 2-5'.
3. Preview: the row map shows where each original row ends up.
4. Execute: writes a new file.

**Example**

> Delete rows 2-4 (a title block), insert 1 blank row after row 10, then Execute.

**Good to know**

- All row numbers are ORIGINAL Excel row numbers.
- Deleting a row that another action uses as its position is an error; deleting every row is refused.

*See also:* Sort Data, Data Cleaning

### Data Import and Export

Converts many files at once between Excel (XLSX), CSV, TSV and text (TXT), and lets you choose the text encoding and delimiter, for example to read a semicolon-separated file or write a CSV that opens correctly in Excel.

**How to use it**

1. Select: drop files (Excel, CSV, TSV, TXT or ZIP) or press Add folder… to add every spreadsheet in a folder.
2. Convert to: choose XLSX, CSV, TSV or TXT.
3. Worksheets: for Excel files choose the first worksheet, one by name, or all of them. For text output 'all' makes one file per worksheet; for XLSX output they stay together in one workbook.
4. Reading text files: leave encoding and delimiter on 'Detect automatically', or set them when the preview shows strange characters or everything in one column.
5. Keep every value as text when codes such as 00123, 1E5 or 3/4 must stay exactly as written.
6. Choose the output folder and what to do when a file already exists, then press Preview.
7. Preview: one line per file with the new file names, and the first rows of the first file. Press Convert.
8. Review: a result per file. A file with a problem is skipped and listed; the others are still converted.

**Example**

> Convert 40 monthly CSV exports (semicolon-separated, Windows-1252) into XLSX workbooks: set the delimiter to Semicolon, the encoding to Windows-1252, Convert to XLSX.

**Tips**

- Choose 'UTF-8 with BOM' for CSV files that will be opened in Excel: accented letters then display correctly.
- ZIP archives are unpacked safely into a temporary folder and every supported file inside is converted.
- Very large files are converted in pieces, so they do not have to fit in memory.

**Good to know**

- Only values are converted: formatting, formulas (their last saved results are kept) and macros are not.
- Legacy .xls files can be read but the output is always a new XLSX, CSV, TSV or TXT file.
- Your original files are never changed.

*See also:* Merge Excel, Split Excel, File Batch Processing

## Data Transformation

### Column Mapping

Renames and standardises the columns of many files to one target layout.

**How to use it**

1. Select: add the files to convert.
2. Configure: define the target columns in order (name, optional aliases, required or not). Choose loose matching, and what to do with unmatched columns (drop or keep) and with files that miss a required column (skip or stop).
3. Optionally save the mapping, or load a saved one / import JSON.
4. Preview: per file, which source column feeds which target; suspicious names are listed with a suggestion.
5. Execute: one output file per input file.

**Example**

> Target 'Customer Name' with aliases 'Cust Name; Client; Name'. A file with 'client' is mapped; a file with 'Custmer' is only flagged with a suggestion, never mapped automatically.

**Tips**

- Loose matching ignores case, extra spaces and the characters _ - . /

*See also:* Saved mappings and templates, Merge Excel

### Data Cleaning

Removes blank rows and columns, trims text, fixes case, and turns placeholders into empty cells.

**How to use it**

1. Select: file and worksheet.
2. Configure: tick the cleaning steps and edit the placeholder list (N/A, NULL, -, …); optional fill-down.
3. Preview: counts of what changes and before/after tables.
4. Execute: writes a new file.

**Example**

> 'N/A' and '-' become empty, names get trimmed, fully empty rows are removed.

**Good to know**

- Text steps only touch text columns unless you name columns.
- If the data is already clean, Export stays disabled.

*See also:* Data Type Conversion, Remove Duplicates

### Data Type Conversion

Converts chosen columns to text, number, date or yes/no and reports values that cannot be converted.

**How to use it**

1. Select: file and worksheet.
2. Configure: for each column choose the target type; for dates optionally type the layout (e.g. %d/%m/%Y).
3. Choose what happens to bad values: set empty and list them, or do not create the file.
4. Preview: the problem list with the original values; then Execute.

**Example**

> Column 'Amount' holding '1,250', '$7', '(40)' becomes numbers 1250, 7, -40; 'abc' is listed as a problem.

**Good to know**

- Whole numbers never round silently: 3.5 → whole number is a problem.
- Dates cannot be converted to numbers or yes/no (use text).

*See also:* Data Cleaning

### Text Transformation

Cleans and reshapes text with an ordered list of steps: trim, change case, find and replace, remove characters, pad, extract part of the text, split one column into several, or merge columns into one.

**How to use it**

1. Select: add the file and worksheet.
2. Configure: press + Add step. Choose what the step does, the column, and its settings; the settings change with the choice. Use the arrows to reorder steps; each step sees the result of the one before.
3. Result column: leave it empty to change the column in place, or type a name to put the result in a new column (placed right after the source). A name that already exists replaces that column.
4. Preview: the steps table shows how many cells each step changed or filled with examples; the 'Changed cells' tab lists Before and After for every changed cell.
5. Transform: writes a new file. The original is never changed.

**Example**

> Customers.xlsx has 'Full Name' = 'Smith, John' and 'Code' = 7.
> Step 1: Split into columns, column Full Name, delimiter ',', parts 2, names 'Last, First'.
> Step 2: Change case, column Last, Title Case.
> Step 3: Pad to a width, column Code, left, character 0, width 4 → 0007.
> Step 4: Merge columns Last + First with separator ' ' into 'Display Name'.

**Tips**

- Extract modes: first/last N characters, before/after a delimiter, between two markers, a regex (group 1 is used if the pattern has one), digits only, letters only, e-mail address.
- To use a column that an earlier step creates, type its name in the column box.
- Regex uses Rust syntax: groups are written $1 in the replacement, no look-around.
- Merge leaves out empty values by default so you do not get '- -' separators.

**Good to know**

- Numbers and dates are treated as their text (7 is '7'). A numeric column only becomes text if a value really changes, and you are told when that happens.
- Empty cells stay empty. Splitting 'a, b, c' into 2 parts gives 'a' and 'b, c'.
- If nothing would change and no column is added, Transform stays disabled.
- The new workbook keeps values only (no formatting, formulas or macros).

*See also:* Data Cleaning, Column Operations, Data Type Conversion

### Date Transformation

Reformats dates, extracts parts (year, month, weekday, quarter…), adds or subtracts time and calculates the difference between two dates, using an ordered list of steps.

**How to use it**

1. Select: add the file and worksheet.
2. Configure: press + Add step and choose what it does: Reformat as text, Extract a part, Add or subtract time, or Difference between dates. Pick the date column and the settings; use the arrows to reorder steps. Each step sees the result of the one before.
3. Result column: empty = change in place (reformat, add) or an automatic new name (extract, difference). A new name adds a column after its source; an existing name replaces that column.
4. If your dates are text in an unusual layout, type it under 'Date layout in the file' (e.g. %d/%m/%Y) and say whether 03/04/2024 means 3 April.
5. Preview: the steps table shows changes, examples and how many values are not dates; the last tab lists every changed cell and every value that is not a date. Then Transform writes a new file.

**Example**

> Orders.xlsx has 'Order Date' (31/03/2024) and 'Ship Date'.
> Step 1: Extract a part, Order Date, Month name → 'Order Date month name' = March.
> Step 2: Difference between dates, Order Date to Ship Date, days → 'Days from Order Date to Ship Date'.
> Step 3: Add or subtract time, Order Date, +30 days, result column 'Due Date'.
> Step 4: Reformat as text, Ship Date, 31-Mar-2024 layout.

**Tips**

- Difference counts whole completed units: 31 Jan to 29 Feb is 1 month (end of month counts as reached); a later date minus an earlier one is positive, the reverse is negative.
- Choose 'Up to today' to calculate ages or days overdue from a single date column.
- Adding months or years stays inside the month: 31 Jan + 1 month = 29 Feb (28 in other years).
- Weekday numbers run Monday = 1 to Sunday = 7; week numbers are ISO weeks.

**Good to know**

- Numbers are read as Excel serial dates, so a column of plain numbers such as years 2024 is not a date column.
- A value that is not a date gives an empty result and is listed; choose 'Do not create the file' to stop instead.
- If a step reformats a column in place as text, later steps read that text: when you typed a date layout it must still fit, so put in-place reformatting last.
- If nothing would change, Transform stays disabled. The output is a new file with values only.

*See also:* Data Type Conversion, Text Transformation, Column Operations

### Formula Operations

Creates calculated columns: arithmetic on columns and numbers, if-then-otherwise values, rounding, percentages and running totals. Steps run in order and later steps can use columns made by earlier ones.

**How to use it**

1. Select: add the file and worksheet.
2. Configure: press + Add step and choose Formula, If … then … otherwise, Round, Percentage or Running total.
3. Formula: type a formula with column names in [square brackets], for example [Price] * [Qty] * (1 + [Tax] / 100). 'Insert column' adds a column name for you. Name the new column.
4. If … then …: add rules (If Score is greater or equal 50 then Pass …). The first rule that matches wins; 'Otherwise' covers the rest.
5. Round, Percentage and Running total: pick the column and mode. Round changes the column in place unless you give a result name.
6. Preview: the steps table shows examples and problems; the last tab lists changed cells and every value that could not be calculated. Then Calculate writes a new file.

**Example**

> Orders.xlsx has Price (text such as '1,250.50'), Qty and Score.
> Step 1: Formula 'Line Total' = [Price] * [Qty].
> Step 2: Percentage, Line Total, share of the column total, 1 decimal → 'Line Total %'.
> Step 3: Running total, Line Total, restart per Customer.
> Step 4: If … then …, 'Grade': if Score >= 50 then Pass, otherwise Fail.
> Step 5: Round, Line Total, 2 digits.

**Tips**

- Operators: + - * / ^ (power), = <> > >= < <=, AND OR NOT, & joins text.
- Functions: IF, ROUND, ABS, SQRT, FLOOR, CEILING, MOD, SUM, AVERAGE, MIN, MAX (per row, empty values ignored), COALESCE, ISBLANK, CONTAINS, STARTSWITH, ENDSWITH. Text goes in "quotes".
- In rules, a value that looks like a number is compared as a number; put it in quotes ("007") to compare as text. Text comparisons ignore case and surrounding spaces.
- Numbers stored as text ('1,250', '$7', '(40)') are read as numbers in calculations.

**Good to know**

- A cell that is not a number, a division by zero or a square root of a negative number gives an empty result and is listed; choose 'Do not create the file' to stop instead.
- Empty cells give empty results (use COALESCE([x], 0) to treat them as zero).
- Dates cannot be used in calculations; get a number first with Date Transformation.
- Results are rounded to 12 decimals to hide noise (0.1 + 0.2 = 0.3); all-whole results become whole numbers. The output has values, not live formulas.

*See also:* Date Transformation, Data Type Conversion, Text Transformation

### Lookup and Join

Brings columns from a second file (the lookup table) into your main file by matching key columns, like VLOOKUP or XLOOKUP, or lists the rows that have no match.

**How to use it**

1. Select: add your MAIN file (the one you want to add columns to) and its worksheet.
2. Configure: choose the LOOKUP file with Browse and its worksheet. Add one or more key pairs: the main column and the lookup column that must match (the names may differ).
3. Tick the lookup columns to bring in (none ticked = all except the keys).
4. Choose the join type and what to do when a key appears more than once in the lookup table.
5. Preview: counts of rows found and not found, the result, and a list of the main rows that were not found.
6. Join: writes a new file; neither input file is changed.

**Example**

> Orders.xlsx has 'Customer ID'; Customers.xlsx has 'ID', 'Name', 'City'.
> Key pair: Customer ID = ID; bring Name and City; join type 'Keep every main row'. Orders now has Name and City. Choose 'Keep only main rows that were NOT found' to get a list of orders with unknown customers.

**Tips**

- Join types: keep every main row (VLOOKUP), only found rows, everything from both files, or only rows NOT found.
- Matching ignores capital letters and spaces around keys, and 1 matches 1.0. Empty keys never match.
- A brought column whose name already exists gets the suffix ' (lookup)'.
- Tick 'Lookup status' to see Found / Not found next to every row.

**Good to know**

- If a key appears twice in the lookup table, you choose: first match, last match, every match (more result rows) or stop with examples.
- The output is a new file with values only.

*See also:* Merge Excel, Compare Excel, Excel Reconciliation

### Partial Key Lookup and Join

Finds each key of your main file INSIDE longer text in a second file, and joins the rows that contain it. Use it when the lookup cell holds more than the key, such as 'Order Number 1245 by Ahmed'.

**How to use it**

1. Select: add your MAIN file (the one with the keys) and its worksheet.
2. Configure: choose the LOOKUP file with Browse, then the main key column and the lookup column whose text should contain the key.
3. Tick the lookup columns to bring in (none ticked = all), then choose the join type and what to do when a key is found in more than one lookup row.
4. Preview: counts of found and not found rows, the joined result, and the 'Not found' tab that lists main rows with no match and lookup rows that contain no main key.
5. Join: writes a new file; neither input file is changed.

**Example**

> Main file column 'Key': 1245, 1246.   Lookup column 'Order Details': 'Order Number 1245 by Ahmed', 'Order Number 1246 by John'.
> Main key = Key, search in = Order Details: key 1245 is joined to the Ahmed row and 1246 to the John row.

**Tips**

- A key matches only as a whole. 1245 is found in 'Order 1245 by Ahmed', '#1245,' and 'ORD-1245', but never in 12450, 91245 or A1245. Spaces and punctuation count as boundaries; letters and digits do not.
- Numbers and text both work: 1245 and 1245.0 are the same key, and capitals are ignored (switchable).
- One lookup cell may hold several keys (e.g. 'Orders 1245 and 1246'); it is found by each of them.
- Raise 'Shortest key to search for' if very short keys such as 1 or 7 would match too many rows.
- Tick 'Lookup status' to see Found / Not found next to every row.

**Good to know**

- If one key is found in several lookup rows you choose: the first row, the last row, every row (more result rows) or stop with examples.
- Empty keys never match. The output is a new file with values only.
- For exact matches (the whole cell equals the key) use Lookup and Join instead.

*See also:* Lookup and Join, Merge Excel, Excel Reconciliation

### Group and Aggregate

Summarises a worksheet by one or more columns: totals, averages, counts, smallest, largest, first, last, different values.

**How to use it**

1. Select: add the file and worksheet.
2. Configure: tick the columns to group by (none = one total row for the whole sheet).
3. Add calculations: pick the function and the column, and optionally a name for the result column.
4. Preview: the summary table and a list of any values that were not numbers.
5. Summarise: writes the summary as a new file.

**Example**

> Sales.xlsx: group by Region, then Sum of Amount, Average of Amount and Count different values of Customer → one row per region with a 'Rows' column.

**Tips**

- Groups ignore capital letters and spaces: 'north' and 'North ' are one group; the first spelling is shown.
- Sum, average and median read numbers stored as text ('1,250', '$7', '(40)').
- Smallest/largest compare numbers when every value is a number, dates as dates, otherwise as text.
- 'List the different values' gives e.g. 'Apple, Pear' for each group.

**Good to know**

- A cell that is not a number is left out of sum/average/median and listed in the preview.
- Blank group values form one group with an empty name.

*See also:* Pivot and Unpivot, Remove Duplicates, Formula Operations

### Pivot and Unpivot

Reshapes a worksheet. Pivot turns the values of one column into new column headers; Unpivot turns several columns into rows.

**How to use it**

1. Select: add the file and worksheet.
2. Choose Pivot or Unpivot at the top of the Configure step.
3. Pivot: tick the row columns, choose the column whose values become headers, the value column and the calculation (sum, count, average, min, max, first). Optionally fill empty cells (e.g. 0) and add totals.
4. Unpivot: tick the id columns to keep, tick the columns to turn into rows, and name the two new columns.
5. Preview shows the result; then Reshape writes a new file.

**Example**

> Pivot: Sales rows with Region, Month, Amount → one row per Region, one column per Month, cells = sum of Amount, plus a Total column and row.
> Unpivot: a sheet with ID, Jan, Feb, Mar → rows 'ID | Attribute (month) | Value'.

**Tips**

- Pivot columns are sorted (numbers as numbers); untick 'sort' to keep the order of first appearance.
- Unpivot keeps the rows of one record together and can leave out empty values.
- A pivot is limited to 500 new columns; choose a column with fewer different values.

**Good to know**

- Index and header values are matched ignoring capital letters and spaces.
- Totals are only available for sum and count.
- If unpivoted columns have different types, the values become text.

*See also:* Group and Aggregate, Column Operations

## Enterprise Tools

### File Batch Processing

Applies the same saved settings of an operation (cleaning, sorting, validation, standardization …) to many files in one go, and writes a report of what happened to every file.

**How to use it**

1. Prepare once: open the operation (for example Data Cleaning), choose a typical file, configure it, and press 'Save these settings for batch processing…' on its Configure page. Give the settings a name.
2. Select: come to File Batch Processing and drop the files, or press Add folder… (tick 'Include subfolders' to go deeper).
3. Configure: choose the operation and its saved settings (press Refresh if you just saved them). Leave Worksheet empty to use the first worksheet of every file, or type a worksheet name.
4. Choose the output format (or keep the one in the settings), the output folder, and what to do when a file exists. Press Preview.
5. Preview: the settings are tested on the first usable file without writing anything: you see its result and any warnings, plus one line per file with its worksheet and a problem if one cannot be used.
6. Press Process all files. Each file gets its own new file; a 'Batch report' workbook lists the result of every file.
7. Review: Done, Skipped (nothing to change, or blocked) or Failed, with the reason. Fix those files and run them again.

**Example**

> Apply 'Monthly clean-up' (trim, remove blank rows, fix dates) to the 100 branch files in a folder; 100 new files are written next to a report that lists the three files that had no 'Date' column.

**Tips**

- Only the first usable file is fully tested in the preview; the other files are checked when they run.
- Files with the same name in different folders never overwrite each other: the second one gets (2).
- Operations that need a second file (Lookup and Join, Master Data Comparison, mapping files) use the same second file for every file in the batch.

**Good to know**

- A column used by the settings must exist in every file, otherwise that file is skipped and reported.
- Originals are never changed. Merge, Split, Compare, Reconcile and Append work on several files at once by themselves and are not part of a batch.

*See also:* Data Cleaning, Data Import and Export, Saved mappings and templates

### Template Management

One place for everything you saved: column mappings, rules and the operation settings saved for File Batch Processing. Rename, describe, duplicate or delete them, and move them to another computer with export and import.

**How to use it**

1. Open Template Management. Every saved item is listed with its type, description, when it was saved and when it was last used.
2. Use the type list and the search box to find a template. Select one to see its settings on the right-hand side below the table.
3. Rename… changes the name (names must be unique within a type). Edit description… tells your colleagues what the settings are for.
4. Duplicate makes a copy to try changes on. Delete removes a template for good (files you created with it are not affected).
5. Open operation jumps to the screen the settings belong to.
6. Export selected… saves one template, Export all shown… saves what the list currently shows, as a .json file.
7. Import… reads a .json file made by ExcelWorks. If a template with the same name already exists choose Keep both, Replace mine or Skip them.

**Example**

> Colleague A saves 'Monthly clean-up' for Data Cleaning and exports it. Colleague B imports the file and uses it in File Batch Processing on 80 branch files.

**Tips**

- Create batch settings with 'Save these settings for batch processing…' on the Configure page of an operation.
- Export before reinstalling or moving to a new computer: the file contains only settings, no spreadsheet data.
- Keep both on import never changes your existing templates: the new one gets a number added to its name.

**Good to know**

- Delete cannot be undone: export first if you may need the settings again.
- Only import template files from people you trust. A template contains settings, never programs, but wrong settings can change your data in the new files.
- Settings that point to another file (a lookup or master list) keep the path they were saved with: check it after importing on another computer.

*See also:* File Batch Processing, Column Mapping, Data Cleaning

### Audit Reports

Reports built from the audit trail, the permanent record of every operation you ran: when, which files, how many records, how long, whether it succeeded, the error if it failed and the one-line result it recorded.

**How to use it**

1. Choose the report: Processing summary, Audit trail, Data quality, Validation, Reconciliation and comparison, Duplicates, or Errors and failures.
2. Choose the period (all time, today, last 7 or 30 days, this month, or custom dates written as YYYY-MM-DD).
3. Narrow it down with the operation list, the result (succeeded, failed, cancelled) and the search box, which looks in summaries, errors and file names.
4. The cards show the key figures for what is selected. The tabs show the report and, where there is one, a breakdown by operation or by day.
5. Export to Excel… writes the report, its breakdown tabs and a Summary sheet (figures, filters, notes). Export to CSV… writes the main table.

**Example**

> Month-end: choose 'Validation report', period 'This month', and export to Excel to show how many validation runs found problems, and which files they were.

**Tips**

- 'Errors and failures' groups the same error together, so repeated problems show up with a count.
- Tick 'Include folder paths' when the report must say exactly where the files were; otherwise only file names are shown and exported.
- Clearing the processing history does not clear the audit trail, so reports stay complete.

**Good to know**

- The audit trail never contains spreadsheet contents, only names, counts, times and messages.
- Runs recorded before this version have no summary text; their other details are complete.
- A report shows what each operation recorded; it does not re-check your files.

*See also:* Data Validation, Master Data Comparison, Excel Reconciliation, Remove Duplicates, Processing History

### Data Validation

Checks every cell against rules you choose and gives you the data with a Validation column plus a list of every problem (row, column, value, rule, message).

**How to use it**

1. Select: add the file and worksheet.
2. Configure: press + Add rule. Pick a column and a check: must not be empty, must be unique, a type (number, whole number, date, e-mail), a number range, a text length, one of a list, a pattern (regex), a date range, or a comparison with another column (End >= Start).
3. Choose the result: all rows with a Validation column, only rows without problems, or only rows with problems.
4. Preview: the rules table shows how many rows fail each rule; the Problems tab lists every problem.
5. Validate: writes a new workbook with the data and, in XLSX output, the sheets 'Issues' and 'Rule summary'.

**Example**

> Customers.xlsx: Email must be an e-mail address; Age is a whole number between 18 and 99; Status is one of Open; Closed; Country code must match ^[A-Z]{2}$; End Date >= Start Date.
> Result: 'Validation' says OK or e.g. 'Email is not a valid e-mail address; Age must be a number between 18 and 99'.

**Tips**

- Empty cells pass every rule except 'must not be empty' and 'unique'; add 'must not be empty' where a value is required.
- Write your own message for a rule to make the report friendlier for the people who fix the data.
- Numbers may be stored as text ('1,250'); dates use day first unless you untick the option.
- List values are separated by ; , or new lines and compared ignoring case.

**Good to know**

- 'Unique' flags every row that shares a value, not only the later ones.
- The output is a new file; the Issues and Rule summary sheets are only written in XLSX output.

*See also:* Master Data Comparison, Data Cleaning, Data Standardization

### Master Data Comparison

Checks that the values in your data exist in a master list kept in another file (customers, products, cost centres, codes) and shows what is missing, with suggestions.

**How to use it**

1. Select: add the file you want to check and its worksheet.
2. Configure: choose the MASTER LIST file with Browse, then its worksheet.
3. Add checks: pick your column and the master column the values must exist in. Add more pairs for more columns.
4. Choose the result: all rows with a check column for each pair, only fully valid rows, or only rows with a value that is not in the master list.
5. Preview: counts per column, and the list of values that were not found with the closest master value.
6. Compare: writes a new workbook with a 'Not in master' sheet (and optionally 'Master not used').

**Example**

> Invoices.xlsx 'Supplier' vs Suppliers.xlsx 'Name'. 'Acmee Ltd' is reported as 'Not in master list – did you mean 'ACME LTD'?'. Tick 'list master values no row uses' to find unused suppliers.

**Tips**

- Matching ignores capital letters and spaces around values, and 1 matches 1.0.
- Empty values are not checked and never make a row invalid.
- Use Lookup and Join instead when you want to bring extra columns from the master list.

**Good to know**

- Suggestions need a value that is at least 80% similar to a master value.
- Neither file is changed.

*See also:* Lookup and Join, Data Validation, Data Standardization

### Data Standardization

Makes names, codes, phone numbers, e-mail addresses and spellings consistent with a list of steps.

**How to use it**

1. Select: add the file and worksheet.
2. Configure: press + Add step, choose what it does and the column. Leave 'Result column' empty to change the column in place, or type a name for a new column.
3. Replace variants: type lines like 'UAE; U.A.E.; United Arab Emirates = AE', or load a two-column file (variant, standard).
4. Unify spellings: values that differ only in case, spaces or punctuation become the most common spelling.
5. Preview: the steps table and every changed cell (before and after).
6. Standardise: writes a new workbook; XLSX output also has a 'Changes' sheet with each distinct change.

**Example**

> Country: 'UAE', 'U.A.E.', 'United Arab Emirates' → AE.  Company: 'ACME Ltd.', 'Acme Ltd', 'acme  ltd' → 'Acme Ltd'.  Code 'ab-12' → 'AB12' (padded to width 6: '00AB12').  Phone '050 123 4567' with country code 971 → '+971501234567'.

**Tips**

- Names keep McDonald, O'Neil and small words (van, bin, de, of) in lower case.
- Mapping lines are matched ignoring case and spaces; values without a rule stay as they are.
- A phone number starting with + or 00 keeps its own country code.

**Good to know**

- A variant mapped to two different standards stops the run with a message.
- Empty cells stay empty. The original file is never changed.

*See also:* Data Cleaning, Text Transformation, Master Data Comparison

## Automation

### Workflow Builder

Chains operations into a workflow: for example clean the data, remove duplicates, validate, sort. Each step uses settings you saved from that operation's screen, and works on the result of the step before it.

**How to use it**

1. Prepare the steps: open each operation you need (Data Cleaning, Remove Duplicates, Data Validation …), configure it on a typical file and press its 'Save these settings…' button on the Configure page.
2. Open the Workflow Builder and give the workflow a name (and, if you like, a description).
3. Choose an operation and its saved settings, then press Add step. Repeat for every step, in the order they should run.
4. Select a step and use Move up, Move down or Remove step to change the chain.
5. Press Save workflow. It appears in Saved Workflows and in Template Management.
6. To change a workflow later, choose it under 'open a saved workflow' (or press Edit in Saved Workflows), change the steps and save it again with the same name.

**Example**

> Branch report: 1. Data Cleaning → 2. Remove Duplicates (key: Invoice No) → 3. Data Validation → 4. Sort Data. Saved as 'Monthly branch report'.

**Tips**

- A step copies the saved settings when you add it. If you later change the settings on the operation screen, remove the step and add it again to use the new ones.
- All steps must use the same 'first row contains headers' setting, because each step passes its result to the next one.
- Operations available as steps: the 14 batch operations plus Filter and Extract, Remove Duplicates and Find and Replace.

**Good to know**

- A step that needs a column must find it: a later step cannot use a column that an earlier step removed or renamed.
- Merge, Split, Compare, Reconcile, Append, Column Mapping and Worksheet Operations are not workflow steps yet because they work on several files or worksheets at once.

*See also:* Saved Workflows, File Batch Processing, Template Management

### Saved Workflows

Runs a saved workflow on new files. Every file goes through all the steps and you get one new file per input, plus a report of what happened to each file and step.

**How to use it**

1. Select: drop the files, or press Add folder… to add a whole folder.
2. Configure: choose the saved workflow. Leave Worksheet empty to use the first worksheet of every file. Choose the output format, the output folder and what to do if a file already exists.
3. Press Preview. The whole chain is tested on the first usable file without writing anything: you see each step (rows in → rows out) and the final result.
4. Press Run workflow. Each file is processed on its own; only its final result is written.
5. Review: Done, Unchanged (no step changed anything, no file written), Stopped (a step left no rows) or Failed (with the reason). The workflow report lists every step of every file.

**Example**

> Run 'Monthly branch report' on the 25 branch files in a folder: 24 new files are written; one file is reported as Failed because it has no 'Invoice No' column.

**Tips**

- A step that finds nothing to change simply passes the data on.
- Choose 'Stop at the first problem' when all files must succeed or none should be trusted.
- Files are named <original>_<workflow name>.

**Good to know**

- A step that leaves no rows (a filter that matches nothing) stops that file: the problem is reported instead of silently producing an empty file.
- Only the first usable file is tested in the preview; the others are checked when they run.
- Your original files are never changed.

*See also:* Workflow Builder, File Batch Processing, Audit Reports

### Batch Jobs

A job remembers a whole task: which saved settings or workflow to run, which folder (or list of files) to take the files from and where to write the results. Run jobs yourself, queue several, and review every run.

**How to use it**

1. Press New job… and give it a name.
2. Choose what it runs: the saved settings of one operation (made with 'Save these settings' on that screen) or a saved workflow from the Workflow Builder.
3. Choose where the files come from: a folder with file name patterns (for example *.xlsx), or a fixed list of files. 'Only files that were not processed before' makes each run pick up just the new or changed files.
4. Choose the output folder (it must differ from the input folder), the output format and what to do if a result file already exists.
5. Select the job and press Check selected to test it without writing anything, then Run selected. Several selected jobs wait in a queue and run one after the other.
6. Review: the Run history lists every run with its result, the number of files and any message. Select a run to read it in full; the report workbook path is shown too.

**Example**

> Job 'Branch files': workflow 'Monthly branch report', folder D:\Branches\Incoming, output folder D:\Branches\Done. Each day you drop the new files in Incoming and press Run: only the new ones are processed and the others are left alone.

**Tips**

- Check selected shows what would happen (files found, settings problems) and writes nothing.
- 'Forget processed files' makes the next run process the whole folder again.
- Files that failed are tried again on the next run; files that were processed are not.
- Files still being saved (changed in the last few seconds) are left for the next run.
- Every run also appears in History and Audit Reports as 'Automation Job'.

**Good to know**

- Results are always new files: your originals are never changed.
- Deleting a job keeps its run history.
- The job checks the saved settings or workflow by name when it runs. If you delete or rename them, the job fails with a clear message until you choose them again.

*See also:* Scheduled Tasks, Saved Workflows, File Batch Processing, Template Management, Audit Reports

### Scheduled Tasks

Runs saved jobs by themselves at the times you choose: once, every N minutes, every day, or on chosen weekdays. Jobs run only while ExcelWorks is open.

**How to use it**

1. Create the job first in Batch Jobs and make sure Check selected works.
2. Here, select the job and choose how often it runs. Enter times as HH:MM (24 hours) and one-time runs as YYYY-MM-DD HH:MM. The line under the form shows the next run time.
3. Press Save schedule. The job now appears as 'On' with its next run.
4. Leave ExcelWorks open. The schedule is checked every 30 seconds and due jobs join the queue.
5. Review: 'Scheduled runs' lists what ran by itself, and what was skipped. Pause scheduler stops everything from starting by itself; Run due jobs now checks immediately.

**Example**

> 'Branch files' every weekday (Mon–Fri) at 07:30. On Monday at 07:30 it runs; if ExcelWorks was closed at that time, the run is skipped and noted, unless 'run once when ExcelWorks is open again' is ticked.

**Tips**

- A job that is still running when it is due again is not started twice.
- Use 'only new files' in the job so every scheduled run takes just what arrived since the last one.
- Switch off keeps the job and its schedule but stops automatic runs.

**Good to know**

- Nothing runs while ExcelWorks is closed or the computer is asleep.
- A run that is more than 15 minutes late is treated as missed.
- Times are the computer's local time.

*See also:* Batch Jobs, Saved Workflows, Audit Reports

## Administration

### Settings

Theme, text size, default folders, safety, logging, and options for large files and speed.

**How to use it**

1. Change a value and press Save settings.
2. Theme changes apply at once (Ctrl+T toggles light/dark).
3. Text size: Small, Normal, Large or Extra large. Everything grows or shrinks together; use Large if the text is hard to read on a high-resolution screen.
4. Faster Excel reader: opens .xlsx files several times faster. Switch it off only if a file shows wrong values (the normal reader is then used).
5. Memory limit per file: Automatic uses the memory that is free at that moment. Enter a number of megabytes to be more careful on a shared computer. A file that needs more is refused with a clear message instead of freezing the computer.
6. Restore display and speed defaults puts text size, the reader and the memory limit back.

**Tips**

- Keyboard: Tab and Shift+Tab move between fields, Space presses buttons and ticks boxes, Enter opens the selected row of a list, Ctrl+K searches the screens.
- Clicking a field's name moves to the field.

**Good to know**

- Logging never stores spreadsheet contents.

*See also:* Large files and troubleshooting

### Processing Logs

The audit trail and the application log, for troubleshooting.

**How to use it**

1. Pick the log, filter by level or text, and copy lines to share with support.

### Database Management

Backup, restore and maintain the local database that stores history, favorites and templates.

**How to use it**

1. Create a backup before big changes.
2. Restore replaces the current data with the backup.

**Good to know**

- Restoring replaces your current history and templates.

### About

Version and environment information.

**How to use it**

1. Copy the details when reporting a problem.
