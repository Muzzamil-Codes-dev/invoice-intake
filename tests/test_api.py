import json
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from invoice_intake.api import LARGEST_FILE, create_app
from invoice_intake.store import Connection, Store
from tests.conftest import TEST_URL
from tests.test_intake import COLUMN_MAP, COLUMNS, HEADER, count, row

OLD = "01/06/2025"  # the API uses today's real date


@pytest.fixture
def ready(conn: Connection) -> Connection:
    store = Store(conn)
    store.save_carrier("acme", "Acme", "NL01", COLUMN_MAP)
    store.save_carrier("new", "New", None, None)
    for number in range(1, 6):
        store.save_shipment(f"A{number}", "acme", Decimal("100.00"), "EUR")
        store.save_shipment(f"N{number}", "new", Decimal("100.00"), "EUR")
    return conn


@pytest.fixture
def client(ready: Connection) -> Iterator[TestClient]:
    app = create_app(TEST_URL)
    with TestClient(app, base_url="http://127.0.0.1", raise_server_exceptions=False) as client:
        yield client


def send(client: TestClient, text: str, carrier: str = "acme") -> dict[str, Any]:
    response = client.post(
        "/api/files", params={"carrier": carrier, "name": "a.csv"}, content=text.encode()
    )
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


def send_stopped(client: TestClient) -> int:
    result = send(client, HEADER + row("INV-1", "A1", OLD, "120.00"))
    document_id: int = result["documents"][0]["id"]
    return document_id


def test_carriers(client: TestClient) -> None:
    acme, new = client.get("/api/carriers").json()["carriers"]
    assert (acme["id"], acme["name"]) == ("acme", "Acme")
    assert len(acme["layout_id"]) == 32
    assert new == {"id": "new", "name": "New", "layout_id": None}


def test_sending_a_file(client: TestClient) -> None:
    result = send(client, HEADER + row("INV-1", "A1", OLD) + row("INV-2", "A2", OLD, "120.00"))
    first, second = result["documents"]
    assert (first["number"], first["outcome"], first["reasons"]) == ("INV-1", "loaded", [])
    assert second["outcome"] == "needs_person"
    reason = second["reasons"][0]
    assert set(reason) == {"code", "message", "field", "may_accept"}
    assert reason["field"] == "line 1 amount"


def test_the_list_and_one_document(client: TestClient) -> None:
    document_id = send_stopped(client)
    [listed] = client.get("/api/documents").json()["documents"]
    assert listed["id"] == document_id
    assert listed["carrier"] == {"id": "acme", "name": "Acme"}
    assert (listed["number"], listed["total"], listed["currency"]) == ("INV-1", "120.00", "EUR")
    assert listed["received_at"].endswith("Z")

    document = client.get(f"/api/documents/{document_id}").json()
    assert set(document) == {
        "id", "outcome", "duplicate", "file", "carrier", "line_count", "values", "header",
        "rows", "sources", "reasons", "earlier", "needs_layout", "decisions", "suggestion",
    }  # fmt: skip
    assert document["rows"][0]["number"] == 2
    assert document["sources"]["total"] == [2, 8]
    assert document["values"]["issued_on"] == "2025-06-01"


def test_checking_then_loading(client: TestClient, ready: Connection) -> None:
    document_id = send_stopped(client)
    checked = client.post(f"/api/documents/{document_id}/check", json={"corrections": {}}).json()
    assert checked["duplicate"] is False
    accepted = [
        {key: item[key] for key in ("code", "field", "message")} for item in checked["reasons"]
    ]
    url = f"/api/documents/{document_id}/load"
    refused = client.post(url, json={"corrections": {}, "accepted": [], "note": ""}).json()
    assert refused["saved"] is False and refused["reasons"]
    body = {"corrections": {}, "accepted": accepted, "note": "Agreed"}
    loaded = client.post(url, json=body).json()
    assert loaded["saved"] is True
    assert loaded["document"]["outcome"] == "loaded"
    assert loaded["document"]["decisions"][0]["decided_at"].endswith("Z")
    assert client.post(url, json=body).status_code == 409
    assert client.get("/api/documents").json() == {"documents": []}
    assert count(ready, "invoices") == 1


def test_rejecting(client: TestClient) -> None:
    url = f"/api/documents/{send_stopped(client)}/reject"
    assert client.post(url, json={"note": ""}).status_code == 422
    assert client.post(url, json={"note": "Not ours"}).json()["outcome"] == "rejected"


def test_a_new_layout(client: TestClient) -> None:
    sent = send(client, HEADER + row("INV-1", "N1", "25/06/2025"), "new")
    file_id, document_id = sent["file_id"], sent["documents"][0]["id"]
    assert client.get(f"/api/documents/{document_id}").json()["needs_layout"] is True
    layout = client.get(f"/api/files/{file_id}/layout").json()
    assert set(layout) == {
        "attempt", "carrier_id", "has_layout", "header", "sample_rows", "map", "unsure",
    }  # fmt: skip
    chosen = {
        "columns": COLUMNS,
        "date_order": "dmy",
        "decimal_mark": ".",
        "delimiter": ",",
        "encoding": "utf-8",
    }
    preview = client.post(f"/api/files/{file_id}/layout/preview", json={"map": chosen}).json()
    assert preview["count"] == 1
    assert preview["documents"][0]["values"]["number"] == "INV-1"
    assert preview["documents"][0]["problems"] == []
    body = {"attempt": 1, "carrier_id": "new", "map": chosen}
    unsaid = client.post(f"/api/files/{file_id}/read-again", json=body)
    assert (unsaid.status_code, "bank details" in unsaid.json()["error"]) == (422, True)
    body |= {"replaces": None, "no_bank_details": True}
    again = client.post(f"/api/files/{file_id}/read-again", json=body)
    assert again.json()["documents"][0]["outcome"] == "loaded"
    assert client.post(f"/api/files/{file_id}/read-again", json=body).status_code == 409
    chosen["delimiter"] = "x"
    assert client.post(f"/api/files/{file_id}/layout/preview", json={"map": chosen}).is_error


def test_progress_adds_up(client: TestClient) -> None:
    send(client, HEADER + row("INV-1", "A1", OLD) + row("INV-2", "A2", OLD, "120.00"))
    send(client, "")
    send(client, HEADER, "nobody")
    progress = client.get("/api/progress").json()
    assert (progress["files"], progress["documents"]) == (3, 4)
    assert progress["outcomes"] == {
        "loaded": 1, "needs_person": 2, "duplicate": 0, "rejected": 1,
    }  # fmt: skip
    by_carrier = sum(
        carrier[outcome] for carrier in progress["carriers"] for outcome in progress["outcomes"]
    )
    assert by_carrier == 4
    assert {"id": "nobody", "name": None}.items() <= progress["carriers"][-1].items()
    top = {item["code"]: item for item in progress["reasons"]}
    assert set(top) == {"price_differs", "carrier_unknown"}
    assert top["price_differs"]["carrier"] == {"id": "acme", "name": "Acme"}
    assert (top["price_differs"]["count"], top["price_differs"]["carrier_count"]) == (1, 1)


def test_the_original_comes_back_byte_for_byte_as_a_download(client: TestClient) -> None:
    data = b"\x00<script>\xff"
    response = client.post(
        "/api/files", params={"carrier": "acme", "name": 'x"\r\n é.csv'}, content=data
    )
    original = client.get(f"/api/files/{response.json()['file_id']}/original")
    assert original.content == data
    assert original.headers["content-disposition"].startswith("attachment")
    assert original.headers["x-content-type-options"] == "nosniff"


def test_a_file_that_is_too_big_is_never_stored(client: TestClient, ready: Connection) -> None:
    params = {"carrier": "acme", "name": "big.csv"}
    assert client.post("/api/files", params=params, content=b"x" * LARGEST_FILE).is_success
    too_big = client.post("/api/files", params=params, content=b"x" * (LARGEST_FILE + 1))
    assert too_big.status_code == 413
    assert "5 MB" in too_big.json()["error"]
    assert count(ready, "files") == 1


@pytest.mark.parametrize(
    ("method", "path", "body", "status"),
    [
        ("GET", "/api/documents/99", None, 404),
        ("GET", "/api/files/99/original", None, 404),
        ("GET", "/api/files/99/layout", None, 404),
        ("GET", "/api/nothing", None, 404),
        ("GET", "/api/documents/99999999999999999999", None, 422),
        ("POST", "/api/documents/1/reject", {"note": "x", "extra": 1}, 422),
        ("POST", "/api/documents/1/reject", {"note": "\x00"}, 422),
        ("POST", "/api/documents/1/reject", {"note": "\ud800"}, 422),
        ("POST", "/api/documents/1/check", {"corrections": {"nothing": "1"}}, 422),
    ],
)
def test_errors_are_one_plain_sentence(
    client: TestClient, method: str, path: str, body: dict[str, Any] | None, status: int
) -> None:
    send_stopped(client)
    content = None if body is None else json.dumps(body)
    response = client.request(
        method, path, content=content, headers={"content-type": "application/json"}
    )
    assert response.status_code == status
    assert list(response.json()) == ["error"]
    assert response.json()["error"].endswith(".")


def test_only_this_computer_and_this_page(client: TestClient, ready: Connection) -> None:
    assert client.get("/api/carriers", headers={"host": "evil.example"}).status_code == 403
    params = {"carrier": "acme", "name": "a.csv"}
    for origin in ("https://evil.example", "null", "http://127.0.0.1:9"):
        response = client.post(
            "/api/files", params=params, content=b"x", headers={"origin": origin}
        )
        assert response.status_code == 403
    assert count(ready, "files") == 0
    own = client.post(
        "/api/files", params=params, content=b"x", headers={"origin": "http://127.0.0.1"}
    )
    assert own.status_code == 200


def test_a_database_error_says_nothing_about_the_invoice(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fail(self: Store) -> None:
        raise psycopg.errors.DataException("GB00 SECRET")

    monkeypatch.setattr(Store, "waiting", fail)
    response = client.get("/api/documents")
    assert response.status_code == 500
    assert "SECRET" not in response.text + "".join(capsys.readouterr())


def test_no_database(ready: Connection) -> None:
    app = create_app("postgresql://127.0.0.1:1/invoice_intake")
    with TestClient(app, base_url="http://localhost") as client:
        response = client.get("/api/carriers")
    assert response.status_code == 503
    assert "Postgres" in response.json()["error"]


def test_a_body_that_is_too_large_is_refused_before_it_is_read(client: TestClient) -> None:
    document_id = send_stopped(client)
    big = b'{"corrections": {"number": "' + b"1" * LARGEST_FILE + b'"}}'
    assert client.post(f"/api/documents/{document_id}/check", content=big).status_code == 413


def test_a_host_name_that_is_no_address(client: TestClient) -> None:
    assert client.get("/api/carriers", headers={"host": "["}).status_code == 403


def test_the_page_cannot_be_framed_or_run_strange_scripts(client: TestClient) -> None:
    headers = client.get("/api/carriers").headers
    assert headers["X-Frame-Options"] == "DENY"
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert "default-src 'self'" in headers["Content-Security-Policy"]
