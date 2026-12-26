"""CSV parsing, validation, deduplication, and idempotent upsert logic."""

from __future__ import annotations

import io
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import pandas as pd
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Ticket, utc_now

REQUIRED_COLUMNS: tuple[str, ...] = ("ticket_id", "created_at", "subject", "description")
OPTIONAL_COLUMNS: tuple[str, ...] = ("resolved_at", "category", "priority")
MAX_ERROR_SAMPLES = 20
MAX_TICKET_ID_LEN = 128
MAX_CATEGORY_LEN = 128
MAX_PRIORITY_LEN = 64
LOOKUP_CHUNK_SIZE = 500


class CSVValidationError(ValueError):
    """Raised when an uploaded CSV cannot be accepted as a whole."""


@dataclass
class UploadSummary:
    total_rows: int = 0
    inserted: int = 0
    updated: int = 0
    unchanged: int = 0
    skipped_invalid: int = 0
    skipped_duplicate_in_file: int = 0
    errors: list[dict[str, Any]] = field(default_factory=list)
    errors_truncated: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_rows": self.total_rows,
            "inserted": self.inserted,
            "updated": self.updated,
            "unchanged": self.unchanged,
            "skipped_invalid": self.skipped_invalid,
            "skipped_duplicate_in_file": self.skipped_duplicate_in_file,
            "errors": self.errors,
            "errors_truncated": self.errors_truncated,
        }


def _normalize_utc(dt: datetime | None) -> datetime | None:
    """Return a timezone-aware UTC datetime so SQLite and PostgreSQL compare identically."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _parse_datetime(raw: str, field_name: str) -> datetime:
    try:
        ts = pd.to_datetime(raw, utc=True)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"Invalid {field_name} date/time: '{raw}'") from exc
    if pd.isna(ts):
        raise ValueError(f"Invalid {field_name} date/time: '{raw}'")
    return ts.to_pydatetime()


def _clean_text(value: Any) -> str:
    return str(value).strip()


def _add_error(summary: UploadSummary, row_num: int, ticket_id: str | None, reason: str) -> None:
    summary.skipped_invalid += 1
    if len(summary.errors) < MAX_ERROR_SAMPLES:
        summary.errors.append({"row": row_num, "ticket_id": ticket_id or None, "reason": reason})
    else:
        summary.errors_truncated = True


def _load_dataframe(content: bytes) -> tuple[pd.DataFrame, set[str]]:
    if not content:
        raise CSVValidationError("The uploaded file is empty.")

    try:
        # utf-8-sig strips the BOM character that Excel often adds to UTF-8 CSVs.
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise CSVValidationError("The file must be a valid UTF-8 encoded CSV.") from exc

    try:
        df = pd.read_csv(io.StringIO(text), dtype=str, keep_default_na=False)
    except pd.errors.EmptyDataError as exc:
        raise CSVValidationError("The uploaded CSV contains no headers or data.") from exc
    except pd.errors.ParserError as exc:
        raise CSVValidationError(f"Could not parse CSV: {exc}") from exc

    raw_headers = [str(col).strip().lower() for col in df.columns]
    if len(raw_headers) != len(set(raw_headers)):
        seen: set[str] = set()
        dupes: list[str] = []
        for col in raw_headers:
            if col in seen and col not in dupes:
                dupes.append(col)
            seen.add(col)
        raise CSVValidationError(f"Duplicate column header(s) found: {', '.join(dupes)}.")

    df.columns = raw_headers

    missing = [col for col in REQUIRED_COLUMNS if col not in df.columns]
    if missing:
        raise CSVValidationError(
            f"Missing required column(s): {', '.join(missing)}. "
            f"Required columns are: {', '.join(REQUIRED_COLUMNS)}."
        )

    present_optional = {col for col in OPTIONAL_COLUMNS if col in df.columns}
    return df, present_optional


def ingest_tickets_csv(content: bytes, db: Session) -> UploadSummary:
    """Validate and upsert tickets from CSV bytes into the database.

    Rules:
    - Missing required columns reject the whole upload with CSVValidationError.
    - Invalid rows are skipped and recorded in summary.errors.
    - Duplicate ticket_ids inside the same file keep the last valid row.
    - Existing ticket_ids in the DB are updated with newly uploaded values.
      Optional columns omitted from the CSV header preserve existing DB values.
    """
    df, present_optional = _load_dataframe(content)
    summary = UploadSummary(total_rows=len(df))

    # Deduplicate within the file by ticket_id; later valid rows win.
    cleaned_by_id: dict[str, dict[str, Any]] = {}

    for idx, row in enumerate(df.to_dict(orient="records")):
        row_num = idx + 2  # 1-based including header row
        ticket_id = _clean_text(row.get("ticket_id", ""))
        subject = _clean_text(row.get("subject", ""))
        description = _clean_text(row.get("description", ""))
        created_raw = _clean_text(row.get("created_at", ""))

        if not ticket_id:
            _add_error(summary, row_num, None, "ticket_id is required.")
            continue
        if len(ticket_id) > MAX_TICKET_ID_LEN:
            _add_error(
                summary,
                row_num,
                ticket_id[:32],
                f"ticket_id exceeds maximum length of {MAX_TICKET_ID_LEN} characters.",
            )
            continue
        if not subject:
            _add_error(summary, row_num, ticket_id, "subject is required.")
            continue
        if not description:
            _add_error(summary, row_num, ticket_id, "description is required.")
            continue
        if not created_raw:
            _add_error(summary, row_num, ticket_id, "created_at is required.")
            continue

        try:
            created_at = _parse_datetime(created_raw, "created_at")
        except ValueError as exc:
            _add_error(summary, row_num, ticket_id, str(exc))
            continue

        resolved_at: datetime | None = None
        if "resolved_at" in present_optional:
            resolved_raw = _clean_text(row.get("resolved_at", ""))
            if resolved_raw:
                try:
                    resolved_at = _parse_datetime(resolved_raw, "resolved_at")
                except ValueError as exc:
                    _add_error(summary, row_num, ticket_id, str(exc))
                    continue
                if resolved_at < created_at:
                    _add_error(
                        summary,
                        row_num,
                        ticket_id,
                        "resolved_at cannot be earlier than created_at.",
                    )
                    continue

        category: str | None = None
        if "category" in present_optional:
            category_raw = _clean_text(row.get("category", ""))
            if len(category_raw) > MAX_CATEGORY_LEN:
                _add_error(
                    summary,
                    row_num,
                    ticket_id,
                    f"category exceeds maximum length of {MAX_CATEGORY_LEN} characters.",
                )
                continue
            category = category_raw or None

        priority: str | None = None
        if "priority" in present_optional:
            priority_raw = _clean_text(row.get("priority", ""))
            if len(priority_raw) > MAX_PRIORITY_LEN:
                _add_error(
                    summary,
                    row_num,
                    ticket_id,
                    f"priority exceeds maximum length of {MAX_PRIORITY_LEN} characters.",
                )
                continue
            priority = priority_raw or None

        if ticket_id in cleaned_by_id:
            summary.skipped_duplicate_in_file += 1

        record: dict[str, Any] = {
            "_row_num": row_num,
            "ticket_id": ticket_id,
            "created_at": created_at,
            "subject": subject,
            "description": description,
        }
        if "resolved_at" in present_optional:
            record["resolved_at"] = resolved_at
        if "category" in present_optional:
            record["category"] = category
        if "priority" in present_optional:
            record["priority"] = priority

        cleaned_by_id[ticket_id] = record

    if not cleaned_by_id:
        return summary

    # Fetch existing tickets in chunks to support large CSV uploads cleanly.
    ticket_ids = list(cleaned_by_id.keys())
    existing_by_id: dict[str, Ticket] = {}
    for start in range(0, len(ticket_ids), LOOKUP_CHUNK_SIZE):
        chunk = ticket_ids[start : start + LOOKUP_CHUNK_SIZE]
        rows = db.scalars(select(Ticket).where(Ticket.ticket_id.in_(chunk))).all()
        for ticket in rows:
            existing_by_id[ticket.ticket_id] = ticket

    now = utc_now()
    for ticket_id, record in cleaned_by_id.items():
        existing = existing_by_id.get(ticket_id)
        if existing is None:
            db.add(
                Ticket(
                    ticket_id=ticket_id,
                    created_at=record["created_at"],
                    subject=record["subject"],
                    description=record["description"],
                    resolved_at=record.get("resolved_at"),
                    category=record.get("category"),
                    priority=record.get("priority"),
                    ingested_at=now,
                    updated_at=now,
                )
            )
            summary.inserted += 1
            continue

        # If an optional column was omitted from the CSV, keep the DB value
        # and make sure resolved_at isn't earlier than the new created_at.
        effective_resolved_at = (
            record["resolved_at"]
            if "resolved_at" in present_optional
            else _normalize_utc(existing.resolved_at)
        )
        if (
            effective_resolved_at is not None
            and effective_resolved_at < _normalize_utc(record["created_at"])
        ):
            _add_error(
                summary,
                record["_row_num"],
                ticket_id,
                "Updated created_at cannot be later than existing resolved_at.",
            )
            continue

        changed = False
        if _normalize_utc(existing.created_at) != _normalize_utc(record["created_at"]):
            existing.created_at = record["created_at"]
            changed = True
        if existing.subject != record["subject"]:
            existing.subject = record["subject"]
            changed = True
        if existing.description != record["description"]:
            existing.description = record["description"]
            changed = True
        if "resolved_at" in present_optional and (
            _normalize_utc(existing.resolved_at) != _normalize_utc(record["resolved_at"])
        ):
            existing.resolved_at = record["resolved_at"]
            changed = True
        if "category" in present_optional and existing.category != record["category"]:
            existing.category = record["category"]
            changed = True
        if "priority" in present_optional and existing.priority != record["priority"]:
            existing.priority = record["priority"]
            changed = True

        if changed:
            existing.updated_at = now
            summary.updated += 1
        else:
            summary.unchanged += 1

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise CSVValidationError(
            "A database conflict occurred while saving tickets. Please retry the upload."
        ) from exc

    return summary
