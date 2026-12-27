"""What the page shows of a suggestion that an assistant left on a waiting document."""

import json
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from invoice_intake.api import create_app
from invoice_intake.csv_reader import ColumnMap
from invoice_intake.model import MAY_ACCEPT, reason
from invoice_intake.review import may_show
from invoice_intake.store import Connection, Store
from tests.conftest import TEST_URL
from tests.test_intake import COLUMN_MAP, COLUMNS, HEADER, row

OLD = "01/06/2025"  # the API uses today's real date
WITH_BANK = ColumnMap({**COLUMNS, "bank_account": "IBAN"}, "dmy", ".", ",", "utf-8")
BANK_HEADER = HEADER.replace("\n", ",IBAN\n")


@pytest.fixture
def ready(conn: Connection) -> Connection:
    store = Store(conn)
    store.save_carrier("acme", "Acme", None, COLUMN_MAP)
    store.save_carrier("banker", "Banker", "NL01", WITH_BANK)
    for number in range(1, 6):
        store.save_shipment(f"A{number}", "acme", Decimal("100.00"), "EUR")
        store.save_shipment(f"B{number}", "banker", Decimal("100.00"), "EUR")
    return conn


@pytest.fixture
def client(ready: Connection) -> Iterator[TestClient]:
    with TestClient(create_app(TEST_URL), base_url="http://127.0.0.1") as client:
        yield client


def send(client: TestClient, text: str, carrier: str = "acme") -> list[int]:
    """Send a file and return its document ids."""
    params = {"carrier": carrier, "name": "a.csv"}
    answer = client.post("/api/files", params=params, content=text.encode())
    return [document["id"] for document in answer.json()["documents"]]


def send_stopped(client: TestClient) -> int:
    """One that waits only because of its price, so a person may accept it."""
    [document_id] = send(client, HEADER + row("INV-1", "A1", OLD, "120.00"))
    return document_id


def suggest(conn: Connection, document_id: int, action: str, why: str = "Agreed.") -> None:
    conn.execute(
        """INSERT INTO assistant.suggestions (document_id, action, why, person_id, person_name)
           VALUES (%s, %s, %s, 'person-1', 'Dana')""",
        (document_id, action, why),
    )


def shown(client: TestClient, document_id: int) -> dict[str, Any] | None:
    """The suggestion on the document, after checking that the list promises the same."""
    document = client.get(f"/api/documents/{document_id}").json()
    suggestion: dict[str, Any] | None = document["suggestion"]
    marks = {
        document["id"]: document["has_suggestion"]
        for document in client.get("/api/documents").json()["documents"]
    }
    assert marks.get(document_id, False) is (suggestion is not None)
    return suggestion


def test_a_document_without_a_suggestion(client: TestClient) -> None:
    assert shown(client, send_stopped(client)) is None


@pytest.mark.parametrize("action", ["accept", "reject"])
def test_a_suggestion_shows_with_its_document(
    client: TestClient, ready: Connection, action: str
) -> None:
    document_id = send_stopped(client)
    suggest(ready, document_id, action, "Agreed <b>by phone</b>.")
    suggestion = shown(client, document_id)
    assert suggestion is not None
    assert suggestion.pop("at").endswith("Z")
    assert suggestion == {"action": action, "why": "Agreed <b>by phone</b>.", "by": "Dana"}


def test_only_the_marked_document_has_it(client: TestClient, ready: Connection) -> None:
    first, second = send(
        client, HEADER + row("INV-1", "A1", OLD, "120.00") + row("INV-2", "A2", OLD, "120.00")
    )
    suggest(ready, second, "accept")
    assert shown(client, first) is None
    assert shown(client, second) is not None


def test_the_newest_one_wins(client: TestClient, ready: Connection) -> None:
    document_id = send_stopped(client)
    suggest(ready, document_id, "accept", "First.")
    suggest(ready, document_id, "reject", "Second.")
    suggestion = shown(client, document_id)
    assert suggestion is not None
    assert (suggestion["action"], suggestion["why"]) == ("reject", "Second.")


def test_of_two_at_the_same_moment_the_higher_id_wins(
    client: TestClient, ready: Connection
) -> None:
    document_id = send_stopped(client)
    with ready.transaction():  # now() stands still in a transaction
        suggest(ready, document_id, "accept", "First.")
        suggest(ready, document_id, "reject", "Second.")
    times = ready.execute("SELECT count(DISTINCT suggested_at) FROM assistant.suggestions")
    assert times.fetchall() == [(1,)]
    suggestion = shown(client, document_id)
    assert suggestion is not None
    assert suggestion["why"] == "Second."


# Korean letters, a braille sign and marks that are drawn as nothing at all. The last two turn the
# text after them around, so a person would read something else.
@pytest.mark.parametrize(
    "why",
    [
        "\u200b\u2060",
        "\u202e \u00a0",
        "\u3164\uffa0\u115f\u1160",
        "\u2800",
        "\ufe0f\u034f",
        "Fine \u202etcejer",
        "\u2067No",
    ],
)
def test_a_reason_nobody_can_read_shows_nothing(
    client: TestClient, ready: Connection, why: str
) -> None:
    document_id = send_stopped(client)
    suggest(ready, document_id, "reject", "First.")
    suggest(ready, document_id, "reject", why)
    assert shown(client, document_id) is None


def test_a_suggestion_that_is_not_finished_does_not_hold_up_a_person(
    client: TestClient, ready: Connection
) -> None:
    """The login of the assistant could otherwise freeze every decision by never saving one."""
    document_id = send_stopped(client)
    with psycopg.connect(TEST_URL) as other, ready.transaction():
        suggest(other, document_id, "reject")
        ready.execute("SET LOCAL lock_timeout = '1s'")
        Store(ready).lock_document(document_id)
        other.rollback()


def test_two_people_still_wait_for_each_other(client: TestClient, ready: Connection) -> None:
    document_id = send_stopped(client)
    with psycopg.connect(TEST_URL) as other, ready.transaction():
        Store(ready).lock_document(document_id)
        other.execute("SET LOCAL lock_timeout = '200ms'")
        with pytest.raises(psycopg.errors.LockNotAvailable):
            Store(other).lock_document(document_id)
        other.rollback()


def test_an_older_one_does_not_come_back_when_the_newest_is_held_back(
    client: TestClient, ready: Connection
) -> None:
    [document_id] = send(client, HEADER + f"INV-1,{OLD},EUR,A1,100.00,100.00,0.00,7.00\n")
    suggest(ready, document_id, "reject")
    suggest(ready, document_id, "accept")
    assert shown(client, document_id) is None


def test_a_decided_document_has_none(client: TestClient, ready: Connection) -> None:
    document_id = send_stopped(client)
    suggest(ready, document_id, "reject")
    answer = client.post(f"/api/documents/{document_id}/reject", json={"note": "Not ours"})
    assert answer.json()["suggestion"] is None
    assert shown(client, document_id) is None


def test_a_loaded_document_has_none(client: TestClient, ready: Connection) -> None:
    [document_id] = send(client, HEADER + row("INV-1", "A1", OLD))
    suggest(ready, document_id, "reject")
    assert shown(client, document_id) is None


def test_it_does_not_follow_a_file_that_is_read_again(
    client: TestClient, ready: Connection
) -> None:
    sent = client.post(
        "/api/files",
        params={"carrier": "nobody", "name": "a.csv"},
        content=(HEADER + row("INV-1", "A1", OLD, "120.00")).encode(),
    ).json()
    old = sent["documents"][0]["id"]
    suggest(ready, old, "reject")
    assert shown(client, old) is not None
    body = {"attempt": 1, "carrier_id": "acme", "map": None}
    again = client.post(f"/api/files/{sent['file_id']}/read-again", json=body).json()
    new = again["documents"][0]["id"]
    assert shown(client, old) is None
    assert shown(client, new) is None


# When an accept is held back


def send_with_bank(client: TestClient, account: str) -> int:
    text = BANK_HEADER + row("INV-1", "B1", OLD, "120.00").replace("\n", f",{account}\n")
    [document_id] = send(client, text, "banker")
    return document_id


def codes_now(client: TestClient, document_id: int) -> set[str]:
    reasons = client.get(f"/api/documents/{document_id}").json()["reasons"]
    return {item["code"] for item in reasons}


def test_no_accept_for_changed_bank_details(client: TestClient, ready: Connection) -> None:
    document_id = send_with_bank(client, "XX99")
    assert "bank_changed" in codes_now(client, document_id)
    suggest(ready, document_id, "accept")
    assert shown(client, document_id) is None
    suggest(ready, document_id, "reject")
    assert shown(client, document_id) is not None


def test_no_accept_when_a_bank_reason_appeared_since(client: TestClient, ready: Connection) -> None:
    document_id = send_with_bank(client, "NL01")
    suggest(ready, document_id, "accept")
    assert shown(client, document_id) is not None
    ready.execute("UPDATE carriers SET bank_account = 'NL02' WHERE id = 'banker'")
    assert "bank_changed" in codes_now(client, document_id)
    assert shown(client, document_id) is None


def test_no_accept_for_what_has_to_be_corrected(client: TestClient, ready: Connection) -> None:
    [document_id] = send(client, HEADER + f"INV-1,{OLD},EUR,A1,100.00,100.00,0.00,7.00\n")
    suggest(ready, document_id, "accept")
    assert shown(client, document_id) is None


def test_no_accept_when_the_original_no_longer_reads_the_same(
    client: TestClient, ready: Connection
) -> None:
    document_id = send_stopped(client)
    suggest(ready, document_id, "accept")
    ready.execute("""UPDATE documents SET was_read = was_read || '{"number": "INV-7"}'""")
    assert shown(client, document_id) is None
    suggest(ready, document_id, "reject")
    assert shown(client, document_id) is not None


@pytest.mark.parametrize("code", MAY_ACCEPT)
def test_every_reason_is_judged(code: str) -> None:
    price, other = reason("price_differs", ""), reason(code, "")
    allowed = MAY_ACCEPT[code] and code not in {"bank_changed", "bank_unread"}
    assert may_show("accept", (price, other)) is allowed
    assert may_show("reject", (price, other)) is True


def test_a_check_and_a_refused_load_hold_an_accept_back_too(
    client: TestClient, ready: Connection
) -> None:
    document_id = send_with_bank(client, "NL01")
    suggest(ready, document_id, "accept")
    url = f"/api/documents/{document_id}"

    def answers(corrections: dict[str, str]) -> list[Any]:
        checked = client.post(f"{url}/check", json={"corrections": corrections}).json()
        body = {"corrections": corrections, "accepted": [], "note": ""}
        refused = client.post(f"{url}/load", json=body).json()
        assert refused["saved"] is False
        return [checked["suggestion"], refused["suggestion"]]

    now = shown(client, document_id)
    assert now is not None
    assert answers({}) == [now, now]
    assert answers({"bank_account": "XX99"}) == [None, None]
    assert answers({"total": "7.00"}) == [None, None]
    ready.execute("UPDATE carriers SET bank_account = 'NL02' WHERE id = 'banker'")
    assert answers({}) == [None, None]
    suggest(ready, document_id, "reject")
    assert all(answers({}))


# The list


def test_the_list_reads_a_file_once_however_many_suggestions_it_has(
    client: TestClient, ready: Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = "".join(row(f"INV-{n}", f"A{n}", OLD, "120.00") for n in range(1, 6))
    for document_id in send(client, HEADER + rows):
        suggest(ready, document_id, "accept")
    opened: list[int] = []
    file = Store.file

    def counted(self: Store, file_id: int) -> Any:
        opened.append(file_id)
        return file(self, file_id)

    monkeypatch.setattr(Store, "file", counted)
    listed = client.get("/api/documents").json()["documents"]
    assert [document["has_suggestion"] for document in listed] == [True] * 5
    assert len(opened) == 1


@pytest.mark.parametrize("action", [None, "reject"])
def test_the_list_opens_a_file_only_for_an_accept(
    client: TestClient, ready: Connection, monkeypatch: pytest.MonkeyPatch, action: str | None
) -> None:
    document_id = send_stopped(client)
    if action:
        suggest(ready, document_id, action)

    def fail(self: Store, file_id: int) -> None:
        raise AssertionError("opened a file")

    monkeypatch.setattr(Store, "file", fail)
    [listed] = client.get("/api/documents").json()["documents"]
    assert listed["has_suggestion"] is (action is not None)


def test_the_list_says_nothing_more_about_it(client: TestClient, ready: Connection) -> None:
    suggest(ready, send_stopped(client), "reject", "Only on the document.")
    listed = json.dumps(client.get("/api/documents").json())
    assert "Only on the document." not in listed
    assert "Dana" not in listed


def test_a_suggestion_changes_nothing_else(client: TestClient, ready: Connection) -> None:
    document_id = send_stopped(client)
    before = client.get(f"/api/documents/{document_id}").json()
    suggest(ready, document_id, "accept")
    after = client.get(f"/api/documents/{document_id}").json()
    assert before | {"suggestion": None} == after | {"suggestion": None}
    body = {"corrections": {}, "accepted": [], "note": ""}
    assert client.post(f"/api/documents/{document_id}/load", json=body).json()["saved"] is False


def test_tables_that_are_out_of_date_say_so(client: TestClient, ready: Connection) -> None:
    ready.execute("DROP SCHEMA assistant CASCADE")
    answer = client.get("/api/documents")
    assert answer.status_code == 503
    assert "Run setup-demo first" in answer.json()["error"]
