"""Maps navigation ids to view classes. Anything not registered gets the 'planned' placeholder."""
from __future__ import annotations

from typing import Callable

from app.constants import find_item
from app.context import AppContext
from ui.views.admin_views import AboutView, DatabaseView, LogsView, SettingsView
from ui.components.card import PageHeader
from ui.views.base import BaseView, ViewHost
from ui.views.dashboard import OverviewView
from ui.views.history_views import FavoritesView, HistoryView, RecentFilesView, RecentProjectsView
from ui.views.duplicates_view import DuplicatesView
from ui.views.filter_view import FilterExtractView
from ui.views.merge_view import MergeExcelView
from ui.views.replace_view import ReplaceView
from ui.views.compare_view import CompareView
from ui.views.reconcile_view import ReconcileView
from ui.views.mapping_view import MappingView
from ui.views.cleaning_view import CleaningView
from ui.views.typeconv_view import TypeConvView
from ui.views.textops_view import TextOpsView
from ui.views.dateops_view import DateOpsView
from ui.views.formula_view import FormulaView
from ui.views.group_view import GroupView
from ui.views.pivot_view import PivotView
from ui.views.lookup_view import LookupView
from ui.views.partial_lookup_view import PartialLookupView
from ui.views.validation_view import ValidationView
from ui.views.master_view import MasterView
from ui.views.standard_view import StandardView
from ui.views.import_export_view import ImportExportView
from ui.views.batch_view import BatchFilesView
from ui.views.template_view import TemplateView
from ui.views.audit_view import AuditReportsView
from ui.views.saved_workflows_view import SavedWorkflowsView
from ui.views.workflow_builder_view import WorkflowBuilderView
from ui.views.batch_jobs_view import BatchJobsView
from ui.views.scheduled_tasks_view import ScheduledTasksView
from ui.views.append_view import AppendView
from ui.views.sort_view import SortView
from ui.views.column_view import ColumnView
from ui.views.row_view import RowView
from ui.views.help_view import HelpView
from ui.views.operation_stub import UpcomingModuleView
from ui.views.split_view import SplitExcelView
from ui.views.worksheet_view import WorksheetView

# Register real views here as each phase lands.
IMPLEMENTED: dict[str, Callable[[AppContext, ViewHost], BaseView]] = {
    "overview": OverviewView,
    "recent_projects": RecentProjectsView,
    "recent_files": RecentFilesView,
    "history": HistoryView,
    "favorites": FavoritesView,
    "settings": SettingsView,
    "logs": LogsView,
    "database": DatabaseView,
    "about": AboutView,
    "split_excel": SplitExcelView,
    "merge_excel": MergeExcelView,
    "filter_extract": FilterExtractView,
    "remove_duplicates": DuplicatesView,
    "find_replace": ReplaceView,
    "compare_excel": CompareView,
    "reconciliation": ReconcileView,
    "column_mapping": MappingView,
    "data_cleaning": CleaningView,
    "type_conversion": TypeConvView,
    "text_transform": TextOpsView,
    "date_transform": DateOpsView,
    "formula_ops": FormulaView,
    "group_aggregate": GroupView,
    "pivot_unpivot": PivotView,
    "lookup_join": LookupView,
    "partial_lookup": PartialLookupView,
    "data_validation": ValidationView,
    "master_data": MasterView,
    "standardization": StandardView,
    "import_export": ImportExportView,
    "batch_files": BatchFilesView,
    "template_mgmt": TemplateView,
    "audit_reports": AuditReportsView,
    "saved_workflows": SavedWorkflowsView,
    "workflow_builder": WorkflowBuilderView,
    "batch_jobs": BatchJobsView,
    "scheduled_tasks": ScheduledTasksView,
    "append_data": AppendView,
    "sort_data": SortView,
    "column_ops": ColumnView,
    "row_ops": RowView,
    "combine_sheets": WorksheetView,
    "help": HelpView,
}


def create_view(item_id: str, ctx: AppContext, host: ViewHost) -> BaseView:
    factory = IMPLEMENTED.get(item_id)
    if factory:
        view = factory(ctx, host)
    else:
        found = find_item(item_id)
        if not found:
            raise KeyError(f"Unknown view: {item_id}")
        category, item = found
        view = UpcomingModuleView(ctx, host, item, category.label)
    attach_help(view, item_id, host)
    return view


def attach_help(view: BaseView, item_id: str, host: ViewHost) -> None:
    """Give the screen's PageHeader a "?" button that opens the guide page for this screen."""
    if item_id == "help":
        return
    header = view.findChild(PageHeader)
    if header is not None:
        header.set_help(lambda: host.open_help(item_id))
