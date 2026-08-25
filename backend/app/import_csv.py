from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Callable

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from .database import SessionLocal
from .models import CustomerAlert, CustomerEvent, FollowupRecord, ProjectGroup
from .schemas import PROJECT_CODE_PATTERN


EVENT_TYPES = {
    "poster_scan",
    "website_visit",
    "app_stay",
    "register",
    "trial_credit",
    "deposit",
    "payment_attempt",
    "payment_failed",
    "payment_success",
    "recovered_payment",
}
ALERT_TYPES = {"payment_failed", "registered_no_deposit", "trial_no_conversion", "high_stay_no_register"}
ALERT_STATUSES = {"open", "claimed", "waiting_feedback", "scheduled_callback", "converted", "closed"}
FOLLOWUP_RESULTS = {"continue_followup", "waiting_feedback", "scheduled_callback", "converted", "closed"}
ANONYMOUS_KEY = re.compile(r"^[A-Za-z0-9_-]{4,80}$")
MAX_NUMERIC_18_2 = Decimal("10000000000000000")


@dataclass
class RowIssue:
    row: int
    code: str
    message: str


@dataclass
class ImportReport:
    kind: str
    mode: str
    total_rows: int
    inserted: int
    updated: int
    rejected: int
    committed: bool
    issues: list[RowIssue]

    def to_dict(self) -> dict:
        payload = asdict(self)
        payload["issues"] = [asdict(issue) for issue in self.issues]
        return payload


class RowValidationError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _required(row: dict[str, str], field: str) -> str:
    value = (row.get(field) or "").strip()
    if not value:
        raise RowValidationError("required", f"{field} 不能为空")
    return value


def _bounded(value: str, field: str, maximum: int, optional: bool = True) -> str | None:
    value = value.strip()
    if not value:
        if optional:
            return None
        raise RowValidationError("required", f"{field} 不能为空")
    if len(value) > maximum:
        raise RowValidationError("field_too_long", f"{field} 最长允许 {maximum} 个字符")
    return value


def _datetime(value: str, field: str, optional: bool = False) -> datetime | None:
    value = value.strip()
    if optional and not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise RowValidationError("invalid_time", f"{field} 不是有效 ISO 8601 时间") from exc
    if parsed.tzinfo is None:
        raise RowValidationError("invalid_time", f"{field} 必须包含时区，例如 +08:00 或 Z")
    return parsed.astimezone(timezone.utc)


def _decimal(value: str, field: str, optional: bool = True) -> Decimal | None:
    value = value.strip()
    if optional and not value:
        return None
    try:
        parsed = Decimal(value)
    except (InvalidOperation, ValueError) as exc:
        raise RowValidationError("invalid_amount", f"{field} 不是有效金额") from exc
    if not parsed.is_finite():
        raise RowValidationError("invalid_amount", f"{field} 必须是有限金额")
    if parsed < 0:
        raise RowValidationError("invalid_amount", f"{field} 不得为负数")
    try:
        quantized = parsed.quantize(Decimal("0.01"))
    except InvalidOperation as exc:
        raise RowValidationError("invalid_amount", f"{field} 超出金额精度范围") from exc
    if quantized >= MAX_NUMERIC_18_2:
        raise RowValidationError("invalid_amount", f"{field} 超出 NUMERIC(18,2) 范围")
    return quantized


def _integer(
    value: str,
    field: str,
    default: int,
    minimum: int = 0,
    maximum: int = 2_147_483_647,
) -> int:
    if not value.strip():
        return default
    try:
        parsed = int(value)
    except ValueError as exc:
        raise RowValidationError("invalid_integer", f"{field} 必须是整数") from exc
    if parsed < minimum:
        raise RowValidationError("invalid_integer", f"{field} 不得小于 {minimum}")
    if parsed > maximum:
        raise RowValidationError("invalid_integer", f"{field} 不得大于 {maximum}")
    return parsed


def _currency(value: str, amount: Decimal | None) -> str | None:
    value = value.strip().upper()
    if not value and amount is None:
        return None
    value = value or "CNY"
    if not re.fullmatch(r"[A-Z]{3}", value):
        raise RowValidationError("invalid_currency", "currency 必须是 3 位大写币种代码")
    return value


def _customer_key(value: str) -> str:
    value = value.strip()
    if not ANONYMOUS_KEY.fullmatch(value):
        raise RowValidationError("invalid_customer_key", "customer_key 只允许匿名字母、数字、下划线和连字符")
    return value


def _project_code(value: str, optional: bool = True) -> str | None:
    value = value.strip()
    if optional and not value:
        return None
    if not PROJECT_CODE_PATTERN.fullmatch(value):
        raise RowValidationError("invalid_project_code", "project_code 必须以小写 od 结尾")
    return value


def _metadata(value: str) -> dict:
    if not value.strip():
        return {}
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError as exc:
        raise RowValidationError("invalid_json", "metadata_json 不是有效 JSON") from exc
    if not isinstance(parsed, dict):
        raise RowValidationError("invalid_json", "metadata_json 必须是 JSON 对象")
    return parsed


def _groups(db: Session) -> dict[str, ProjectGroup]:
    return {group.code: group for group in db.scalars(select(ProjectGroup)).all()}


def _group(value: str, groups: dict[str, ProjectGroup], optional: bool = True) -> ProjectGroup | None:
    code = value.strip().lower()
    if optional and not code:
        return None
    if len(code) > 16:
        raise RowValidationError("field_too_long", "project_group 最长允许 16 个字符")
    if code not in groups:
        raise RowValidationError("unknown_group", f"未知项目组：{code or '(空)'}")
    return groups[code]


def _read_rows(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError("CSV 缺少表头")
        return [{key: value or "" for key, value in row.items()} for row in reader]


def import_customer_events(db: Session, rows: list[dict[str, str]], mode: str) -> ImportReport:
    groups = _groups(db)
    seen: set[str] = set()
    prepared: list[tuple[int, CustomerEvent | None, dict]] = []
    issues: list[RowIssue] = []
    for row_number, row in enumerate(rows, 2):
        try:
            event_id = _bounded(row.get("event_id", ""), "event_id", 80, optional=False)
            assert event_id is not None
            if event_id in seen:
                raise RowValidationError("duplicate_event", f"文件内 event_id 重复：{event_id}")
            seen.add(event_id)
            event_type = _required(row, "event_type")
            if event_type not in EVENT_TYPES:
                raise RowValidationError("invalid_event_type", f"不支持的 event_type：{event_type}")
            amount = _decimal(row.get("amount", ""), "amount")
            group = _group(row.get("project_group", ""), groups)
            values = {
                "event_id": event_id,
                "customer_key": _customer_key(_required(row, "customer_key")),
                "event_type": event_type,
                "occurred_at": _datetime(_required(row, "occurred_at"), "occurred_at"),
                "project_group_id": group.id if group else None,
                "channel": _bounded(row.get("channel", ""), "channel", 64),
                "content_id": _bounded(row.get("content_id", ""), "content_id", 80),
                "poster_id": _bounded(row.get("poster_id", ""), "poster_id", 80),
                "source_name": _bounded(row.get("source_name", ""), "source_name", 120),
                "amount": amount,
                "currency": _currency(row.get("currency", ""), amount),
                "event_metadata": _metadata(row.get("metadata_json", "")),
            }
            existing = db.scalar(select(CustomerEvent).where(CustomerEvent.event_id == event_id))
            if existing and mode == "insert":
                raise RowValidationError("duplicate_event", f"event_id 已存在：{event_id}")
            prepared.append((row_number, existing, values))
        except RowValidationError as exc:
            issues.append(RowIssue(row_number, exc.code, exc.message))
    return _apply_prepared(db, "customer-events", mode, rows, prepared, issues, CustomerEvent)


def import_alerts(db: Session, rows: list[dict[str, str]], mode: str) -> ImportReport:
    groups = _groups(db)
    seen: set[str] = set()
    prepared: list[tuple[int, CustomerAlert | None, dict]] = []
    issues: list[RowIssue] = []
    for row_number, row in enumerate(rows, 2):
        try:
            dedupe_key = _bounded(row.get("dedupe_key", ""), "dedupe_key", 180, optional=False)
            assert dedupe_key is not None
            if dedupe_key in seen:
                raise RowValidationError("duplicate_alert", f"文件内 dedupe_key 重复：{dedupe_key}")
            seen.add(dedupe_key)
            alert_type = _required(row, "alert_type")
            if alert_type not in ALERT_TYPES:
                raise RowValidationError("invalid_alert_type", f"不支持的 alert_type：{alert_type}")
            priority = _required(row, "priority").upper()
            if priority not in {"P0", "P1", "P2"}:
                raise RowValidationError("invalid_priority", "priority 只能是 P0、P1 或 P2")
            status = (row.get("status") or "open").strip()
            if status not in ALERT_STATUSES:
                raise RowValidationError("invalid_status", f"不支持的 status：{status}")
            amount = _decimal(row.get("amount", ""), "amount")
            group = _group(row.get("project_group", ""), groups)
            source_group = _group(row.get("source_project_group", ""), groups)
            project_code = _project_code(row.get("project_code", ""))
            if status != "open" and (group is None or project_code is None):
                raise RowValidationError("incomplete_claim", "非 open 预警必须提供 project_group 和 project_code")
            values = {
                "dedupe_key": dedupe_key,
                "customer_key": _customer_key(_required(row, "customer_key")),
                "alert_type": alert_type,
                "reason": _bounded(row.get("reason", ""), "reason", 240, optional=False),
                "priority": priority,
                "status": status,
                "score": _integer(row.get("score", ""), "score", 0, 0),
                "source_name": _bounded(row.get("source_name", ""), "source_name", 120),
                "amount": amount,
                "currency": _currency(row.get("currency", ""), amount) or "CNY",
                "source_project_group_id": source_group.id if source_group else None,
                "channel": _bounded(row.get("channel", ""), "channel", 64),
                "project_group_id": group.id if group else None,
                "project_code": project_code,
                "claimed_by": _bounded(row.get("claimed_by", ""), "claimed_by", 80),
                "next_followup_at": _datetime(row.get("next_followup_at", ""), "next_followup_at", optional=True),
                "version": _integer(row.get("version", ""), "version", 1, 1),
                "created_at": _datetime(_required(row, "created_at"), "created_at"),
                "updated_at": _datetime(row.get("updated_at", ""), "updated_at", optional=True)
                or _datetime(_required(row, "created_at"), "created_at"),
            }
            existing = db.scalar(select(CustomerAlert).where(CustomerAlert.dedupe_key == dedupe_key))
            if existing and mode == "insert":
                raise RowValidationError("duplicate_alert", f"dedupe_key 已存在：{dedupe_key}")
            prepared.append((row_number, existing, values))
        except RowValidationError as exc:
            issues.append(RowIssue(row_number, exc.code, exc.message))
    return _apply_prepared(db, "alerts", mode, rows, prepared, issues, CustomerAlert)


def import_followups(db: Session, rows: list[dict[str, str]], mode: str) -> ImportReport:
    groups = _groups(db)
    seen: set[str] = set()
    prepared: list[tuple[int, FollowupRecord | None, dict]] = []
    issues: list[RowIssue] = []
    for row_number, row in enumerate(rows, 2):
        try:
            record_id = _bounded(row.get("id", ""), "id", 36, optional=False)
            assert record_id is not None
            if record_id in seen:
                raise RowValidationError("duplicate_followup", f"文件内 id 重复：{record_id}")
            seen.add(record_id)
            alert_id = _bounded(row.get("alert_id", ""), "alert_id", 36, optional=False)
            assert alert_id is not None
            alert = db.get(CustomerAlert, alert_id)
            if alert is None:
                raise RowValidationError("unknown_alert", f"预警不存在：{alert_id}")
            result = _required(row, "result")
            if result not in FOLLOWUP_RESULTS:
                raise RowValidationError("invalid_result", f"不支持的 result：{result}")
            group = _group(row.get("project_group", ""), groups, optional=False)
            values = {
                "id": record_id,
                "alert_id": alert_id,
                "result": result,
                "note": row.get("note", "").strip() or None,
                "project_group_id": group.id,
                "project_code": _project_code(row.get("project_code", ""), optional=False),
                "next_followup_at": _datetime(row.get("next_followup_at", ""), "next_followup_at", optional=True),
                "actor": _bounded(row.get("actor", ""), "actor", 80) or "csv-import",
                "created_at": _datetime(_required(row, "created_at"), "created_at"),
            }
            existing = db.get(FollowupRecord, record_id)
            if existing and mode == "insert":
                raise RowValidationError("duplicate_followup", f"跟进记录 id 已存在：{record_id}")
            prepared.append((row_number, existing, values))
        except RowValidationError as exc:
            issues.append(RowIssue(row_number, exc.code, exc.message))
    return _apply_prepared(db, "followups", mode, rows, prepared, issues, FollowupRecord)


def _apply_prepared(
    db: Session,
    kind: str,
    mode: str,
    rows: list[dict[str, str]],
    prepared: list[tuple[int, object | None, dict]],
    issues: list[RowIssue],
    model: type,
) -> ImportReport:
    if issues:
        db.rollback()
        return ImportReport(kind, mode, len(rows), 0, 0, len(issues), False, issues)
    inserted = updated = 0
    last_row = 2
    for row_number, existing, values in prepared:
        last_row = row_number
        try:
            if existing:
                target = existing
                for key, value in values.items():
                    setattr(target, key, value)
                updated += 1
            else:
                target = model(**values)
                db.add(target)
                inserted += 1
            db.flush([target])
        except SQLAlchemyError as exc:
            db.rollback()
            issue = _database_issue(row_number, exc)
            return ImportReport(kind, mode, len(rows), 0, 0, 1, False, [issue])
    if mode == "validate":
        db.rollback()
        committed = False
    else:
        try:
            db.commit()
            committed = True
        except SQLAlchemyError as exc:
            db.rollback()
            issue = _database_issue(last_row, exc)
            return ImportReport(kind, mode, len(rows), 0, 0, 1, False, [issue])
    return ImportReport(kind, mode, len(rows), inserted, updated, 0, committed, [])


def _database_issue(row_number: int, exc: SQLAlchemyError) -> RowIssue:
    original = getattr(exc, "orig", exc)
    detail = " ".join(str(original).split())[:300]
    message = "数据库写入失败，整批已回滚"
    if detail:
        message = f"{message}：{detail}"
    return RowIssue(row_number, "database_error", message)


IMPORTERS: dict[str, Callable[[Session, list[dict[str, str]], str], ImportReport]] = {
    "customer-events": import_customer_events,
    "alerts": import_alerts,
    "followups": import_followups,
}


def write_error_report(path: Path, issues: list[RowIssue]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["row", "code", "message"])
        writer.writeheader()
        writer.writerows(asdict(issue) for issue in issues)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Validate and import FOD CSV data")
    parser.add_argument("--type", choices=sorted(IMPORTERS), required=True, dest="kind")
    parser.add_argument("--file", type=Path, required=True)
    parser.add_argument("--mode", choices=("validate", "insert", "upsert"), default="validate")
    parser.add_argument("--errors", type=Path, help="write row-level validation errors to a CSV file")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not args.file.is_file():
        print(json.dumps({"error": f"file not found: {args.file}"}, ensure_ascii=False))
        return 2
    rows = _read_rows(args.file)
    with SessionLocal() as db:
        report = IMPORTERS[args.kind](db, rows, args.mode)
    if args.errors and report.issues:
        write_error_report(args.errors, report.issues)
    print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    return 2 if report.issues else 0


if __name__ == "__main__":
    sys.exit(main())
