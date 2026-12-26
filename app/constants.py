"""Constants and the data-driven navigation registry.

Adding a new module to the application = add one NavItem here and register a view class
in ui/views/registry.py.
"""
from __future__ import annotations

from dataclasses import dataclass

SUPPORTED_INPUT_EXTENSIONS = (".xlsx", ".xlsm", ".xls", ".csv", ".tsv", ".txt", ".zip")
SUPPORTED_OUTPUT_EXTENSIONS = (".xlsx", ".csv", ".tsv", ".txt")
EXCEL_MAX_ROWS = 1_048_576
EXCEL_MAX_COLUMNS = 16_384

OPERATION_STEPS = ("Select", "Configure", "Preview", "Execute", "Review", "Export")

STATUS_SUCCESS = "success"
STATUS_FAILED = "failed"
STATUS_CANCELLED = "cancelled"
STATUS_RUNNING = "running"


@dataclass(frozen=True)
class NavItem:
    id: str
    label: str
    description: str
    phase: int  # development phase in which the real implementation lands


@dataclass(frozen=True)
class NavCategory:
    id: str
    label: str
    icon: str
    items: tuple[NavItem, ...]


NAV: tuple[NavCategory, ...] = (
    NavCategory("dashboard", "Dashboard", "dashboard", (
        NavItem("overview", "Overview", "Activity summary and quick start.", 1),
        NavItem("recent_projects", "Recent Projects", "Recently used templates and workflows.", 1),
        NavItem("recent_files", "Recent Files", "Files you opened or processed recently.", 1),
        NavItem("history", "Processing History", "Every operation that was run.", 1),
        NavItem("favorites", "Favorites", "Pinned files and operations.", 1),
    )),
    NavCategory("excel_ops", "Excel Operations", "table", (
        NavItem("split_excel", "Split Excel", "Split a file by rows, sheets, column values or size.", 2),
        NavItem("merge_excel", "Merge Excel", "Merge many files or sheets into one workbook.", 2),
        NavItem("combine_sheets", "Combine Worksheets", "Combine, copy, rename, reorder and extract worksheets.", 2),
        NavItem("append_data", "Append Data", "Append rows from one file to another.", 2),
        NavItem("compare_excel", "Compare Excel", "Find added, deleted and modified records.", 3),
        NavItem("reconciliation", "Excel Reconciliation", "Match two sources with keys and tolerances.", 3),
        NavItem("remove_duplicates", "Remove Duplicates", "Find, keep or export duplicate rows.", 2),
        NavItem("find_replace", "Find and Replace", "Literal, whole-cell and regex replacement rules.", 2),
        NavItem("filter_extract", "Filter and Extract", "Advanced multi-group filters with split export.", 2),
        NavItem("sort_data", "Sort Data", "Multi-column sorting.", 2),
        NavItem("column_ops", "Column Operations", "Add, remove, rename and reorder columns.", 2),
        NavItem("row_ops", "Row Operations", "Insert, delete and reorder rows.", 2),
    )),
    NavCategory("transform", "Data Transformation", "transform", (
        NavItem("column_mapping", "Column Mapping", "Map source columns to a target layout.", 3),
        NavItem("data_cleaning", "Data Cleaning", "Blank rows/columns, nulls, inconsistent values.", 3),
        NavItem("type_conversion", "Data Type Conversion", "Convert and validate column types.", 3),
        NavItem("text_transform", "Text Transformation", "Trim, case, split, combine, extract.", 3),
        NavItem("date_transform", "Date Transformation", "Reformat dates, extract parts, differences.", 3),
        NavItem("formula_ops", "Formula Operations", "Calculated columns and rounding.", 3),
        NavItem("lookup_join", "Lookup and Join", "VLOOKUP/XLOOKUP style joins.", 3),
        NavItem("partial_lookup", "Partial Key Lookup and Join", "Find keys inside longer text and join.", 3),
        NavItem("pivot_unpivot", "Pivot and Unpivot", "Pivot and unpivot tables.", 3),
        NavItem("group_aggregate", "Group and Aggregate", "Group by with sum, count, avg, min, max.", 3),
    )),
    NavCategory("enterprise", "Enterprise Tools", "shield", (
        NavItem("data_validation", "Data Validation", "Rule-based validation with error reports.", 3),
        NavItem("master_data", "Master Data Comparison", "Validate data against master lists.", 3),
        NavItem("standardization", "Data Standardization", "Standardize names, codes and formats.", 3),
        NavItem("batch_files", "File Batch Processing", "Run one configuration over many files.", 4),
        NavItem("template_mgmt", "Template Management", "Manage saved configurations.", 4),
        NavItem("import_export", "Data Import and Export", "Convert between XLSX, CSV, TSV, TXT.", 2),
        NavItem("audit_reports", "Audit Reports", "Processing, quality and validation reports.", 4),
    )),
    NavCategory("automation", "Automation", "bolt", (
        NavItem("saved_workflows", "Saved Workflows", "Run and manage saved workflows.", 4),
        NavItem("workflow_builder", "Workflow Builder", "Chain operations into a reusable workflow.", 4),
        NavItem("batch_jobs", "Batch Jobs", "Saved jobs: run, queue and review them.", 4),
        NavItem("scheduled_tasks", "Scheduled Tasks", "Run saved jobs automatically while ExcelWorks is open.", 4),
    )),
    NavCategory("admin", "Administration", "gear", (
        NavItem("settings", "Settings", "Theme, folders, safety and logging options.", 1),
        NavItem("logs", "Processing Logs", "Audit trail and application log.", 1),
        NavItem("database", "Database Management", "Backup, restore and maintain the local database.", 1),
        NavItem("help", "Help & Guide", "How each screen works, with examples.", 1),
        NavItem("about", "About", "Version and environment information.", 1),
    )),
)


def all_items() -> list[tuple[NavCategory, NavItem]]:
    return [(cat, item) for cat in NAV for item in cat.items]


def find_item(item_id: str) -> tuple[NavCategory, NavItem] | None:
    for cat, item in all_items():
        if item.id == item_id:
            return cat, item
    return None
