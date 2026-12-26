"""Tests for Feature 1: CSV ticket ingestion and API endpoints."""

from collections.abc import Generator
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base, get_db
from app.main import app


@pytest.fixture()
def db_session() -> Generator[Session, None, None]:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSession = sessionmaker(bind=engine, autocommit=False, autoflush=False, class_=Session)
    Base.metadata.create_all(bind=engine)
    session = TestingSession()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


@pytest.fixture()
def client(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> Generator[TestClient, None, None]:
    def override_get_db() -> Generator[Session, None, None]:
        yield db_session

    monkeypatch.setattr("app.main.init_db", lambda: None)
    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def _upload(client: TestClient, csv_text: str | bytes, filename: str = "tickets.csv"):
    data = csv_text.encode("utf-8") if isinstance(csv_text, str) else csv_text
    return client.post(
        "/api/tickets/upload",
        files={"file": (filename, BytesIO(data), "text/csv")},
    )


def test_health(client: TestClient):
    res = client.get("/health")
    assert res.status_code == 200
    assert res.json() == {"status": "ok"}


def test_upload_valid_csv_with_optional_columns(client: TestClient):
    csv_data = (
        "ticket_id,created_at,resolved_at,category,priority,subject,description\n"
        "T-1,2026-11-01T10:00:00Z,2026-11-01T12:00:00Z,Billing,High,Refund,Charged twice\n"
        "T-2,2026-11-02T10:00:00Z,,,Low,Question,How do I invite a user?\n"
    )
    res = _upload(client, csv_data)
    assert res.status_code == 200
    assert res.json() == {
        "total_rows": 2,
        "inserted": 2,
        "updated": 0,
        "unchanged": 0,
        "skipped_invalid": 0,
        "skipped_duplicate_in_file": 0,
        "errors": [],
        "errors_truncated": False,
    }

    listing = client.get("/api/tickets").json()
    assert listing["total"] == 2
    assert len(listing["tickets"]) == 2


def test_upload_without_optional_columns(client: TestClient):
    csv_data = (
        "Ticket_ID,Created_At,Subject,Description\n"
        "T-10,2026-11-01 09:00:00,Login issue,Cannot sign in\n"
    )
    res = _upload(client, csv_data)
    assert res.status_code == 200
    body = res.json()
    assert body["inserted"] == 1
    assert body["updated"] == 0

    ticket = client.get("/api/tickets").json()["tickets"][0]
    assert ticket["ticket_id"] == "T-10"
    assert ticket["resolved_at"] is None
    assert ticket["category"] is None
    assert ticket["priority"] is None


def test_reject_missing_required_columns(client: TestClient):
    csv_data = "ticket_id,subject\nT-1,Hello\n"
    res = _upload(client, csv_data)
    assert res.status_code == 400
    detail = res.json()["detail"]
    assert "created_at" in detail
    assert "description" in detail


def test_reject_oversized_file(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("app.main.MAX_UPLOAD_BYTES", 100)
    big_csv = "ticket_id,created_at,subject,description\n" + ("T-1,2026-11-01,Hi,Desc\n" * 10)
    res = _upload(client, big_csv)
    assert res.status_code == 413
    assert "MB" in res.json()["detail"]


def test_reject_non_csv_and_bad_encoding(client: TestClient):
    res = _upload(client, "hello", filename="notes.txt")
    assert res.status_code == 400
    assert ".csv" in res.json()["detail"]

    res_bad_utf8 = _upload(client, b"\xff\xfe\x00\x00", filename="bad.csv")
    assert res_bad_utf8.status_code == 400
    assert "UTF-8" in res_bad_utf8.json()["detail"]


def test_skip_invalid_rows_and_report_counts(client: TestClient):
    csv_data = (
        "ticket_id,created_at,resolved_at,subject,description\n"
        "T-1,2026-11-01T10:00:00Z,2026-11-01T11:00:00Z,Valid,Looks good\n"
        ",2026-11-01T10:00:00Z,,No ID,Missing ticket_id\n"
        "T-2,not-a-date,,Bad date,Cannot parse\n"
        "T-3,2026-11-02T10:00:00Z,2026-11-01T10:00:00Z,Time travel,Resolved before created\n"
        "T-4,2026-11-02T10:00:00Z,,   ,Blank subject\n"
    )
    res = _upload(client, csv_data)
    assert res.status_code == 200
    body = res.json()
    assert body["total_rows"] == 5
    assert body["inserted"] == 1
    assert body["skipped_invalid"] == 4
    assert len(body["errors"]) == 4


def test_duplicate_ticket_id_in_same_file_keeps_last_valid(client: TestClient):
    csv_data = (
        "ticket_id,created_at,subject,description\n"
        "T-DUP,2026-11-01T10:00:00Z,First subject,First description\n"
        "T-DUP,2026-11-01T10:00:00Z,Updated subject,Updated description\n"
    )
    res = _upload(client, csv_data)
    assert res.status_code == 200
    body = res.json()
    assert body["total_rows"] == 2
    assert body["inserted"] == 1
    assert body["skipped_duplicate_in_file"] == 1

    listing = client.get("/api/tickets").json()
    assert listing["total"] == 1
    assert listing["tickets"][0]["subject"] == "Updated subject"


def test_reupload_same_file_creates_no_duplicates(client: TestClient):
    csv_data = (
        "ticket_id,created_at,resolved_at,category,priority,subject,description\n"
        "T-1,2026-11-01T10:00:00Z,2026-11-01T12:00:00Z,Billing,High,Refund,Charged twice\n"
        "T-2,2026-11-02T10:00:00Z,,Support,Low,Help,Need docs\n"
    )
    first = _upload(client, csv_data).json()
    second = _upload(client, csv_data).json()

    assert first["inserted"] == 2
    assert first["updated"] == 0
    assert first["unchanged"] == 0

    assert second["inserted"] == 0
    assert second["updated"] == 0
    assert second["unchanged"] == 2
    assert client.get("/api/tickets").json()["total"] == 2


def test_reupload_with_new_resolved_at_updates_ticket(client: TestClient):
    initial_csv = (
        "ticket_id,created_at,resolved_at,category,priority,subject,description\n"
        "T-100,2026-11-01T09:00:00Z,,Technical,High,Timeout,API times out\n"
        "T-101,2026-11-01T10:00:00Z,,Billing,Low,Invoice,Send copy\n"
    )
    first = _upload(client, initial_csv).json()
    assert first["inserted"] == 2
    assert first["updated"] == 0

    updated_csv = (
        "ticket_id,created_at,resolved_at,category,priority,subject,description\n"
        "T-100,2026-11-01T09:00:00Z,2026-11-02T15:30:00Z,Technical,High,Timeout,API times out\n"
        "T-101,2026-11-01T10:00:00Z,,Billing,Low,Invoice,Send copy\n"
        "T-102,2026-11-03T08:00:00Z,,Access,Medium,2FA,Lost phone\n"
    )
    second = _upload(client, updated_csv).json()
    assert second["total_rows"] == 3
    assert second["inserted"] == 1
    assert second["updated"] == 1
    assert second["unchanged"] == 1

    listing = client.get("/api/tickets").json()
    assert listing["total"] == 3
    by_id = {t["ticket_id"]: t for t in listing["tickets"]}
    assert by_id["T-100"]["resolved_at"].startswith("2026-11-02T15:30:00")
    assert by_id["T-101"]["resolved_at"] is None


def test_reupload_without_optional_column_preserves_existing_values(client: TestClient):
    initial_csv = (
        "ticket_id,created_at,resolved_at,category,priority,subject,description\n"
        "T-200,2026-11-01T09:00:00Z,2026-11-01T14:00:00Z,Billing,High,Refund,Initial\n"
    )
    assert _upload(client, initial_csv).json()["inserted"] == 1

    minimal_update_csv = (
        "ticket_id,created_at,subject,description\n"
        "T-200,2026-11-01T09:00:00Z,Refund,Updated description\n"
    )
    res = _upload(client, minimal_update_csv).json()
    assert res["inserted"] == 0
    assert res["updated"] == 1

    ticket = client.get("/api/tickets").json()["tickets"][0]
    assert ticket["description"] == "Updated description"
    assert ticket["resolved_at"].startswith("2026-11-01T14:00:00")
    assert ticket["category"] == "Billing"
    assert ticket["priority"] == "High"


def test_reupload_cannot_move_created_at_after_existing_resolved_at(client: TestClient):
    initial_csv = (
        "ticket_id,created_at,resolved_at,subject,description\n"
        "T-300,2026-11-01T09:00:00Z,2026-11-01T14:00:00Z,Bug,Broken link\n"
    )
    assert _upload(client, initial_csv).json()["inserted"] == 1

    bad_update = (
        "ticket_id,created_at,subject,description\n"
        "T-300,2026-11-02T09:00:00Z,Bug,Broken link\n"
    )
    res = _upload(client, bad_update).json()
    assert res["updated"] == 0
    assert res["skipped_invalid"] == 1
    assert res["errors"][0]["row"] == 2
