"""Help guide content (Qt-free). One topic per screen plus a few general topics.

Topic ids for screens are the navigation ids from app/constants.py, so the "?" button on a screen can
open its guide with `HELP.get(nav_id)`. Screens without their own guide fall back to `topic_for()`.
"""
from __future__ import annotations

import html
from dataclasses import dataclass, field

from app.constants import all_items


@dataclass(frozen=True)
class HelpTopic:
    id: str
    title: str
    group: str
    summary: str
    steps: tuple[str, ...] = ()
    example: str = ""
    tips: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    related: tuple[str, ...] = field(default_factory=tuple)

    def to_html(self) -> str:
        e = html.escape
        out = [f"<h2>{e(self.title)}</h2>", f"<p>{e(self.summary)}</p>"]
        if self.steps:
            out.append("<h3>How to use it</h3><ol>" + "".join(f"<li>{e(s)}</li>" for s in self.steps) + "</ol>")
        if self.example:
            out.append("<h3>Example</h3><blockquote>" +
                       "<br>".join(e(line) for line in self.example.split("\n")) + "</blockquote>")
        if self.tips:
            out.append("<h3>Tips</h3><ul>" + "".join(f"<li>{e(s)}</li>" for s in self.tips) + "</ul>")
        if self.warnings:
            out.append("<h3>Good to know</h3><ul>" + "".join(f"<li>{e(s)}</li>" for s in self.warnings) + "</ul>")
        if self.related:
            names = [HELP[r].title for r in self.related if r in HELP]
            if names:
                out.append("<p><b>See also:</b> " + ", ".join(e(n) for n in names) + "</p>")
        return "\n".join(out)

    def plain_text(self) -> str:
        parts = [self.title, self.summary, *self.steps, self.example, *self.tips, *self.warnings]
        return "\n".join(p for p in parts if p)


GENERAL = "General"
EXCEL = "Excel Operations"
TRANSFORM = "Data Transformation"
DASH = "Dashboard"
ADMIN = "Administration"
ENTERPRISE = "Enterprise Tools"
AUTOMATION = "Automation"

_TOPICS: list[HelpTopic] = [
    # ---------------------------------------------------------------- general
    HelpTopic(
        "getting_started", "Getting started", GENERAL,
        "ExcelWorks works completely offline on your own computer. Pick an operation in the left menu, "
        "choose your file(s), set the options, look at a preview, then run it. Your original files are never changed.",
        steps=(
            "Open an operation from the left menu (use Ctrl+K to search the menu).",
            "Select: drag and drop files onto the screen or use the Add/Browse button.",
            "Configure: choose the worksheet, columns and options.",
            "Preview: see exactly what will happen. Nothing has been written yet.",
            "Execute: press the run button. Long jobs run in the background; you can cancel them.",
            "Review: read the summary, warnings and the list of files that were created.",
        ),
        example="Split a 50,000-row Sales.xlsx into one file per Region:\n"
                "Split Excel → add Sales.xlsx → mode 'Unique values' → column Region → Preview → Execute.",
        tips=("The ? button at the top right of every screen opens the guide for that screen.",
              "F1 opens the guide for the screen you are on.",
              "Processing History (Dashboard) lists every operation you ran."),
        related=("workflow", "safety"),
    ),
    HelpTopic(
        "workflow", "The six-step workflow", GENERAL,
        "Every operation uses the same steps, shown in the bar at the top of the screen: "
        "Select → Configure → Preview → Execute → Review → Export.",
        steps=(
            "Next and Back move between the steps. Next is disabled until the current step is valid.",
            "A background task (reading a file, building the plan) shows a progress bar at the bottom.",
            "Cancel stops a running task; files written by a cancelled run are removed again.",
            "On the preview step, tables can be searched, sorted and filtered. This only changes what you see.",
        ),
        example="In Remove Duplicates, Preview shows how many duplicate groups exist and the biggest groups, "
                "before a single row is removed.",
        related=("getting_started", "safety"),
    ),
    HelpTopic(
        "safety", "Safety: your files stay safe", GENERAL,
        "ExcelWorks never edits your original files. Results are written to new files.",
        steps=(
            "Choose an output folder in the Configure step.",
            "Choose what happens when a file already exists: keep existing (adds a number), replace, or stop.",
            "Files are written to a temporary name first and moved into place only when complete.",
        ),
        tips=("The log never contains spreadsheet contents, only file names, counts and errors.",
              "Nothing leaves your computer; there are no online services."),
        warnings=("Output files contain values only: formatting, charts and macros of the source are not copied, "
                  "except where a screen says otherwise (Combine Worksheets keeps formatting).",
                  "Password-protected workbooks cannot be opened; remove the password in Excel first."),
        related=("getting_started",),
    ),
    HelpTopic(
        "templates", "Saved mappings and templates", GENERAL,
        "Some screens can save your settings so you can reuse them next time (for example Column Mapping).",
        steps=("Set up the screen as needed.", "Use the Save button and give it a name.",
               "Next time pick it from the saved list; JSON export/import moves it to another computer."),
        example="Save 'Customer export → CRM layout' once, then apply it to every monthly export.",
        related=("column_mapping",),
    ),
    # ---------------------------------------------------------------- excel operations
    HelpTopic(
        "split_excel", "Split Excel", EXCEL,
        "Cuts one big sheet into many files by number of rows, equal parts, file size, unique values of a column, "
        "or one file per worksheet.",
        steps=(
            "Select: add the file and choose the worksheet.",
            "Configure: pick the split mode and its setting; set the file name pattern, output folder and overwrite option.",
            "Preview: the exact list of files (names, rows, estimated size) appears; nothing is written yet.",
            "Execute: all files are written; the run is all-or-nothing.",
            "Review: open the output folder from the result.",
        ),
        example="Orders.xlsx has a column 'Country'. Choose 'Unique values' and Country: you get Orders Germany.xlsx, "
                "Orders France.xlsx and so on.\nName pattern: {name} {value}",
        tips=("Name patterns: {name} {n} {count} {date} {rows} {value} {sheet}; e.g. {n:03d} gives 001, 002.",
              "'Maximum number of files' (default 500) protects against runaway splits; raise it if needed."),
        warnings=("Target size is an estimate; the result warns if files end up more than 15% over.",),
        related=("merge_excel", "filter_extract"),
    ),
    HelpTopic(
        "merge_excel", "Merge Excel", EXCEL,
        "Stacks many files or worksheets (also from a ZIP) into one table.",
        steps=(
            "Select: add the files and order them; choose which worksheets to include.",
            "Configure: match columns by name or by position, choose union / common / first-file columns, "
            "optionally add 'source file' and 'source sheet' columns, and choose what to do with unreadable files.",
            "Preview: see every file, its rows and the resulting columns, with type conflicts flagged.",
            "Execute and Review.",
        ),
        example="Twelve monthly files Jan.xlsx … Dec.xlsx with the same columns → one Year.xlsx with a "
                "'Source File' column telling which month each row came from.",
        tips=("If columns are spelled differently ('Cust Name' vs 'Customer'), enter 'old = new' lines under "
              "Column names to rename before matching.",),
        warnings=("Mixed types in one column become text (you are warned). Everything is held in memory.",),
        related=("append_data", "column_mapping", "combine_sheets"),
    ),
    HelpTopic(
        "combine_sheets", "Combine Worksheets", EXCEL,
        "Edit the worksheets of one workbook (rename, copy, delete, extract, reorder, hide) or combine them into one table.",
        steps=(
            "Select: add one workbook.",
            "Edit the worksheet table: rename in place; use the move, duplicate and delete buttons; Reset undoes your edits.",
            "Or choose Combine to stack the sheets into one table.",
            "Preview shows the resulting workbook, with warnings; then Execute.",
        ),
        example="Rename 'Sheet1' to 'Raw', duplicate it as 'Raw backup', delete the empty 'Sheet2' and "
                "move 'Raw' to the front.",
        warnings=("Formulas keep their text; values appear after the file is opened and saved in Excel.",
                  "Charts, shapes and pivot tables are not carried over (the plan warns you).",
                  "Sheet names: max 31 characters, none of [ ] : * ? / \\ , unique."),
        related=("merge_excel",),
    ),
    HelpTopic(
        "append_data", "Append Data", EXCEL,
        "Adds the rows of one or more files underneath a base file.",
        steps=(
            "Select: choose the base file, then add the files to append.",
            "Configure: match columns by name or position; choose what to do with extra columns (drop, add, stop); "
            "optionally skip rows that already exist and add a source column.",
            "Preview: the before/after tables and per-file statistics.",
            "Execute and Review; the result is a new file.",
        ),
        example="Master.xlsx (10,000 rows) + NewOrders.xlsx (200 rows) → Master updated.xlsx with 10,200 rows, "
                "base rows first.",
        tips=("Turn on 'skip duplicates' when the new file may repeat rows you already have.",),
        related=("merge_excel",),
    ),
    HelpTopic(
        "compare_excel", "Compare Excel", EXCEL,
        "Finds added, deleted and modified records between an old and a new version of a file, using key columns.",
        steps=(
            "Select: choose the old file and the new file with their worksheets.",
            "Configure: pick one or more key columns (for example Invoice No) and the columns to compare; "
            "set normalisation (trim, ignore case, blank = empty, number tolerance).",
            "Preview: tabs for Added, Deleted and Modified, with counts; every changed cell is listed with old and new value.",
            "Execute: writes a report workbook (Summary, Added, Deleted, Modified, Modified Rows).",
        ),
        example="Price list January vs February with key 'SKU': 12 SKUs added, 3 removed, 40 changed price; "
                "the Modified sheet shows 'SKU 1001 | Price | 9.50 | 9.90'.",
        warnings=("A key that occurs twice stops the run unless you choose first/last record.",
                  "Only values are compared, not formatting or formulas."),
        related=("reconciliation",),
    ),
    HelpTopic(
        "reconciliation", "Excel Reconciliation", EXCEL,
        "Matches two sources (for example bank vs ledger) by key and compares amounts within a tolerance.",
        steps=(
            "Select: choose source A and source B with worksheets.",
            "Configure: add key pairs (names may differ) and amount pairs; set absolute and percent tolerance.",
            "Preview: tabs Matched, Differences, Only in A, Only in B, with totals per amount.",
            "Execute: writes a report workbook.",
        ),
        example="Bank.xlsx column 'Ref' + 'Amount' vs Ledger.xlsx 'Document No' + 'Value', tolerance 0.01: "
                "payments split in two lines are summed per reference before comparing.",
        tips=("Text amounts such as '1,250.50', '$40', '(100)' are read as numbers."),
        warnings=("Amounts that cannot be read count as zero and are reported.",),
        related=("compare_excel",),
    ),
    HelpTopic(
        "remove_duplicates", "Remove Duplicates", EXCEL,
        "Finds duplicate rows, then removes them or marks them.",
        steps=(
            "Select: add the file and worksheet.",
            "Configure: tick the key columns (nothing ticked = whole row); choose keep first / last / none; "
            "choose ignore case, trim spaces; choose remove or mark.",
            "Preview: number of duplicate groups, biggest groups and samples.",
            "Execute: cleaned rows and removed rows are written (two files or two worksheets).",
        ),
        example="Customers.xlsx with key 'Email', keep first: 'a@x.com' appears 3 times → 1 row stays, "
                "2 rows go to the Removed sheet with their Source Row numbers.",
        warnings=("'Keep none' removes every row of a duplicate group, including the first.",
                  "'01' and '1' in a text column are different values.",
                  "If there are no duplicates, Export stays disabled."),
        related=("data_cleaning",),
    ),
    HelpTopic(
        "find_replace", "Find and Replace", EXCEL,
        "Applies an ordered list of replacement rules to chosen sheets and columns.",
        steps=(
            "Select: add the file; tick the worksheets to process.",
            "Configure: add rules (Find, Replace with, Whole cell, Aa for case, Pattern for regex); limit to columns if needed.",
            "Preview: counts per rule and column and a before/after table of the changes.",
            "Execute: writes a new workbook.",
        ),
        example="Rule 1: find 'Ltd.' replace 'Limited'. Rule 2 (Pattern): find '^\\s+|\\s+$' replace '' to trim.",
        tips=("Empty Find + Whole cell fills empty cells with the replacement.",
              "Rules run in order; later rules see the result of earlier ones."),
        warnings=("By default only text columns are searched; tick the option to include numbers and dates.",
                  "Regex uses Rust syntax: groups as $1, no look-around."),
        related=("data_cleaning",),
    ),
    HelpTopic(
        "filter_extract", "Filter and Extract", EXCEL,
        "Keeps rows that match rules and exports them (and optionally the rest).",
        steps=(
            "Select: file and worksheet.",
            "Configure: add rules (column, condition, value) and choose AND / OR; choose which columns to export "
            "and whether to also export non-matching rows.",
            "Preview: per-rule counts and sample rows.",
            "Execute: matching and non-matching output as separate files or worksheets.",
        ),
        example="Region equals 'North' AND Amount greater than 1000 → HighValueNorth.xlsx.",
        tips=("'Is one of' takes values separated by ; or new lines.",
              "Dates: type 2024-03-31 or 31/03/2024 (day first)."),
        warnings=("Empty cells never match positive rules, but they do match 'does not equal'.",),
        related=("split_excel", "sort_data"),
    ),
    HelpTopic(
        "sort_data", "Sort Data", EXCEL,
        "Sorts by several columns, each with its own type and direction.",
        steps=(
            "Select: file and worksheet.",
            "Configure: add sort levels; choose Auto/Text/Natural/Number/Date, ascending or descending, "
            "blanks first or last.",
            "Preview: before/after tables.",
            "Execute: writes a new file. Optionally add an 'Original Row' column.",
        ),
        example="Department A→Z, then Salary high→low: each department's best paid employee comes first.",
        tips=("Natural sort puts 'File2' before 'File10'.",),
        warnings=("If the data is already in that order, Export stays disabled.",),
        related=("row_ops",),
    ),
    HelpTopic(
        "column_ops", "Column Operations", EXCEL,
        "Keep, remove, rename and reorder columns, and add new ones.",
        steps=(
            "Select: file and worksheet.",
            "Configure: edit the column list (keep, rename, move up/down) and add columns: blank, fixed value, "
            "copy of another column, row number or joined columns.",
            "Preview: before/after tables with the new layout.",
            "Execute: writes a new file.",
        ),
        example="Add 'Full Name' = First + ' ' + Last, remove 'Notes', rename 'Cust' to 'Customer'.",
        warnings=("New column names must be unique (case ignored).",),
        related=("column_mapping", "row_ops"),
    ),
    HelpTopic(
        "row_ops", "Row Operations", EXCEL,
        "Delete rows or ranges, delete blank rows, move rows, insert blank rows or reverse the order.",
        steps=(
            "Select: file and worksheet.",
            "Configure: add actions using Excel row numbers (header = row 1), for example 'delete 2-5'.",
            "Preview: the row map shows where each original row ends up.",
            "Execute: writes a new file.",
        ),
        example="Delete rows 2-4 (a title block), insert 1 blank row after row 10, then Execute.",
        warnings=("All row numbers are ORIGINAL Excel row numbers.",
                  "Deleting a row that another action uses as its position is an error; deleting every row is refused."),
        related=("sort_data", "data_cleaning"),
    ),
    # ---------------------------------------------------------------- transformation
    HelpTopic(
        "column_mapping", "Column Mapping", TRANSFORM,
        "Renames and standardises the columns of many files to one target layout.",
        steps=(
            "Select: add the files to convert.",
            "Configure: define the target columns in order (name, optional aliases, required or not). "
            "Choose loose matching, and what to do with unmatched columns (drop or keep) and with files that miss "
            "a required column (skip or stop).",
            "Optionally save the mapping, or load a saved one / import JSON.",
            "Preview: per file, which source column feeds which target; suspicious names are listed with a suggestion.",
            "Execute: one output file per input file.",
        ),
        example="Target 'Customer Name' with aliases 'Cust Name; Client; Name'. A file with 'client' is mapped; "
                "a file with 'Custmer' is only flagged with a suggestion, never mapped automatically.",
        tips=("Loose matching ignores case, extra spaces and the characters _ - . /",),
        related=("templates", "merge_excel"),
    ),
    HelpTopic(
        "data_cleaning", "Data Cleaning", TRANSFORM,
        "Removes blank rows and columns, trims text, fixes case, and turns placeholders into empty cells.",
        steps=(
            "Select: file and worksheet.",
            "Configure: tick the cleaning steps and edit the placeholder list (N/A, NULL, -, …); optional fill-down.",
            "Preview: counts of what changes and before/after tables.",
            "Execute: writes a new file.",
        ),
        example="'N/A' and '-' become empty, names get trimmed, fully empty rows are removed.",
        warnings=("Text steps only touch text columns unless you name columns.",
                  "If the data is already clean, Export stays disabled."),
        related=("type_conversion", "remove_duplicates"),
    ),
    HelpTopic(
        "type_conversion", "Data Type Conversion", TRANSFORM,
        "Converts chosen columns to text, number, date or yes/no and reports values that cannot be converted.",
        steps=(
            "Select: file and worksheet.",
            "Configure: for each column choose the target type; for dates optionally type the layout (e.g. %d/%m/%Y).",
            "Choose what happens to bad values: set empty and list them, or do not create the file.",
            "Preview: the problem list with the original values; then Execute.",
        ),
        example="Column 'Amount' holding '1,250', '$7', '(40)' becomes numbers 1250, 7, -40; 'abc' is listed as a problem.",
        warnings=("Whole numbers never round silently: 3.5 → whole number is a problem.",
                  "Dates cannot be converted to numbers or yes/no (use text)."),
        related=("data_cleaning",),
    ),
    HelpTopic(
        "text_transform", "Text Transformation", TRANSFORM,
        "Cleans and reshapes text with an ordered list of steps: trim, change case, find and replace, remove "
        "characters, pad, extract part of the text, split one column into several, or merge columns into one.",
        steps=(
            "Select: add the file and worksheet.",
            "Configure: press + Add step. Choose what the step does, the column, and its settings; the settings change "
            "with the choice. Use the arrows to reorder steps; each step sees the result of the one before.",
            "Result column: leave it empty to change the column in place, or type a name to put the result in a "
            "new column (placed right after the source). A name that already exists replaces that column.",
            "Preview: the steps table shows how many cells each step changed or filled with examples; the "
            "'Changed cells' tab lists Before and After for every changed cell.",
            "Transform: writes a new file. The original is never changed.",
        ),
        example="Customers.xlsx has 'Full Name' = 'Smith, John' and 'Code' = 7.\n"
                "Step 1: Split into columns, column Full Name, delimiter ',', parts 2, names 'Last, First'.\n"
                "Step 2: Change case, column Last, Title Case.\n"
                "Step 3: Pad to a width, column Code, left, character 0, width 4 → 0007.\n"
                "Step 4: Merge columns Last + First with separator ' ' into 'Display Name'.",
        tips=("Extract modes: first/last N characters, before/after a delimiter, between two markers, a regex "
              "(group 1 is used if the pattern has one), digits only, letters only, e-mail address.",
              "To use a column that an earlier step creates, type its name in the column box.",
              "Regex uses Rust syntax: groups are written $1 in the replacement, no look-around.",
              "Merge leaves out empty values by default so you do not get '- -' separators."),
        warnings=("Numbers and dates are treated as their text (7 is '7'). A numeric column only becomes text "
                  "if a value really changes, and you are told when that happens.",
                  "Empty cells stay empty. Splitting 'a, b, c' into 2 parts gives 'a' and 'b, c'.",
                  "If nothing would change and no column is added, Transform stays disabled.",
                  "The new workbook keeps values only (no formatting, formulas or macros)."),
        related=("data_cleaning", "column_ops", "type_conversion"),
    ),
    HelpTopic(
        "date_transform", "Date Transformation", TRANSFORM,
        "Reformats dates, extracts parts (year, month, weekday, quarter…), adds or subtracts time and calculates "
        "the difference between two dates, using an ordered list of steps.",
        steps=(
            "Select: add the file and worksheet.",
            "Configure: press + Add step and choose what it does: Reformat as text, Extract a part, Add or "
            "subtract time, or Difference between dates. Pick the date column and the settings; use the arrows "
            "to reorder steps. Each step sees the result of the one before.",
            "Result column: empty = change in place (reformat, add) or an automatic new name (extract, difference). "
            "A new name adds a column after its source; an existing name replaces that column.",
            "If your dates are text in an unusual layout, type it under 'Date layout in the file' (e.g. %d/%m/%Y) "
            "and say whether 03/04/2024 means 3 April.",
            "Preview: the steps table shows changes, examples and how many values are not dates; the last tab lists "
            "every changed cell and every value that is not a date. Then Transform writes a new file.",
        ),
        example="Orders.xlsx has 'Order Date' (31/03/2024) and 'Ship Date'.\n"
                "Step 1: Extract a part, Order Date, Month name → 'Order Date month name' = March.\n"
                "Step 2: Difference between dates, Order Date to Ship Date, days → 'Days from Order Date to Ship Date'.\n"
                "Step 3: Add or subtract time, Order Date, +30 days, result column 'Due Date'.\n"
                "Step 4: Reformat as text, Ship Date, 31-Mar-2024 layout.",
        tips=("Difference counts whole completed units: 31 Jan to 29 Feb is 1 month (end of month counts as "
              "reached); a later date minus an earlier one is positive, the reverse is negative.",
              "Choose 'Up to today' to calculate ages or days overdue from a single date column.",
              "Adding months or years stays inside the month: 31 Jan + 1 month = 29 Feb (28 in other years).",
              "Weekday numbers run Monday = 1 to Sunday = 7; week numbers are ISO weeks."),
        warnings=("Numbers are read as Excel serial dates, so a column of plain numbers such as years 2024 is not a "
                  "date column.",
                  "A value that is not a date gives an empty result and is listed; choose 'Do not create the file' "
                  "to stop instead.",
                  "If a step reformats a column in place as text, later steps read that text: when you typed a "
                  "date layout it must still fit, so put in-place reformatting last.",
                  "If nothing would change, Transform stays disabled. The output is a new file with values only."),
        related=("type_conversion", "text_transform", "column_ops"),
    ),
    HelpTopic(
        "formula_ops", "Formula Operations", TRANSFORM,
        "Creates calculated columns: arithmetic on columns and numbers, if-then-otherwise values, rounding, "
        "percentages and running totals. Steps run in order and later steps can use columns made by earlier ones.",
        steps=(
            "Select: add the file and worksheet.",
            "Configure: press + Add step and choose Formula, If … then … otherwise, Round, Percentage or Running total.",
            "Formula: type a formula with column names in [square brackets], for example "
            "[Price] * [Qty] * (1 + [Tax] / 100). 'Insert column' adds a column name for you. Name the new column.",
            "If … then …: add rules (If Score is greater or equal 50 then Pass …). The first rule that matches "
            "wins; 'Otherwise' covers the rest.",
            "Round, Percentage and Running total: pick the column and mode. Round changes the column in place "
            "unless you give a result name.",
            "Preview: the steps table shows examples and problems; the last tab lists changed cells and every value "
            "that could not be calculated. Then Calculate writes a new file.",
        ),
        example="Orders.xlsx has Price (text such as '1,250.50'), Qty and Score.\n"
                "Step 1: Formula 'Line Total' = [Price] * [Qty].\n"
                "Step 2: Percentage, Line Total, share of the column total, 1 decimal → 'Line Total %'.\n"
                "Step 3: Running total, Line Total, restart per Customer.\n"
                "Step 4: If … then …, 'Grade': if Score >= 50 then Pass, otherwise Fail.\n"
                "Step 5: Round, Line Total, 2 digits.",
        tips=("Operators: + - * / ^ (power), = <> > >= < <=, AND OR NOT, & joins text.",
              "Functions: IF, ROUND, ABS, SQRT, FLOOR, CEILING, MOD, SUM, AVERAGE, MIN, MAX (per row, empty values "
              "ignored), COALESCE, ISBLANK, CONTAINS, STARTSWITH, ENDSWITH. Text goes in \"quotes\".",
              "In rules, a value that looks like a number is compared as a number; put it in quotes (\"007\") to "
              "compare as text. Text comparisons ignore case and surrounding spaces.",
              "Numbers stored as text ('1,250', '$7', '(40)') are read as numbers in calculations."),
        warnings=("A cell that is not a number, a division by zero or a square root of a negative number gives an "
                  "empty result and is listed; choose 'Do not create the file' to stop instead.",
                  "Empty cells give empty results (use COALESCE([x], 0) to treat them as zero).",
                  "Dates cannot be used in calculations; get a number first with Date Transformation.",
                  "Results are rounded to 12 decimals to hide noise (0.1 + 0.2 = 0.3); all-whole results become "
                  "whole numbers. The output has values, not live formulas."),
        related=("date_transform", "type_conversion", "text_transform"),
    ),
    HelpTopic(
        "lookup_join", "Lookup and Join", TRANSFORM,
        "Brings columns from a second file (the lookup table) into your main file by matching key columns, like "
        "VLOOKUP or XLOOKUP, or lists the rows that have no match.",
        steps=(
            "Select: add your MAIN file (the one you want to add columns to) and its worksheet.",
            "Configure: choose the LOOKUP file with Browse and its worksheet. Add one or more key pairs: the main "
            "column and the lookup column that must match (the names may differ).",
            "Tick the lookup columns to bring in (none ticked = all except the keys).",
            "Choose the join type and what to do when a key appears more than once in the lookup table.",
            "Preview: counts of rows found and not found, the result, and a list of the main rows that were not found.",
            "Join: writes a new file; neither input file is changed.",
        ),
        example="Orders.xlsx has 'Customer ID'; Customers.xlsx has 'ID', 'Name', 'City'.\n"
                "Key pair: Customer ID = ID; bring Name and City; join type 'Keep every main row'. "
                "Orders now has Name and City. Choose 'Keep only main rows that were NOT found' to get a list of "
                "orders with unknown customers.",
        tips=("Join types: keep every main row (VLOOKUP), only found rows, everything from both files, or only "
              "rows NOT found.",
              "Matching ignores capital letters and spaces around keys, and 1 matches 1.0. Empty keys never match.",
              "A brought column whose name already exists gets the suffix ' (lookup)'.",
              "Tick 'Lookup status' to see Found / Not found next to every row."),
        warnings=("If a key appears twice in the lookup table, you choose: first match, last match, every match "
                  "(more result rows) or stop with examples.",
                  "The output is a new file with values only."),
        related=("merge_excel", "compare_excel", "reconciliation"),
    ),
        HelpTopic(
        "partial_lookup", "Partial Key Lookup and Join", TRANSFORM,
        "Finds each key of your main file INSIDE longer text in a second file, and joins the rows that contain it. "
        "Use it when the lookup cell holds more than the key, such as 'Order Number 1245 by Ahmed'.",
        steps=(
            "Select: add your MAIN file (the one with the keys) and its worksheet.",
            "Configure: choose the LOOKUP file with Browse, then the main key column and the lookup column whose "
            "text should contain the key.",
            "Tick the lookup columns to bring in (none ticked = all), then choose the join type and what to do "
            "when a key is found in more than one lookup row.",
            "Preview: counts of found and not found rows, the joined result, and the 'Not found' tab that lists "
            "main rows with no match and lookup rows that contain no main key.",
            "Join: writes a new file; neither input file is changed.",
        ),
        example="Main file column 'Key': 1245, 1246.   Lookup column 'Order Details': 'Order Number 1245 by Ahmed', "
                "'Order Number 1246 by John'.\nMain key = Key, search in = Order Details: key 1245 is joined to the "
                "Ahmed row and 1246 to the John row.",
        tips=("A key matches only as a whole. 1245 is found in 'Order 1245 by Ahmed', '#1245,' and 'ORD-1245', but "
              "never in 12450, 91245 or A1245. Spaces and punctuation count as boundaries; letters and digits do not.",
              "Numbers and text both work: 1245 and 1245.0 are the same key, and capitals are ignored (switchable).",
              "One lookup cell may hold several keys (e.g. 'Orders 1245 and 1246'); it is found by each of them.",
              "Raise 'Shortest key to search for' if very short keys such as 1 or 7 would match too many rows.",
              "Tick 'Lookup status' to see Found / Not found next to every row."),
        warnings=("If one key is found in several lookup rows you choose: the first row, the last row, every row "
                  "(more result rows) or stop with examples.",
                  "Empty keys never match. The output is a new file with values only.",
                  "For exact matches (the whole cell equals the key) use Lookup and Join instead."),
        related=("lookup_join", "merge_excel", "reconciliation"),
    ),
    HelpTopic(
        "group_aggregate", "Group and Aggregate", TRANSFORM,
        "Summarises a worksheet by one or more columns: totals, averages, counts, smallest, largest, first, last, "
        "different values.",
        steps=(
            "Select: add the file and worksheet.",
            "Configure: tick the columns to group by (none = one total row for the whole sheet).",
            "Add calculations: pick the function and the column, and optionally a name for the result column.",
            "Preview: the summary table and a list of any values that were not numbers.",
            "Summarise: writes the summary as a new file.",
        ),
        example="Sales.xlsx: group by Region, then Sum of Amount, Average of Amount and Count different values of "
                "Customer → one row per region with a 'Rows' column.",
        tips=("Groups ignore capital letters and spaces: 'north' and 'North ' are one group; the first spelling is shown.",
              "Sum, average and median read numbers stored as text ('1,250', '$7', '(40)').",
              "Smallest/largest compare numbers when every value is a number, dates as dates, otherwise as text.",
              "'List the different values' gives e.g. 'Apple, Pear' for each group."),
        warnings=("A cell that is not a number is left out of sum/average/median and listed in the preview.",
                  "Blank group values form one group with an empty name."),
        related=("pivot_unpivot", "remove_duplicates", "formula_ops"),
    ),
    HelpTopic(
        "pivot_unpivot", "Pivot and Unpivot", TRANSFORM,
        "Reshapes a worksheet. Pivot turns the values of one column into new column headers; Unpivot turns several "
        "columns into rows.",
        steps=(
            "Select: add the file and worksheet.",
            "Choose Pivot or Unpivot at the top of the Configure step.",
            "Pivot: tick the row columns, choose the column whose values become headers, the value column and the "
            "calculation (sum, count, average, min, max, first). Optionally fill empty cells (e.g. 0) and add totals.",
            "Unpivot: tick the id columns to keep, tick the columns to turn into rows, and name the two new columns.",
            "Preview shows the result; then Reshape writes a new file.",
        ),
        example="Pivot: Sales rows with Region, Month, Amount → one row per Region, one column per Month, "
                "cells = sum of Amount, plus a Total column and row.\n"
                "Unpivot: a sheet with ID, Jan, Feb, Mar → rows 'ID | Attribute (month) | Value'.",
        tips=("Pivot columns are sorted (numbers as numbers); untick 'sort' to keep the order of first appearance.",
              "Unpivot keeps the rows of one record together and can leave out empty values.",
              "A pivot is limited to 500 new columns; choose a column with fewer different values."),
        warnings=("Index and header values are matched ignoring capital letters and spaces.",
                  "Totals are only available for sum and count.",
                  "If unpivoted columns have different types, the values become text."),
        related=("group_aggregate", "column_ops"),
    ),
    HelpTopic(
        "import_export", "Data Import and Export", EXCEL,
        "Converts many files at once between Excel (XLSX), CSV, TSV and text (TXT), and lets you choose the text "
        "encoding and delimiter, for example to read a semicolon-separated file or write a CSV that opens correctly "
        "in Excel.",
        steps=(
            "Select: drop files (Excel, CSV, TSV, TXT or ZIP) or press Add folder… to add every spreadsheet in a folder.",
            "Convert to: choose XLSX, CSV, TSV or TXT.",
            "Worksheets: for Excel files choose the first worksheet, one by name, or all of them. For text output "
            "'all' makes one file per worksheet; for XLSX output they stay together in one workbook.",
            "Reading text files: leave encoding and delimiter on 'Detect automatically', or set them when the "
            "preview shows strange characters or everything in one column.",
            "Keep every value as text when codes such as 00123, 1E5 or 3/4 must stay exactly as written.",
            "Choose the output folder and what to do when a file already exists, then press Preview.",
            "Preview: one line per file with the new file names, and the first rows of the first file. Press Convert.",
            "Review: a result per file. A file with a problem is skipped and listed; the others are still converted.",
        ),
        example="Convert 40 monthly CSV exports (semicolon-separated, Windows-1252) into XLSX workbooks: set the "
                "delimiter to Semicolon, the encoding to Windows-1252, Convert to XLSX.",
        tips=("Choose 'UTF-8 with BOM' for CSV files that will be opened in Excel: accented letters then display correctly.",
              "ZIP archives are unpacked safely into a temporary folder and every supported file inside is converted.",
              "Very large files are converted in pieces, so they do not have to fit in memory."),
        warnings=("Only values are converted: formatting, formulas (their last saved results are kept) and macros are not.",
                  "Legacy .xls files can be read but the output is always a new XLSX, CSV, TSV or TXT file.",
                  "Your original files are never changed."),
        related=("merge_excel", "split_excel", "batch_files"),
    ),
    HelpTopic(
        "batch_files", "File Batch Processing", ENTERPRISE,
        "Applies the same saved settings of an operation (cleaning, sorting, validation, standardization …) to many "
        "files in one go, and writes a report of what happened to every file.",
        steps=(
            "Prepare once: open the operation (for example Data Cleaning), choose a typical file, configure it, and "
            "press 'Save these settings for batch processing…' on its Configure page. Give the settings a name.",
            "Select: come to File Batch Processing and drop the files, or press Add folder… (tick 'Include subfolders' "
            "to go deeper).",
            "Configure: choose the operation and its saved settings (press Refresh if you just saved them). Leave "
            "Worksheet empty to use the first worksheet of every file, or type a worksheet name.",
            "Choose the output format (or keep the one in the settings), the output folder, and what to do when a file "
            "exists. Press Preview.",
            "Preview: the settings are tested on the first usable file without writing anything: you see its result and "
            "any warnings, plus one line per file with its worksheet and a problem if one cannot be used.",
            "Press Process all files. Each file gets its own new file; a 'Batch report' workbook lists the result of "
            "every file.",
            "Review: Done, Skipped (nothing to change, or blocked) or Failed, with the reason. Fix those files and run "
            "them again.",
        ),
        example="Apply 'Monthly clean-up' (trim, remove blank rows, fix dates) to the 100 branch files in a folder; "
                "100 new files are written next to a report that lists the three files that had no 'Date' column.",
        tips=("Only the first usable file is fully tested in the preview; the other files are checked when they run.",
              "Files with the same name in different folders never overwrite each other: the second one gets (2).",
              "Operations that need a second file (Lookup and Join, Master Data Comparison, mapping files) use the same "
              "second file for every file in the batch."),
        warnings=("A column used by the settings must exist in every file, otherwise that file is skipped and reported.",
                  "Originals are never changed. Merge, Split, Compare, Reconcile and Append work on several files at "
                  "once by themselves and are not part of a batch."),
        related=("data_cleaning", "import_export", "templates"),
    ),
    HelpTopic(
        "template_mgmt", "Template Management", ENTERPRISE,
        "One place for everything you saved: column mappings, rules and the operation settings saved for File Batch "
        "Processing. Rename, describe, duplicate or delete them, and move them to another computer with export and import.",
        steps=(
            "Open Template Management. Every saved item is listed with its type, description, when it was saved and "
            "when it was last used.",
            "Use the type list and the search box to find a template. Select one to see its settings on the right-hand "
            "side below the table.",
            "Rename… changes the name (names must be unique within a type). Edit description… tells your colleagues "
            "what the settings are for.",
            "Duplicate makes a copy to try changes on. Delete removes a template for good (files you created with "
            "it are not affected).",
            "Open operation jumps to the screen the settings belong to.",
            "Export selected… saves one template, Export all shown… saves what the list currently shows, as a .json file.",
            "Import… reads a .json file made by ExcelWorks. If a template with the same name already exists choose Keep "
            "both, Replace mine or Skip them.",
        ),
        example="Colleague A saves 'Monthly clean-up' for Data Cleaning and exports it. Colleague B imports the file and "
                "uses it in File Batch Processing on 80 branch files.",
        tips=("Create batch settings with 'Save these settings for batch processing…' on the Configure page of an operation.",
              "Export before reinstalling or moving to a new computer: the file contains only settings, no spreadsheet data.",
              "Keep both on import never changes your existing templates: the new one gets a number added to its name."),
        warnings=("Delete cannot be undone: export first if you may need the settings again.",
                  "Only import template files from people you trust. A template contains settings, never programs, but "
                  "wrong settings can change your data in the new files.",
                  "Settings that point to another file (a lookup or master list) keep the path they were saved with: check "
                  "it after importing on another computer."),
        related=("batch_files", "column_mapping", "data_cleaning"),
    ),
    HelpTopic(
        "audit_reports", "Audit Reports", ENTERPRISE,
        "Reports built from the audit trail, the permanent record of every operation you ran: when, which files, how "
        "many records, how long, whether it succeeded, the error if it failed and the one-line result it recorded.",
        steps=(
            "Choose the report: Processing summary, Audit trail, Data quality, Validation, Reconciliation and "
            "comparison, Duplicates, or Errors and failures.",
            "Choose the period (all time, today, last 7 or 30 days, this month, or custom dates written as YYYY-MM-DD).",
            "Narrow it down with the operation list, the result (succeeded, failed, cancelled) and the search box, which "
            "looks in summaries, errors and file names.",
            "The cards show the key figures for what is selected. The tabs show the report and, where there is one, a "
            "breakdown by operation or by day.",
            "Export to Excel… writes the report, its breakdown tabs and a Summary sheet (figures, filters, notes). "
            "Export to CSV… writes the main table.",
        ),
        example="Month-end: choose 'Validation report', period 'This month', and export to Excel to show how many "
                "validation runs found problems, and which files they were.",
        tips=("'Errors and failures' groups the same error together, so repeated problems show up with a count.",
              "Tick 'Include folder paths' when the report must say exactly where the files were; otherwise only file "
              "names are shown and exported.",
              "Clearing the processing history does not clear the audit trail, so reports stay complete."),
        warnings=("The audit trail never contains spreadsheet contents, only names, counts, times and messages.",
                  "Runs recorded before this version have no summary text; their other details are complete.",
                  "A report shows what each operation recorded; it does not re-check your files."),
        related=("data_validation", "master_data", "reconciliation", "remove_duplicates", "history"),
    ),
    HelpTopic(
        "workflow_builder", "Workflow Builder", AUTOMATION,
        "Chains operations into a workflow: for example clean the data, remove duplicates, validate, sort. Each step uses "
        "settings you saved from that operation's screen, and works on the result of the step before it.",
        steps=(
            "Prepare the steps: open each operation you need (Data Cleaning, Remove Duplicates, Data Validation …), "
            "configure it on a typical file and press its 'Save these settings…' button on the Configure page.",
            "Open the Workflow Builder and give the workflow a name (and, if you like, a description).",
            "Choose an operation and its saved settings, then press Add step. Repeat for every step, in the order "
            "they should run.",
            "Select a step and use Move up, Move down or Remove step to change the chain.",
            "Press Save workflow. It appears in Saved Workflows and in Template Management.",
            "To change a workflow later, choose it under 'open a saved workflow' (or press Edit in Saved Workflows), "
            "change the steps and save it again with the same name.",
        ),
        example="Branch report: 1. Data Cleaning → 2. Remove Duplicates (key: Invoice No) → 3. Data Validation → "
                "4. Sort Data. Saved as 'Monthly branch report'.",
        tips=("A step copies the saved settings when you add it. If you later change the settings on the operation "
              "screen, remove the step and add it again to use the new ones.",
              "All steps must use the same 'first row contains headers' setting, because each step passes its result "
              "to the next one.",
              "Operations available as steps: the 14 batch operations plus Filter and Extract, Remove Duplicates and "
              "Find and Replace."),
        warnings=("A step that needs a column must find it: a later step cannot use a column that an earlier step "
                  "removed or renamed.",
                  "Merge, Split, Compare, Reconcile, Append, Column Mapping and Worksheet Operations are not workflow steps "
                  "yet because they work on several files or worksheets at once."),
        related=("saved_workflows", "batch_files", "template_mgmt"),
    ),
    HelpTopic(
        "saved_workflows", "Saved Workflows", AUTOMATION,
        "Runs a saved workflow on new files. Every file goes through all the steps and you get one new file per input, plus "
        "a report of what happened to each file and step.",
        steps=(
            "Select: drop the files, or press Add folder… to add a whole folder.",
            "Configure: choose the saved workflow. Leave Worksheet empty to use the first worksheet of every file. "
            "Choose the output format, the output folder and what to do if a file already exists.",
            "Press Preview. The whole chain is tested on the first usable file without writing anything: you see each "
            "step (rows in → rows out) and the final result.",
            "Press Run workflow. Each file is processed on its own; only its final result is written.",
            "Review: Done, Unchanged (no step changed anything, no file written), Stopped (a step left no rows) or "
            "Failed (with the reason). The workflow report lists every step of every file.",
        ),
        example="Run 'Monthly branch report' on the 25 branch files in a folder: 24 new files are written; one file is "
                "reported as Failed because it has no 'Invoice No' column.",
        tips=("A step that finds nothing to change simply passes the data on.",
              "Choose 'Stop at the first problem' when all files must succeed or none should be trusted.",
              "Files are named <original>_<workflow name>."),
        warnings=("A step that leaves no rows (a filter that matches nothing) stops that file: the problem is reported "
                  "instead of silently producing an empty file.",
                  "Only the first usable file is tested in the preview; the others are checked when they run.",
                  "Your original files are never changed."),
        related=("workflow_builder", "batch_files", "audit_reports"),
    ),
    HelpTopic(
        "batch_jobs", "Batch Jobs", AUTOMATION,
        "A job remembers a whole task: which saved settings or workflow to run, which folder (or list of files) to take "
        "the files from and where to write the results. Run jobs yourself, queue several, and review every run.",
        steps=(
            "Press New job… and give it a name.",
            "Choose what it runs: the saved settings of one operation (made with 'Save these settings' on that screen) or "
            "a saved workflow from the Workflow Builder.",
            "Choose where the files come from: a folder with file name patterns (for example *.xlsx), or a fixed list of "
            "files. 'Only files that were not processed before' makes each run pick up just the new or changed files.",
            "Choose the output folder (it must differ from the input folder), the output format and what to do if a "
            "result file already exists.",
            "Select the job and press Check selected to test it without writing anything, then Run selected. Several "
            "selected jobs wait in a queue and run one after the other.",
            "Review: the Run history lists every run with its result, the number of files and any message. Select a run "
            "to read it in full; the report workbook path is shown too.",
        ),
        example="Job 'Branch files': workflow 'Monthly branch report', folder D:\\Branches\\Incoming, output folder "
                "D:\\Branches\\Done. Each day you drop the new files in Incoming and press Run: only the new ones are "
                "processed and the others are left alone.",
        tips=("Check selected shows what would happen (files found, settings problems) and writes nothing.",
              "'Forget processed files' makes the next run process the whole folder again.",
              "Files that failed are tried again on the next run; files that were processed are not.",
              "Files still being saved (changed in the last few seconds) are left for the next run.",
              "Every run also appears in History and Audit Reports as 'Automation Job'."),
        warnings=("Results are always new files: your originals are never changed.",
                  "Deleting a job keeps its run history.",
                  "The job checks the saved settings or workflow by name when it runs. If you delete or rename them, the "
                  "job fails with a clear message until you choose them again."),
        related=("scheduled_tasks", "saved_workflows", "batch_files", "template_mgmt", "audit_reports"),
    ),
    HelpTopic(
        "scheduled_tasks", "Scheduled Tasks", AUTOMATION,
        "Runs saved jobs by themselves at the times you choose: once, every N minutes, every day, or on chosen weekdays. "
        "Jobs run only while ExcelWorks is open.",
        steps=(
            "Create the job first in Batch Jobs and make sure Check selected works.",
            "Here, select the job and choose how often it runs. Enter times as HH:MM (24 hours) and one-time runs as "
            "YYYY-MM-DD HH:MM. The line under the form shows the next run time.",
            "Press Save schedule. The job now appears as 'On' with its next run.",
            "Leave ExcelWorks open. The schedule is checked every 30 seconds and due jobs join the queue.",
            "Review: 'Scheduled runs' lists what ran by itself, and what was skipped. Pause scheduler stops everything "
            "from starting by itself; Run due jobs now checks immediately.",
        ),
        example="'Branch files' every weekday (Mon–Fri) at 07:30. On Monday at 07:30 it runs; if ExcelWorks was closed "
                "at that time, the run is skipped and noted, unless 'run once when ExcelWorks is open again' is ticked.",
        tips=("A job that is still running when it is due again is not started twice.",
              "Use 'only new files' in the job so every scheduled run takes just what arrived since the last one.",
              "Switch off keeps the job and its schedule but stops automatic runs."),
        warnings=("Nothing runs while ExcelWorks is closed or the computer is asleep.",
                  "A run that is more than 15 minutes late is treated as missed.",
                  "Times are the computer's local time."),
        related=("batch_jobs", "saved_workflows", "audit_reports"),
    ),
    HelpTopic(
        "faq", "Large files and troubleshooting", GENERAL,
        "Answers to the most common questions about speed, big files and files that will not open.",
        steps=(
            "A file is slow: Excel (.xlsx) files are slower to read and much slower to write than CSV. For very large "
            "results choose CSV as the output format; a 500,000 row result takes seconds as CSV and about ten times "
            "longer as .xlsx.",
            "'Too large to open completely': the whole file would not fit in the free memory of this computer. Close other "
            "programs, or cut the file into smaller parts first with Split Excel or Split by Column, or work on a CSV copy.",
            "'Not a valid Excel workbook': the file is damaged, was only partly downloaded, or is not really an .xlsx "
            "(for example a CSV or a web page saved as .xlsx). Open it in Excel and use Save As, or download it again.",
            "'Password-protected': remove the password in Excel (File > Info > Protect Workbook) and try again.",
            "'Access denied' or 'locked': the file is open in Excel or on a read-only folder. Close it or choose another "
            "output folder.",
            "'The sheet is empty' or a missing column: check the worksheet name and that the header is in the first "
            "non-empty row. Switch off 'first row is a header' if the file has none.",
        ),
        example="A 400,000 row sales file in a monthly workflow: set the workflow output to CSV, check the result there, "
                "and only export the final summary as .xlsx.",
        tips=("Excel allows 1,048,576 rows per worksheet. Longer results continue on a new worksheet automatically.",
              "Cells longer than 32,767 characters are cut by Excel itself; ExcelWorks warns you when this happens.",
              "Formula error cells such as #DIV/0! are kept as text so Data Validation can find them.",
              "Files that fail in a batch or workflow are reported one by one; the other files are still processed.",
              "Your files are never changed. If something looks wrong, the original is still there."),
        warnings=("The log file never contains cell values. If you send a log to support it is safe to share.",),
        related=("getting_started", "safety", "batch_files"),
    ),
    HelpTopic(
        "data_validation", "Data Validation", ENTERPRISE,
        "Checks every cell against rules you choose and gives you the data with a Validation column plus a list "
        "of every problem (row, column, value, rule, message).",
        steps=(
            "Select: add the file and worksheet.",
            "Configure: press + Add rule. Pick a column and a check: must not be empty, must be unique, a type "
            "(number, whole number, date, e-mail), a number range, a text length, one of a list, a pattern (regex), "
            "a date range, or a comparison with another column (End >= Start).",
            "Choose the result: all rows with a Validation column, only rows without problems, or only rows with problems.",
            "Preview: the rules table shows how many rows fail each rule; the Problems tab lists every problem.",
            "Validate: writes a new workbook with the data and, in XLSX output, the sheets 'Issues' and 'Rule summary'.",
        ),
        example="Customers.xlsx: Email must be an e-mail address; Age is a whole number between 18 and 99; Status "
                "is one of Open; Closed; Country code must match ^[A-Z]{2}$; End Date >= Start Date.\n"
                "Result: 'Validation' says OK or e.g. 'Email is not a valid e-mail address; Age must be a number between 18 and 99'.",
        tips=("Empty cells pass every rule except 'must not be empty' and 'unique'; add 'must not be empty' where "
              "a value is required.",
              "Write your own message for a rule to make the report friendlier for the people who fix the data.",
              "Numbers may be stored as text ('1,250'); dates use day first unless you untick the option.",
              "List values are separated by ; , or new lines and compared ignoring case."),
        warnings=("'Unique' flags every row that shares a value, not only the later ones.",
                  "The output is a new file; the Issues and Rule summary sheets are only written in XLSX output."),
        related=("master_data", "data_cleaning", "standardization"),
    ),
    HelpTopic(
        "master_data", "Master Data Comparison", ENTERPRISE,
        "Checks that the values in your data exist in a master list kept in another file (customers, products, "
        "cost centres, codes) and shows what is missing, with suggestions.",
        steps=(
            "Select: add the file you want to check and its worksheet.",
            "Configure: choose the MASTER LIST file with Browse, then its worksheet.",
            "Add checks: pick your column and the master column the values must exist in. Add more pairs for more columns.",
            "Choose the result: all rows with a check column for each pair, only fully valid rows, or only rows "
            "with a value that is not in the master list.",
            "Preview: counts per column, and the list of values that were not found with the closest master value.",
            "Compare: writes a new workbook with a 'Not in master' sheet (and optionally 'Master not used').",
        ),
        example="Invoices.xlsx 'Supplier' vs Suppliers.xlsx 'Name'. 'Acmee Ltd' is reported as 'Not in master list – "
                "did you mean 'ACME LTD'?'. Tick 'list master values no row uses' to find unused suppliers.",
        tips=("Matching ignores capital letters and spaces around values, and 1 matches 1.0.",
              "Empty values are not checked and never make a row invalid.",
              "Use Lookup and Join instead when you want to bring extra columns from the master list."),
        warnings=("Suggestions need a value that is at least 80% similar to a master value.",
                  "Neither file is changed."),
        related=("lookup_join", "data_validation", "standardization"),
    ),
    HelpTopic(
        "standardization", "Data Standardization", ENTERPRISE,
        "Makes names, codes, phone numbers, e-mail addresses and spellings consistent with a list of steps.",
        steps=(
            "Select: add the file and worksheet.",
            "Configure: press + Add step, choose what it does and the column. Leave 'Result column' empty to change "
            "the column in place, or type a name for a new column.",
            "Replace variants: type lines like 'UAE; U.A.E.; United Arab Emirates = AE', or load a two-column file "
            "(variant, standard).",
            "Unify spellings: values that differ only in case, spaces or punctuation become the most common spelling.",
            "Preview: the steps table and every changed cell (before and after).",
            "Standardise: writes a new workbook; XLSX output also has a 'Changes' sheet with each distinct change.",
        ),
        example="Country: 'UAE', 'U.A.E.', 'United Arab Emirates' → AE.  Company: 'ACME Ltd.', 'Acme Ltd', "
                "'acme  ltd' → 'Acme Ltd'.  Code 'ab-12' → 'AB12' (padded to width 6: '00AB12').  "
                "Phone '050 123 4567' with country code 971 → '+971501234567'.",
        tips=("Names keep McDonald, O'Neil and small words (van, bin, de, of) in lower case.",
              "Mapping lines are matched ignoring case and spaces; values without a rule stay as they are.",
              "A phone number starting with + or 00 keeps its own country code."),
        warnings=("A variant mapped to two different standards stops the run with a message.",
                  "Empty cells stay empty. The original file is never changed."),
        related=("data_cleaning", "text_transform", "master_data"),
    ),
    # ---------------------------------------------------------------- dashboard / admin
    HelpTopic("overview", "Overview", DASH,
              "Shows a summary of recent activity and quick-start buttons.",
              steps=("Use the quick-start buttons to jump into an operation.", "Click a recent item to repeat or review it."),
              related=("history",)),
    HelpTopic("recent_projects", "Recent Projects", DASH,
              "Lists recently used templates and workflows so you can reopen them.",
              steps=("Select an entry and open it to continue where you left off.",), related=("templates",)),
    HelpTopic("recent_files", "Recent Files", DASH,
              "Files you opened or processed recently.",
              steps=("Select a file to see details or pin it to Favorites.",),
              tips=("Files that were moved or deleted are marked as missing.",)),
    HelpTopic("history", "Processing History", DASH,
              "Every operation that was run: when, what, how many files and rows, and the result.",
              steps=("Search or filter the list.", "Select a row to see the output files and messages."),
              tips=("Failed and cancelled runs are listed too, with the reason.",)),
    HelpTopic("favorites", "Favorites", DASH,
              "Pinned files and operations for one-click access.",
              steps=("Use the star in the top bar to pin the current screen.", "Click a favorite to open it.")),
    HelpTopic("settings", "Settings", ADMIN,
              "Theme, text size, default folders, safety, logging, and options for large files and speed.",
              steps=("Change a value and press Save settings.",
                     "Theme changes apply at once (Ctrl+T toggles light/dark).",
                     "Text size: Small, Normal, Large or Extra large. Everything grows or shrinks together; use Large if the "
                     "text is hard to read on a high-resolution screen.",
                     "Faster Excel reader: opens .xlsx files several times faster. Switch it off only if a file shows "
                     "wrong values (the normal reader is then used).",
                     "Memory limit per file: Automatic uses the memory that is free at that moment. Enter a number of "
                     "megabytes to be more careful on a shared computer. A file that needs more is refused with a clear "
                     "message instead of freezing the computer.",
                     "Restore display and speed defaults puts text size, the reader and the memory limit back."),
              tips=("Keyboard: Tab and Shift+Tab move between fields, Space presses buttons and ticks boxes, Enter opens the "
                    "selected row of a list, Ctrl+K searches the screens.",
                    "Clicking a field's name moves to the field."),
              warnings=("Logging never stores spreadsheet contents.",),
              related=("faq",)),
    HelpTopic("logs", "Processing Logs", ADMIN,
              "The audit trail and the application log, for troubleshooting.",
              steps=("Pick the log, filter by level or text, and copy lines to share with support.",)),
    HelpTopic("database", "Database Management", ADMIN,
              "Backup, restore and maintain the local database that stores history, favorites and templates.",
              steps=("Create a backup before big changes.", "Restore replaces the current data with the backup."),
              warnings=("Restoring replaces your current history and templates.",)),
    HelpTopic("about", "About", ADMIN, "Version and environment information.",
              steps=("Copy the details when reporting a problem.",)),
    HelpTopic("help", "Help & Guide", GENERAL,
              "This guide: one page for each screen, with steps and an example.",
              steps=("Pick a topic on the left, or type in the search box.",
                     "The ? button on any screen opens its page directly; F1 does the same.")),
]

HELP: dict[str, HelpTopic] = {t.id: t for t in _TOPICS}
GROUP_ORDER = (GENERAL, DASH, EXCEL, TRANSFORM, ENTERPRISE, AUTOMATION, ADMIN)


def topic_for(view_id: str) -> str:
    """Topic id to show for a screen. Screens not written yet open the general 'Getting started' page."""
    return view_id if view_id in HELP else "getting_started"


def topics_by_group() -> list[tuple[str, list[HelpTopic]]]:
    groups: dict[str, list[HelpTopic]] = {g: [] for g in GROUP_ORDER}
    for t in _TOPICS:
        groups.setdefault(t.group, []).append(t)
    return [(g, ts) for g, ts in groups.items() if ts]


def search(query: str) -> list[HelpTopic]:
    q = query.strip().lower()
    if not q:
        return list(_TOPICS)
    words = q.split()
    return [t for t in _TOPICS if all(w in (t.title + "\n" + t.plain_text()).lower() for w in words)]


def nav_ids() -> set[str]:
    return {item.id for _cat, item in all_items()}
