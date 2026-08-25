from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

from app.models import CustomerAlert, CustomerEvent, MetricSnapshot, ProjectGroup
from app.services.time_windows import period_window


def _current_timestamp() -> datetime:
    start, end = period_window("day", "Asia/Shanghai")
    return start + (end - start) / 2


def _add_paid_customer(
    db: Session,
    group: ProjectGroup,
    customer: str,
    timestamp: datetime,
    channel: str,
) -> None:
    for sequence, event_type in enumerate(("poster_scan", "register", "deposit", "payment_success")):
        db.add(
            CustomerEvent(
                event_id=f"{customer}-{event_type}",
                customer_key=customer,
                event_type=event_type,
                occurred_at=timestamp,
                project_group_id=group.id,
                channel=channel,
                content_id=f"content-{sequence}",
                amount=Decimal("1000.00") if event_type in {"deposit", "payment_success"} else None,
                currency="CNY" if event_type in {"deposit", "payment_success"} else None,
                event_metadata={},
            )
        )


def test_overview_and_rankings_are_computed_from_database(client, db: Session, groups) -> None:
    timestamp = _current_timestamp()
    _add_paid_customer(db, groups["zod"], "cus_zod_001", timestamp, "视频号")
    _add_paid_customer(db, groups["zod"], "cus_zod_002", timestamp, "视频号")
    _add_paid_customer(db, groups["fod"], "cus_fod_001", timestamp, "宣讲会")
    db.add(
        CustomerAlert(
            dedupe_key="test:overview:alert",
            customer_key="cus_alert_001",
            alert_type="payment_failed",
            reason="支付失败",
            priority="P0",
            status="open",
            score=99,
            created_at=timestamp,
            updated_at=timestamp,
        )
    )
    db.commit()

    overview_response = client.get("/api/v1/dashboard/overview", params={"period": "day"})
    rankings_response = client.get("/api/v1/rankings", params={"period": "day"})

    assert overview_response.status_code == 200
    overview = overview_response.json()
    assert [step["count"] for step in overview["funnel"]] == [3, 3, 3, 3]
    assert overview["metrics"]["paid_customers"] == 3
    assert overview["metrics"]["scan_to_payment_rate"] == 100.0
    assert overview["metrics"]["open_alerts"] == 1
    assert overview["metrics"]["p0_alerts"] == 1

    assert rankings_response.status_code == 200
    rankings = rankings_response.json()
    assert rankings["project_groups"][0]["name"] == "zod"
    assert rankings["project_groups"][0]["paid_customers"] == 2
    assert rankings["project_groups"][0]["is_champion"] is True
    assert sum(row["is_champion"] for row in rankings["project_groups"]) == 1
    assert rankings["contents"]
    assert rankings["channels"]


@pytest.mark.parametrize("endpoint", ["dashboard/overview", "dashboard/trend"])
def test_unknown_dashboard_project_group_is_explicit_422(client, groups, endpoint: str) -> None:
    response = client.get(f"/api/v1/{endpoint}", params={"project_group": "missing"})

    assert response.status_code == 422
    assert response.json() == {
        "error": {
            "code": "unknown_project_group",
            "message": "项目组不存在或已停用",
        }
    }


@pytest.mark.parametrize(
    ("period", "days", "expected_points"),
    [("day", 10, 10), ("week", 90, 7), ("month", 7, 30)],
)
def test_trend_period_has_clear_daily_range(client, groups, period: str, days: int, expected_points: int) -> None:
    response = client.get(
        "/api/v1/dashboard/trend",
        params={"period": period, "days": days},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["period"] == period
    assert {len(series["points"]) for series in payload["series"]} == {expected_points}
    for series in payload["series"]:
        dates = [point["date"] for point in series["points"]]
        assert dates == sorted(dates)


def test_alert_type_filter_is_exact_and_validated(client, db: Session, groups) -> None:
    timestamp = _current_timestamp()
    for alert_type in ("payment_failed", "trial_no_conversion"):
        db.add(
            CustomerAlert(
                dedupe_key=f"filter:{alert_type}",
                customer_key=f"cus_{alert_type}",
                alert_type=alert_type,
                reason=alert_type,
                priority="P1",
                status="open",
                score=80,
                created_at=timestamp,
                updated_at=timestamp,
            )
        )
    db.commit()

    response = client.get("/api/v1/alerts", params={"alert_type": "payment_failed"})

    assert response.status_code == 200
    assert response.json()["total"] == 1
    assert response.json()["items"][0]["alert_type"] == "payment_failed"
    assert client.get("/api/v1/alerts", params={"alert_type": "not-a-rule"}).status_code == 422


@pytest.mark.parametrize(
    ("filter_name", "filter_value", "inactive"),
    [
        ("project_group", "missing", False),
        ("source_project_group", "missing", False),
        ("project_group", "fod", True),
        ("source_project_group", "fod", True),
    ],
)
def test_alert_project_group_filters_reject_unknown_and_inactive_groups(
    client,
    db: Session,
    groups,
    filter_name: str,
    filter_value: str,
    inactive: bool,
) -> None:
    if inactive:
        groups["fod"].is_active = False
        db.commit()

    response = client.get("/api/v1/alerts", params={filter_name: filter_value})

    assert response.status_code == 422
    assert response.json() == {
        "error": {
            "code": "unknown_project_group",
            "message": "项目组不存在或已停用",
        }
    }


def test_alert_project_group_filters_accept_active_group(client, groups) -> None:
    response = client.get("/api/v1/alerts", params={"source_project_group": "zod"})

    assert response.status_code == 200


def test_source_filters_use_the_same_attribution_for_alerts_and_events(client, db: Session, groups) -> None:
    timestamp = _current_timestamp()
    _add_paid_customer(db, groups["zod"], "cus_source_zod", timestamp, "视频号")
    _add_paid_customer(db, groups["fod"], "cus_source_fod", timestamp, "宣讲会")
    # This alert was claimed by fod, but was triggered by a zod/video event.
    db.add(
        CustomerAlert(
            dedupe_key="test:source:claimed",
            customer_key="cus_source_zod",
            alert_type="payment_failed",
            reason="source filter",
            priority="P0",
            status="claimed",
            score=99,
            source_project_group_id=groups["zod"].id,
            channel="视频号",
            project_group_id=groups["fod"].id,
            project_code="pay-z001od",
            created_at=timestamp,
            updated_at=timestamp,
        )
    )
    # Unattributed historical data belongs in the all view only.
    db.add(
        CustomerAlert(
            dedupe_key="test:source:historical",
            customer_key="cus_source_history",
            alert_type="payment_failed",
            reason="historical",
            priority="P1",
            status="open",
            score=50,
            created_at=timestamp,
            updated_at=timestamp,
        )
    )
    db.commit()

    filters = {"period": "day", "project_group": "zod", "channel": "视频号"}
    overview = client.get("/api/v1/dashboard/overview", params=filters)
    trend = client.get("/api/v1/dashboard/trend", params={**filters, "days": 7})
    rankings = client.get("/api/v1/rankings", params=filters)
    alerts = client.get("/api/v1/alerts", params={"source_project_group": "zod", "channel": "视频号"})

    assert overview.status_code == trend.status_code == rankings.status_code == alerts.status_code == 200
    assert overview.json()["metrics"]["open_alerts"] == 1
    assert sum(point["value"] for point in trend.json()["series"][2]["points"]) == 1
    assert rankings.json()["channels"] == [
        {"rank": 1, "name": "视频号", "scans": 1, "registrations": 1, "paid_customers": 1, "conversion_rate": 100.0, "revenue": 1000.0}
    ]
    assert alerts.json()["total"] == 1
    assert alerts.json()["items"][0]["project_group"] == "fod"
    assert alerts.json()["items"][0]["source_project_group"] == "zod"

    responsibility_queue = client.get("/api/v1/alerts", params={"project_group": "fod"})
    assert responsibility_queue.json()["total"] == 1


def test_dashboard_reads_live_data_not_metric_snapshots(client, db: Session, groups) -> None:
    timestamp = _current_timestamp()
    _add_paid_customer(db, groups["zod"], "cus_live", timestamp, "视频号")
    db.add(
        MetricSnapshot(
            period_type="day",
            snapshot_date=timestamp.date(),
            project_group_id=None,
            metric_key="paid_customers",
            value=999999,
            dimensions={"stale": True},
        )
    )
    db.commit()

    overview = client.get("/api/v1/dashboard/overview", params={"period": "day"}).json()
    rankings = client.get("/api/v1/rankings", params={"period": "day"}).json()
    trend = client.get("/api/v1/dashboard/trend", params={"period": "day", "days": 7}).json()
    assert overview["metrics"]["paid_customers"] == 1
    assert rankings["project_groups"][0]["paid_customers"] == 1
    assert sum(point["value"] for point in trend["series"][1]["points"]) == 1
