from __future__ import annotations

import re
from datetime import date, datetime
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


PROJECT_CODE_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,29}od$")


class FollowupResult(StrEnum):
    CONTINUE = "continue_followup"
    WAITING = "waiting_feedback"
    SCHEDULED = "scheduled_callback"
    CONVERTED = "converted"
    CLOSED = "closed"


class FunnelStep(BaseModel):
    key: str
    label: str
    count: int
    step_conversion_rate: float
    overall_conversion_rate: float
    dropoff_count: int


class OverviewMetrics(BaseModel):
    paid_customers: int
    scan_to_payment_rate: float
    open_alerts: int
    p0_alerts: int
    recovered_amount: float
    recovery_rate: float


class MetricComparisons(BaseModel):
    paid_customers_delta: float
    scan_to_payment_rate_delta: float
    open_alerts_delta: float
    recovered_amount_delta: float


class DashboardOverview(BaseModel):
    period: Literal["day", "week", "month"]
    timezone: str
    updated_at: datetime
    funnel: list[FunnelStep]
    metrics: OverviewMetrics
    comparisons: MetricComparisons


class TrendPoint(BaseModel):
    date: date
    value: float


class TrendSeries(BaseModel):
    key: str
    label: str
    points: list[TrendPoint]


class DashboardTrend(BaseModel):
    period: Literal["day", "week", "month"]
    timezone: str
    series: list[TrendSeries]


class ProjectGroupRanking(BaseModel):
    rank: int
    name: str
    conversion_rate: float
    paid_customers: int
    revenue: float
    delta: float
    is_champion: bool


class AttributionRanking(BaseModel):
    rank: int
    name: str
    scans: int
    registrations: int
    paid_customers: int
    conversion_rate: float
    revenue: float


class RankingsResponse(BaseModel):
    period: Literal["day", "week", "month"]
    project_groups: list[ProjectGroupRanking]
    contents: list[AttributionRanking]
    channels: list[AttributionRanking]


class AlertSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    customer_key: str
    alert_type: str
    reason: str
    priority: Literal["P0", "P1", "P2"]
    status: str
    score: int
    source_name: str | None
    amount: float | None
    currency: str
    source_project_group: str | None
    channel: str | None
    project_group: str | None
    project_code: str | None
    next_followup_at: datetime | None
    version: int
    created_at: datetime
    updated_at: datetime
    recommended_project_code: str


class TimelineItem(BaseModel):
    id: str
    occurred_at: datetime
    kind: Literal["customer_event", "claim", "followup"]
    key: str
    label: str
    note: str | None = None
    amount: float | None = None
    currency: str | None = None


class AlertDetail(AlertSummary):
    timeline: list[TimelineItem]


class AlertListResponse(BaseModel):
    items: list[AlertSummary]
    total: int
    page: int
    page_size: int


ProjectCode = Annotated[str, Field(min_length=3, max_length=32)]


class ClaimAlertRequest(BaseModel):
    project_group: str = Field(min_length=3, max_length=16)
    project_code: ProjectCode
    expected_version: int = Field(ge=1)

    @field_validator("project_group")
    @classmethod
    def normalize_group(cls, value: str) -> str:
        return value.strip().lower()

    @field_validator("project_code")
    @classmethod
    def validate_project_code(cls, value: str) -> str:
        value = value.strip()
        if not PROJECT_CODE_PATTERN.fullmatch(value):
            raise ValueError("项目代号须由字母、数字、下划线或连字符组成，并以小写 od 结尾")
        return value


class UpdateAlertResultRequest(BaseModel):
    result: FollowupResult
    note: str | None = Field(default=None, max_length=1000)
    next_followup_at: datetime | None = None
    expected_version: int = Field(ge=1)

    @field_validator("note")
    @classmethod
    def normalize_note(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        return normalized or None


class HealthResponse(BaseModel):
    status: Literal["ok"]
    database: Literal["ok"]
    version: str
