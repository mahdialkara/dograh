"""Run history for the Agent Runs page and its CSV export."""

from datetime import datetime
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import joinedload

from api.db.base_client import BaseDBClient
from api.db.filters import (
    apply_workflow_run_filters,
    get_workflow_run_order_clause,
)
from api.db.models import (
    WorkflowModel,
    WorkflowRunModel,
)
from api.utils.recording_artifacts import get_recording_storage_key

# Filters the org-wide usage surfaces accept. Anything else in the request is
# dropped, so a caller can't reach fields the usage page doesn't expose. The
# listing and the CSV export share this so they can't drift apart.
USAGE_ALLOWED_FILTERS = frozenset(
    {
        "duration",
        "dispositionCode",
        "callerNumber",
        "calledNumber",
        "runId",
        "workflowId",
        "campaignId",
        "callDirection",
        "callChannel",
    }
)


class UsageHistoryClient(BaseDBClient):
    """The run history behind Agent Runs, and the same query for its CSV export."""

    async def get_usage_history(
            self,
            organization_id: int,
            start_date: Optional[datetime] = None,
            end_date: Optional[datetime] = None,
            limit: int = 50,
            offset: int = 0,
            filters: Optional[list[dict]] = None,
            sort_by: Optional[str] = None,
            sort_order: str = "desc",
        ) -> tuple[list[dict], int, int]:
            """Get paginated workflow runs with usage for an organization.

            Args:
                sort_by: Field to sort by ('duration', 'created_at'); defaults to created_at
                sort_order: 'asc' or 'desc'
            """
            async with self.async_session() as session:
                query = (
                    select(WorkflowRunModel)
                    .join(WorkflowModel, WorkflowRunModel.workflow_id == WorkflowModel.id)
                    .where(
                        WorkflowModel.organization_id == organization_id,
                        WorkflowRunModel.usage_info.isnot(None),
                    )
                )

                # Apply date filters if provided
                if start_date:
                    query = query.where(WorkflowRunModel.created_at >= start_date)
                if end_date:
                    query = query.where(WorkflowRunModel.created_at <= end_date)

                # Only allow specific filters for usage history endpoint
                # This ensures security and prevents unexpected filter attributes
                sanitized_filters = []

                if filters:
                    for filter_item in filters:
                        attribute = filter_item.get("attribute")

                        # Only process allowed filters
                        if attribute in USAGE_ALLOWED_FILTERS:
                            sanitized_filters.append(filter_item)

                # Apply filters using the common filter function
                query = apply_workflow_run_filters(query, sanitized_filters)

                # Get total count
                count_result = await session.execute(
                    select(func.count()).select_from(query.subquery())
                )
                total_count = count_result.scalar()

                # Tie-break on id so paging stays stable when many runs share the
                # same duration (or timestamp) — without it, rows can repeat or be
                # skipped across pages.
                order_clause = get_workflow_run_order_clause(sort_by, sort_order)
                results = await session.execute(
                    query.options(joinedload(WorkflowRunModel.workflow))
                    .order_by(order_clause, WorkflowRunModel.id.desc())
                    .limit(limit)
                    .offset(offset)
                )
                runs = results.scalars().all()

                # Format runs
                formatted_runs = []
                total_duration_seconds = 0
                for run in runs:
                    call_duration = (run.usage_info or {}).get("call_duration_seconds", 0)
                    total_duration_seconds += int(round(call_duration))

                    ic = run.initial_context or {}
                    caller_number = ic.get("caller_number")
                    called_number = ic.get("called_number") or ic.get("phone_number")
                    # DEPRECATED: phone_number — use caller_number/called_number.
                    # Inbound runs only have caller_number/called_number; the
                    # caller_number is the customer. Outbound runs use the
                    # phone_number key written by the dispatchers.
                    if run.call_type == "inbound":
                        phone_number = caller_number
                    else:
                        phone_number = ic.get("phone_number")

                    # Extract disposition from gathered_context
                    disposition = None
                    if run.gathered_context:
                        disposition = run.gathered_context.get("mapped_call_disposition")

                    run_data = {
                        "id": run.id,
                        "workflow_id": run.workflow_id,
                        "workflow_name": run.workflow.name if run.workflow else None,
                        "name": run.name,
                        "created_at": run.created_at.isoformat(),
                        "call_duration_seconds": int(round(call_duration)),
                        "recording_url": run.recording_url,
                        "transcript_url": run.transcript_url,
                        "user_recording_url": get_recording_storage_key(run.extra, "user"),
                        "bot_recording_url": get_recording_storage_key(run.extra, "bot"),
                        "extra": run.extra,
                        "public_access_token": run.public_access_token,
                        "phone_number": phone_number,
                        "caller_number": caller_number,
                        "called_number": called_number,
                        "call_type": run.call_type,
                        "mode": run.mode,
                        "disposition": disposition,
                        "initial_context": run.initial_context,
                        "gathered_context": run.gathered_context,
                    }


                    formatted_runs.append(run_data)

                return formatted_runs, total_count, total_duration_seconds

    async def get_usage_runs_for_report(
            self,
            organization_id: int,
            start_date: Optional[datetime] = None,
            end_date: Optional[datetime] = None,
            filters: Optional[list[dict]] = None,
        ) -> list:
            """Get filtered runs for an organization-scoped usage CSV report.

            Mirrors the filter allowlist used by `get_usage_history`, but selects
            only the columns needed by `build_run_report_csv` and returns every
            matching run (no pagination).
            """
            async with self.async_session() as session:
                query = (
                    select(
                        WorkflowRunModel.id,
                        WorkflowRunModel.workflow_id,
                        WorkflowRunModel.definition_id,
                        WorkflowRunModel.campaign_id,
                        WorkflowRunModel.created_at,
                        WorkflowRunModel.call_type,
                        WorkflowRunModel.initial_context,
                        WorkflowRunModel.gathered_context,
                        WorkflowRunModel.usage_info,
                        WorkflowRunModel.public_access_token,
                    )
                    .join(WorkflowModel, WorkflowRunModel.workflow_id == WorkflowModel.id)
                    .where(
                        WorkflowModel.organization_id == organization_id,
                        WorkflowRunModel.usage_info.isnot(None),
                    )
                    .order_by(WorkflowRunModel.created_at.desc())
                )

                if start_date:
                    query = query.where(WorkflowRunModel.created_at >= start_date)
                if end_date:
                    query = query.where(WorkflowRunModel.created_at <= end_date)

                sanitized_filters = []
                if filters:
                    for filter_item in filters:
                        if filter_item.get("attribute") in USAGE_ALLOWED_FILTERS:
                            sanitized_filters.append(filter_item)

                query = apply_workflow_run_filters(query, sanitized_filters)

                result = await session.execute(query)
                return list(result.all())
