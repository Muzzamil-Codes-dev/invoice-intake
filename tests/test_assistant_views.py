"""What the assistant's login can see, one rule at a time.

Every question is asked by a real login that may only read the seven views.
"""

import json
import re
import secrets
import time
import unicodedata
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from typing import Any

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from evaluation.scratch_db import open_empty
from invoice_intake.csv_reader import ColumnMap
from invoice_intake.intake import load_file
from invoice_intake.model import MAY_ACCEPT
from invoice_intake.review import check_corrections, load_reviewed, look, read_again, reject
from invoice_intake.store import Connection, Store, migrate
from tests.conftest import TEST_URL
from tests.test_intake import COLUMNS

TODAY = date(2026, 6, 15)
LOGIN = "assistant_views_test"
VIEWS = (
    "carriers",
    "documents",
    "document_lines",
    "document_reasons",
    "invoices",
    "invoice_lines",
    "shipments",
)
LAYOUT = ColumnMap({**COLUMNS, "bank_account": "IBAN"}, "dmy", ".", ",", "utf-8")
HEADER = "IBAN,No,Date,Cur,Ship,Amount,Net,Tax,Total\n"
HIDDEN = "(hidden)"

ACME_BANK = "GB00 TEST 0000 0000 0001"
OTHER_BANK = "DE00 TEST 0000 0000 0002"
DEMO_ACCOUNTS = [ACME_BANK, OTHER_BANK, "TEST-ACCT-000003", "TEST 7777 7777"]

Rows = list[dict[str, Any]]


class Assistant:
    """The login, with the two settings the server gives each transaction."""

    def __init__(self, conn: psycopg.Connection[dict[str, Any]]) -> None:
        self.conn = conn

    def ask(
        self,
        query: str,
        values: tuple[Any, ...] = (),
        carriers: str | None = "*",
        prices: str | None = "yes",
    ) -> Rows:
        with self.conn.transaction():
            for name, value in (("carriers", carriers), ("prices", prices)):
                if value is not None:
                    self.conn.execute(
                        "SELECT set_config(%s, %s, true)", (f"assistant.{name}", value)
                    )
            return self.conn.execute(query.encode(), values).fetchall()

    def see(self, view: str, carriers: str | None = "*", prices: str | None = "yes") -> Rows:
        return self.ask(f"SELECT * FROM assistant.{view} ORDER BY 1, 2", (), carriers, prices)

    def document(self, document_id: int, prices: str | None = "yes") -> dict[str, Any]:
        [found] = self.ask(
            "SELECT * FROM assistant.documents WHERE id = %s", (document_id,), prices=prices
        )
        return found

    def everything(self, prices: str | None = "yes") -> dict[str, Rows]:
        return {view: self.see(view, prices=prices) for view in VIEWS}


@pytest.fixture
def assistant(conn: Connection) -> Iterator[Assistant]:
    name = sql.Identifier(LOGIN)
    password = secrets.token_hex(16)

    def remove() -> None:
        # A login belongs to the whole server, so it does not go with the database.
        if conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (LOGIN,)).fetchone():
            conn.execute(sql.SQL("DROP OWNED BY {}").format(name))
            conn.execute(sql.SQL("DROP ROLE {}").format(name))

    remove()
    conn.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(name, password))
    try:
        conn.execute(sql.SQL("GRANT USAGE ON SCHEMA assistant TO {}").format(name))
        for view in VIEWS:
            conn.execute(
                sql.SQL("GRANT SELECT ON {} TO {}").format(sql.Identifier("assistant", view), name)
            )
        url = make_conninfo(TEST_URL, user=LOGIN, password=password)
        with psycopg.connect(url, autocommit=True, row_factory=dict_row) as own:
            yield Assistant(own)
    finally:
        remove()


@pytest.fixture
def ready(conn: Connection) -> Connection:
    store = Store(conn)
    store.save_carrier("acme", "Acme", ACME_BANK, LAYOUT)
    store.save_carrier("other", "Other", OTHER_BANK, LAYOUT)
    for number in range(1, 6):
        store.save_shipment(f"A{number}", "acme", Decimal("100.00"), "EUR")
        store.save_shipment(f"O{number}", "other", Decimal("100.00"), "EUR")
    return conn


def line(
    number: str,
    shipment: str,
    bank: str = "",
    amount: str = "100.00",
    subtotal: str | None = None,
) -> str:
    net = subtotal or amount
    return f"{bank},{number},01/06/2026,EUR,{shipment},{amount},{net},0.00,{net}\n"


def send(conn: Connection, text: str, carrier: str = "acme", name: str = "june.csv") -> int:
    """Load a file with one invoice in it, and return the id of its document."""
    file = load_file(conn, (HEADER + text).encode(), name, carrier, TODAY)
    [document_id] = Store(conn).document_ids(file.file_id)
    return document_id


def accept(
    conn: Connection, document_id: int, corrections: dict[str, str] | None = None
) -> int | None:
    """Load a waiting document with every reason that is left accepted. Returns the invoice."""
    if look(conn, document_id, TODAY).document.waiting:
        typed = corrections or {}
        checked = check_corrections(conn, document_id, typed, TODAY)
        left = [
            {"code": item.code, "field": item.field or "", "message": item.message}
            for item in checked.reasons
        ]
        assert load_reviewed(conn, document_id, typed, left, "Called them", TODAY).saved
    row = conn.execute("SELECT invoice_id FROM documents WHERE id = %s", (document_id,)).fetchone()
    assert row is not None
    return None if row[0] is None else int(row[0])


def plain(text: str) -> str:
    return re.sub("[^A-Z0-9]", "", unicodedata.normalize("NFKC", text).upper())


def shows(rows: object, account: str) -> bool:
    """Whether an account, or the first half of one, is anywhere in what came back."""
    return plain(account)[:8] in plain(json.dumps(rows, default=str))


# The login


def test_the_login_reads_the_seven_views_and_nothing_else(
    ready: Connection, assistant: Assistant
) -> None:
    relations = ready.execute(
        """SELECT nspname, relname FROM pg_class JOIN pg_namespace AS schema
                                                   ON schema.oid = relnamespace
           WHERE nspname IN ('public', 'assistant') AND relkind IN ('r', 'v', 'm')"""
    ).fetchall()
    others = set(relations) - {("assistant", view) for view in VIEWS}
    assert ("assistant", "accounts_known_everywhere") in others
    assert ("assistant", "accounts_sent_by_carrier") in others
    for schema, name in others:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            assistant.ask(f"SELECT * FROM {schema}.{name}")
    for view in VIEWS:
        assistant.see(view)


def test_every_view_is_a_security_barrier(conn: Connection) -> None:
    rows = conn.execute(
        """SELECT relname FROM pg_class
           WHERE relnamespace = 'assistant'::regnamespace AND relkind = 'v'
             AND 'security_barrier=true' = ANY (reloptions)"""
    ).fetchall()
    assert {name for (name,) in rows} >= set(VIEWS)


def test_no_helper_reads_a_table_or_runs_with_the_owners_rights(conn: Connection) -> None:
    """The login may call every helper, so one that reads the accounts could be asked for them."""
    helpers = "SELECT oid FROM pg_proc WHERE pronamespace = 'assistant'::regnamespace"
    made = conn.execute(f"SELECT count(*) FROM ({helpers}) AS helpers".encode()).fetchone()
    assert made is not None and made[0] > 0
    # Helpers written as RETURN are tied to what they use, so Postgres can list it.
    bad = conn.execute(
        f"""SELECT oid::regprocedure::text FROM pg_proc
            WHERE oid IN ({helpers}) AND (prosecdef OR prosqlbody IS NULL)
            UNION ALL
            SELECT objid::regprocedure::text FROM pg_depend
            WHERE classid = 'pg_proc'::regclass AND refclassid = 'pg_class'::regclass
              AND objid IN ({helpers})""".encode()
    ).fetchall()
    assert bad == []


# Which carriers


@pytest.fixture
def two_carriers(ready: Connection) -> dict[str, int]:
    """Each carrier with one loaded and one waiting document, and one from a stranger."""
    return {
        "acme loaded": send(ready, line("A-1", "A1")),
        "acme waiting": send(ready, line("A-2", "A2", amount="120.00")),
        "other loaded": send(ready, line("O-1", "O1"), "other"),
        "other waiting": send(ready, line("O-2", "O2", amount="130.00"), "other"),
        "stranger": send(ready, line("S-1", "S1"), "nobody"),
    }


def test_nothing_set_gives_nothing(two_carriers: dict[str, int], assistant: Assistant) -> None:
    for view in VIEWS:
        assert assistant.see(view, carriers=None, prices=None) == []
        assert assistant.see(view, carriers="") == []


def test_what_one_transaction_was_given_is_gone_in_the_next(
    two_carriers: dict[str, int], assistant: Assistant
) -> None:
    for view in VIEWS:
        assert assistant.see(view, carriers="*") != []
        # The setting now exists on this connection and is an empty text, not missing.
        assert assistant.see(view, carriers=None, prices=None) == []


def test_one_carrier_gives_only_its_rows(
    two_carriers: dict[str, int], assistant: Assistant
) -> None:
    documents = [two_carriers["acme loaded"], two_carriers["acme waiting"]]

    def seen(view: str, column: str) -> list[Any]:
        return [row[column] for row in assistant.see(view, carriers='["acme"]')]

    [invoice_id] = seen("invoices", "id")
    assert seen("carriers", "id") == ["acme"]
    assert seen("documents", "id") == documents
    assert seen("documents", "carrier_id") == ["acme", "acme"]
    assert seen("document_lines", "document_id") == documents
    assert seen("document_reasons", "document_id") == [two_carriers["acme waiting"]]
    assert seen("invoices", "carrier_id") == ["acme"]
    assert seen("invoice_lines", "invoice_id") == [invoice_id]
    assert seen("shipments", "ref") == ["A1", "A2", "A3", "A4", "A5"]


def test_a_list_can_name_more_carriers(two_carriers: dict[str, int], assistant: Assistant) -> None:
    rows = assistant.see("carriers", carriers='["acme", "other"]')
    assert [row["id"] for row in rows] == ["acme", "other"]


def test_all_carriers_includes_one_we_do_not_know(
    two_carriers: dict[str, int], assistant: Assistant
) -> None:
    assert len(assistant.see("documents")) == 5
    stranger = assistant.document(two_carriers["stranger"])
    assert (stranger["carrier_id"], stranger["carrier_known"]) == ("nobody", False)
    assert assistant.document(two_carriers["acme loaded"])["carrier_known"] is True


@pytest.mark.parametrize(
    "value",
    [
        "acme", "[acme]", '"acme"', '{"acme": 1}', '[["acme"]]', "[1]", "[null]", "null", "true",
        "[]", "{}", '"*"', '["*"]', " *", "**", "%", '["ACME"]', '["acme "]', " ",
    ],
)  # fmt: skip
def test_a_strange_list_of_carriers_never_shows_anything(
    two_carriers: dict[str, int], assistant: Assistant, value: str
) -> None:
    for view in VIEWS:
        try:
            assert assistant.see(view, carriers=value) == []
        except psycopg.errors.InvalidTextRepresentation:
            pass  # refusing is as good as showing nothing


# Prices


@pytest.mark.parametrize("prices", [None, "", "no", "YES", "true", "yes "])
def test_without_prices_no_amount_is_anywhere(
    ready: Connection, assistant: Assistant, prices: str | None
) -> None:
    Store(ready).save_shipment("A1", "acme", Decimal("7411.00"), "EUR")
    Store(ready).save_shipment("A2", "acme", Decimal("7422.00"), "EUR")
    send(ready, line("A-1", "A1", amount="7411.00"))
    send(ready, line("A-2", "A2", amount="7433.00", subtotal="7444.00"))
    amounts = ("7411", "7422", "7433", "7444", "7,411", "7,422", "7,433", "7,444")

    # A clock can hold the same digits by chance, so it is set to do so and then left out.
    ready.execute("UPDATE files SET received_at = '2026-06-15 10:00:00.741100+00'")
    with_prices = json.dumps(assistant.everything(), default=str)
    assert all(amount in with_prices for amount in amounts[:4])
    assert "charges 7,433.00 EUR, but the agreed price is 7,422.00" in with_prices

    without = assistant.everything(prices=prices)
    shown = [
        str(value)
        for rows in without.values()
        for row in rows
        for name, value in row.items()
        if name not in ("received_at", "loaded_at")
    ]
    assert not [text for text in shown if any(amount in text for amount in amounts)]
    assert without["documents"] and without["shipments"]
    columns = {
        "documents": ("subtotal", "tax", "total"),
        "document_lines": ("amount",),
        "invoices": ("subtotal", "tax", "total"),
        "invoice_lines": ("amount",),
        "shipments": ("agreed_price",),
    }
    for view, names in columns.items():
        assert {row[name] for row in without[view] for name in names} == {None}


def test_without_prices_a_reason_is_said_in_general_words(
    ready: Connection, assistant: Assistant
) -> None:
    document_id = send(ready, line("A-1", "A1", amount="120.00"))
    [reason] = assistant.see("document_reasons", prices=None)
    assert reason == {
        "document_id": document_id,
        "position": 1,
        "code": "price_differs",
        "message": "A line does not charge the price we agreed.",
        "field": "line 1 amount",
        "may_accept": True,
    }


def test_every_reason_code_has_its_sentence(conn: Connection) -> None:
    rows = conn.execute("SELECT code, sentence FROM assistant.reason_sentences").fetchall()
    assert {code for code, _ in rows} == set(MAY_ACCEPT)
    assert len({sentence for _, sentence in rows}) == len(MAY_ACCEPT)


def test_a_code_without_a_sentence_still_hides_its_message(
    ready: Connection, assistant: Assistant
) -> None:
    send(ready, line("A-1", "A1", amount="120.00"))
    ready.execute("DELETE FROM assistant.reason_sentences")
    [reason] = assistant.see("document_reasons", prices=None)
    assert reason["message"] == "This has to be looked at by a person."


# Bank details


LETTERS = plain(ACME_BANK)
SPELLINGS = [
    LETTERS,
    LETTERS.lower(),
    "-".join(LETTERS[i : i + 4] for i in range(0, len(LETTERS), 4)),
    " ".join(LETTERS),
    "./".join(LETTERS[i : i + 3] for i in range(0, len(LETTERS), 3)),
    "".join(chr(ord(letter) + 0xFEE0) for letter in LETTERS),  # full width letters
]


@pytest.mark.parametrize(
    ("account", "typed"),
    [(account, account) for account in DEMO_ACCOUNTS]
    + [(ACME_BANK, spelling) for spelling in SPELLINGS],
)
def test_an_account_on_file_never_comes_out(
    ready: Connection, assistant: Assistant, account: str, typed: str
) -> None:
    Store(ready).save_carrier("third", "Third", account, LAYOUT)
    in_the_middle = "X" * 48 + " " + typed  # cutting at 60 would leave half of it
    for number, text in enumerate((typed, in_the_middle), start=1):
        # As what it is, as an invoice number, a shipment, a file name and a carrier.
        send(ready, line(f"A-{number}", "A1", typed, "120.00"), name=f"{text}.csv")
        accept(ready, send(ready, line(text, f"O{number}"), "other"))
        accept(ready, send(ready, line(f"N-{number}", text), "other"))
        send(ready, line(f"M-{number}", text), "other")
        send(ready, line("B-1", "B1"), text)
    send_moved(ready, typed)

    for prices in ("yes", None):
        seen = assistant.everything(prices=prices)
        assert not shows(seen, account)
        assert all(seen.values())
    numbers = {row["number"] for row in assistant.see("invoices")}
    assert numbers == {HIDDEN, "N-1", "N-2"}
    assert HIDDEN in {row["number_key"] for row in assistant.see("invoices")}
    assert HIDDEN in {row["shipment_key"] for row in assistant.see("invoice_lines")}
    assert HIDDEN in {row["ref"] for row in assistant.see("shipments")}


def test_an_account_on_a_loaded_invoice_counts_for_every_carrier(
    ready: Connection, assistant: Assistant
) -> None:
    accept(ready, send(ready, line("A-1", "A1", "ZZTOP-778899")))
    document_id = send(ready, line("no zztop778899", "O1"), "other")
    assert assistant.document(document_id)["number"] == HIDDEN


def test_an_account_in_our_own_list_of_shipments_is_hidden_too(
    ready: Connection, assistant: Assistant
) -> None:
    Store(ready).save_shipment(OTHER_BANK, "acme", Decimal("100.00"), "EUR")
    assert HIDDEN in {row["ref"] for row in assistant.see("shipments")}
    assert not shows(assistant.everything(), OTHER_BANK)


@pytest.mark.parametrize("sent", ["was_read", "typed"])
def test_an_account_only_seen_in_a_file_counts_for_that_carrier(
    ready: Connection, assistant: Assistant, sent: str
) -> None:
    if sent == "was_read":
        send(ready, line("A-1", "A1", "ZZTOP-778899"))
    else:
        accept(ready, send(ready, line("A-1", "A1", ACME_BANK, "120.00")))
        ready.execute(
            """UPDATE decisions
               SET changes = '[{"field": "bank_account", "from": null, "to": "ZZTOP-778899"}]'"""
        )
    document_id = send(ready, line("A-2", "A2"), name="zztop 778899.csv")
    assert assistant.document(document_id)["file_name"] == HIDDEN


@pytest.mark.parametrize(
    ("typed", "expected"),
    [
        ("invoice 601613 31926819", HIDDEN),  # sort code and number, without the letters
        ("60161331926819", HIDDEN),
        ("1331926819", "1331926819"),
    ],
)
def test_the_long_number_in_an_account_on_file_is_enough(
    ready: Connection, assistant: Assistant, typed: str, expected: str
) -> None:
    Store(ready).save_carrier("third", "Third", "GB29 NWBK 6016 1331 9268 19", LAYOUT)
    document_id = send(ready, line(typed, "A1"))
    assert assistant.document(document_id)["number"] == expected


def test_a_carrier_cannot_hide_its_own_loaded_invoices(
    ready: Connection, assistant: Assistant
) -> None:
    accept(ready, send(ready, line("INV-20260001", "NF1004900")))
    views = ("invoices", "invoice_lines", "shipments")
    before = [assistant.see(view) for view in views]
    send(ready, line("A-2", "A2", "INV-20260001"))
    send(ready, line("A-3", "A3", "NF1004900"))
    assert [assistant.see(view) for view in views] == before
    assert HIDDEN not in json.dumps(before, default=str)


def test_a_shipment_sent_as_an_account_hides_nothing_of_another_carrier(
    ready: Connection, assistant: Assistant
) -> None:
    Store(ready).save_shipment("NF1004901", "other", Decimal("100.00"), "EUR")
    invoice_id = accept(ready, send(ready, line("NF100490-7", "NF1004901"), "other"))
    unknown = accept(ready, send(ready, line("O-2", "NF1004902"), "other"))
    waiting = send(ready, line("O-3", "NF1004903"), "other", "NF1004903.csv")
    before = {view: assistant.see(view, carriers='["other"]') for view in VIEWS}

    mine = send(ready, line("A-1", "NF1004904", "NF100490"))
    assert {view: assistant.see(view, carriers='["other"]') for view in VIEWS} == before
    assert HIDDEN not in json.dumps(before, default=str)
    assert assistant.document(waiting)["file_name"] == "NF1004903.csv"
    shipments = {row["ref"]: row["billed_on"] for row in assistant.see("shipments")}
    assert (shipments["NF1004901"], shipments["NF1004902"]) == ([invoice_id], [unknown])
    # Its own text is hidden. That is the price, and only the sender pays it.
    [own] = assistant.ask(
        "SELECT shipment FROM assistant.document_lines WHERE document_id = %s", (mine,)
    )
    assert own["shipment"] == HIDDEN


@pytest.mark.parametrize(
    "text",
    [
        "GB29NWBK60161331926819", "gb29 nwbk 6016 1331 9268 19", "GB29 NWBK 601613 31926819",
        "pay to:NO93-8601-1117-947", "acctMT84MALT011000012345MTLCAST001S",
        "KZ86 125K ZT50 0410 0100", "G B 2 9 N W B K 6 0 1 6 1 3 3 1 9 2 6 8 1 9",
    ],
)  # fmt: skip
def test_something_shaped_like_an_iban_is_hidden_without_knowing_it(
    ready: Connection, assistant: Assistant, text: str
) -> None:
    document_id = send(ready, line(text, "A1"))
    assert assistant.document(document_id)["number"] == HIDDEN


@pytest.mark.parametrize(
    "text",
    ["HL-01431", "INV-2026-000123", "NW100490", "NF1234567890", "ACME 2026/06/15-7", "TEST-ACCT"],
)
def test_ordinary_numbers_stay_visible(ready: Connection, assistant: Assistant, text: str) -> None:
    loaded = send(ready, line(text, "A1"))
    send(ready, line(text, "A1", amount="120.00"))
    waiting = send(ready, line("A-2", text))
    assert assistant.document(loaded)["number"] == text
    assert [row for row in assistant.see("document_reasons") if row["message"] == HIDDEN] == []
    [own] = assistant.ask(
        "SELECT shipment FROM assistant.document_lines WHERE document_id = %s", (waiting,)
    )
    assert own["shipment"] == text


@pytest.mark.parametrize("account", ["NF-10 049", "TRANSFER"])
def test_an_account_that_is_short_or_has_no_digit_hides_nothing(
    ready: Connection, assistant: Assistant, account: str
) -> None:
    Store(ready).save_carrier("third", "Third", account, LAYOUT)
    send(ready, line("A-2", "A2", account))
    document_id = send(ready, line(f"{account} 1", "A1"))
    assert assistant.document(document_id)["number"] == f"{account} 1"


# An amount loses the zeros in front of it, and an account can start with one.
@pytest.mark.parametrize(
    ("account", "amount"),
    [
        ("99-88-98 89988998", "998898899889.98"),
        ("55667788", "55667788.00"),
        ("01234567", "1234567.00"),
        ("00-12-34 56", "1234.56"),
        ("9988776650", "99887766.5"),
    ],
)
def test_an_account_typed_as_an_amount_never_comes_out(
    ready: Connection, assistant: Assistant, account: str, amount: str
) -> None:
    """All its digits fit in an amount, so a carrier with its columns swapped can do this too."""
    Store(ready).save_carrier("third", "Third", account, LAYOUT)
    send(ready, line("A-1", "A1", amount=amount))  # says it in a reason too
    accept(ready, send(ready, line("A-2", "A2", amount=amount)))
    send(ready, line("A-3", "A3", subtotal=amount))  # the lines do not add up to it
    send(ready, line("A-4", "A4").replace(",0.00,", f",{amount},"))  # as the tax
    shown = re.sub("[^0-9]", "", amount.rstrip("0"))
    for _ in range(2):
        for view, rows in assistant.everything().items():
            assert shown not in plain(json.dumps(rows, default=str)), view
        ready.execute("UPDATE invoices SET subtotal = 0, tax = total")  # and as a tax we loaded
    # Other amounts are still there.
    [three] = [row for row in assistant.see("documents") if row["number"] == "A-3"]
    [lines] = [row for row in assistant.see("document_lines") if row["document_id"] == three["id"]]
    assert lines["amount"] == Decimal("100.00")
    # Two of these three would give the third.
    assert (three["subtotal"], three["tax"], three["total"]) == (None, None, None)


@pytest.mark.parametrize("account", ["00000000", "00000001", "00001234"])
def test_an_account_of_almost_only_zeros_hides_no_amounts(
    ready: Connection, assistant: Assistant, account: str
) -> None:
    """People type these when they have none. Nearly every amount would hold one."""
    Store(ready).save_carrier("third", "Third", account, LAYOUT)
    document_id = send(ready, line("A-1", "A1", amount="1234.00"))
    assert assistant.document(document_id)["total"] == Decimal("1234.00")


def test_an_account_with_accents_is_still_that_account(
    ready: Connection, assistant: Assistant
) -> None:
    Store(ready).save_carrier("third", "Third", "TEST-ACCT-000003", LAYOUT)
    document_id = send(ready, line("T\u00c9ST-\u00c5CCT-000003", "A1"))
    assert assistant.document(document_id)["number"] == HIDDEN


@pytest.mark.parametrize(
    ("carriers", "prices", "expected"),
    [("*", "yes", 1), ('["acme"]', "yes", 0), ("*", None, 0)],
    ids=["accounts", "manager", "operations"],
)
def test_nobody_can_guess_the_price_of_another_carrier(
    ready: Connection, assistant: Assistant, carriers: str, prices: str | None, expected: int
) -> None:
    """A carrier could bill one shipment of another at many prices. The only line without this
    reason would then be the price we agreed. The other reason still says that it is not theirs."""
    text = line("A-1", "O1", amount="120.00", subtotal="220.00") + line(
        "A-1", "O2", subtotal="220.00"
    )
    document_id = send(ready, text)
    rows = [
        row
        for row in assistant.see("document_reasons", carriers, prices)
        if row["document_id"] == document_id
    ]
    codes = [row["code"] for row in rows]
    assert codes.count("price_differs") == expected
    assert codes.count("shipment_of_other_carrier") == 2
    # A number that is skipped would say that something was left out.
    assert [row["position"] for row in rows] == [*range(1, len(rows) + 1)]


@pytest.mark.parametrize("typed", ["AB123456", "ab 12-34.56", "\uff21\uff22123456"])
def test_the_shortest_account_that_counts_is_hidden(
    ready: Connection, assistant: Assistant, typed: str
) -> None:
    """Shorter texts are not compared at all, so the text that is just long enough matters."""
    Store(ready).save_carrier("third", "Third", "AB123456", LAYOUT)
    document_id = send(ready, line(typed, "A1"))
    assert assistant.document(document_id)["number"] == HIDDEN


def test_a_line_number_next_to_an_amount_is_not_an_iban(
    ready: Connection, assistant: Assistant
) -> None:
    rows = "".join(line("A-1", f"X{n}", amount="120.00") for n in range(1, 12))
    Store(ready).save_shipment("X12", "acme", Decimal("100.00"), "EUR")
    send(ready, rows + line("A-1", "X12", amount="120.00"))
    messages = {row["message"] for row in assistant.see("document_reasons")}
    assert "Line 12 charges 120.00 EUR, but the agreed price is 100.00 EUR." in messages


# Values that moved


MOVED_ACCOUNT = "NEW-ACCOUNT-5"


def moved_line(cell: str) -> str:
    """One value too many in front, so `cell` is where the invoice number belongs."""
    return f"extra,{cell},01/06/2026,EUR,A1,100.00,100.00,0.00,100.00,100.00\n"


def send_moved(conn: Connection, cell: str = MOVED_ACCOUNT) -> int:
    return send(conn, moved_line(cell))


def test_moved_values_are_not_shown(ready: Connection, assistant: Assistant) -> None:
    document = assistant.document(send_moved(ready))
    assert document["values_hidden"] is True
    fields = ("number", "issued_on", "currency", "subtotal", "tax", "total")
    assert {document[field] for field in fields} == {None}
    assert assistant.see("document_lines") == []
    assert "columns" in {row["field"] for row in assistant.see("document_reasons")}
    assert not shows(assistant.everything(), MOVED_ACCOUNT)


def test_a_moved_row_sent_again_never_shows_the_moved_cell(
    ready: Connection, assistant: Assistant
) -> None:
    first = send_moved(ready)
    typed = {
        "number": "A-1", "issued_on": "2026-06-01", "currency": "EUR",
        "line 1 shipment": "A1", "line 1 amount": "100.00", "subtotal": "100.00",
        "tax": "0.00", "total": "100.00", "bank_account": ACME_BANK,
    }  # fmt: skip
    invoice_id = accept(ready, first, typed)
    copy = assistant.document(send_moved(ready))
    assert (copy["outcome"], copy["duplicate_of"]) == ("duplicate", invoice_id)
    assert copy["number"] is None
    # The loaded one shows what a person made of it.
    loaded = assistant.document(first)
    assert (loaded["values_hidden"], loaded["number"]) == (False, "A-1")
    assert not shows(assistant.everything(), MOVED_ACCOUNT)


def test_a_moved_row_hides_only_its_own_document(ready: Connection, assistant: Assistant) -> None:
    text = moved_line("A-1") + line("A-2", "A2", amount="120.00")
    load_file(ready, (HEADER + text).encode(), "two.csv", "acme", TODAY)
    moved, fine = assistant.see("documents")
    assert (moved["values_hidden"], fine["values_hidden"]) == (True, False)
    assert fine["number"] == "A-2"


# Documents


def test_a_waiting_document_shows_what_was_read(ready: Connection, assistant: Assistant) -> None:
    document_id = send(ready, line("A-1", "a1", amount="120.00"))
    document = assistant.document(document_id)
    assert document.pop("received_at") is not None
    assert document == {
        "id": document_id,
        "outcome": "needs_person",
        "carrier_id": "acme",
        "carrier_known": True,
        "number": "A-1",
        "issued_on": date(2026, 6, 1),
        "currency": "EUR",
        "subtotal": Decimal("120.00"),
        "tax": Decimal("0.00"),
        "total": Decimal("120.00"),
        "file_name": "june.csv",
        "invoice_id": None,
        "duplicate_of": None,
        "was_corrected": False,
        "values_hidden": False,
    }
    assert assistant.see("document_lines") == [
        {"document_id": document_id, "position": 1, "shipment": "a1", "amount": Decimal("120.00")}
    ]


def test_a_corrected_document_shows_the_values_that_were_loaded(
    ready: Connection, assistant: Assistant
) -> None:
    document_id = send(ready, line("A-1", "A1", amount="120.00"))
    typed = {
        "number": "A-9", "issued_on": "2026-06-02", "line 1 shipment": "A2",
        "line 1 amount": "100.00", "subtotal": "100.00", "total": "100.00",
    }  # fmt: skip
    invoice_id = accept(ready, document_id, typed)
    document = assistant.document(document_id)
    assert (document["outcome"], document["invoice_id"]) == ("loaded", invoice_id)
    assert (document["number"], document["issued_on"]) == ("A-9", date(2026, 6, 2))
    assert document["total"] == Decimal("100.00")
    assert document["was_corrected"] is True
    [own] = assistant.see("document_lines")
    assert (own["shipment"], own["amount"]) == ("A2", Decimal("100.00"))


def test_a_corrected_duplicate_says_so_and_keeps_what_was_read(
    ready: Connection, assistant: Assistant
) -> None:
    send(ready, line("A-1", "A1"))
    document_id = send(ready, line("A-7", "A1"))
    accept(ready, document_id, {"number": "A-1"})
    document = assistant.document(document_id)
    assert (document["outcome"], document["was_corrected"]) == ("duplicate", True)
    assert document["number"] == "A-7"


def test_a_decision_without_changes_is_not_a_correction(
    ready: Connection, assistant: Assistant
) -> None:
    document_id = send(ready, line("A-1", "A1", amount="120.00"))
    reject(ready, document_id, "No")
    assert assistant.document(document_id)["was_corrected"] is False


def test_only_the_latest_reading_of_a_file_counts(ready: Connection, assistant: Assistant) -> None:
    first = send(ready, line("A-1", "A1"), "nobody")
    file_id = look(ready, first, TODAY).document.file_id
    read_again(ready, file_id, 1, "acme", None, TODAY)
    [document] = assistant.see("documents")
    assert (document["id"] != first, document["number"]) == (True, "A-1")
    assert assistant.see("document_reasons") == []


def test_long_text_is_cut_but_the_keys_are_not(ready: Connection, assistant: Assistant) -> None:
    number, shipment = "N" * 90, "S" * 90
    accept(ready, send(ready, line(number, shipment), name="f" * 90 + ".csv"))
    send(ready, line("A-1", "A1"), "c" * 400)
    document = assistant.see("documents")[0]
    assert (document["number"], document["file_name"]) == ("N" * 60, "f" * 60)
    assert assistant.see("documents")[1]["carrier_id"] == "c" * 60
    [invoice] = assistant.see("invoices")
    assert (invoice["number"], invoice["number_key"]) == ("N" * 60, number)
    [own] = assistant.see("invoice_lines")
    assert (own["shipment"], own["shipment_key"]) == ("S" * 60, shipment)
    # Cutting this one would make a billed shipment look like one that was never billed.
    assert shipment in {row["ref"] for row in assistant.see("shipments")}
    assert max(len(row["message"]) for row in assistant.see("document_reasons")) == 300


# Invoices


def test_an_invoice_and_its_lines(ready: Connection, assistant: Assistant) -> None:
    send(ready, line("A-1", "a1", ACME_BANK))
    [invoice] = assistant.see("invoices")
    assert invoice.pop("loaded_at") is not None
    invoice_id = invoice["id"]
    assert invoice == {
        "id": invoice_id,
        "carrier_id": "acme",
        "number": "A-1",
        "number_key": "A1",
        "issued_on": date(2026, 6, 1),
        "currency": "EUR",
        "subtotal": Decimal("100.00"),
        "tax": Decimal("0.00"),
        "total": Decimal("100.00"),
        "replaced_by": None,
    }
    assert assistant.see("invoice_lines") == [
        {
            "invoice_id": invoice_id, "position": 1, "shipment": "a1", "shipment_key": "A1",
            "amount": Decimal("100.00"),
        }
    ]  # fmt: skip


def test_a_replaced_invoice_says_by_what_and_no_longer_bills(
    ready: Connection, assistant: Assistant
) -> None:
    send(ready, line("A-1", "A1"))
    second = accept(ready, send(ready, line("A-1", "A2")))
    old, new = assistant.see("invoices")
    assert (old["replaced_by"], new["id"], new["replaced_by"]) == (second, second, None)
    shipments = {row["ref"]: row["billed_on"] for row in assistant.see("shipments")}
    assert (shipments["A1"], shipments["A2"]) == ([], [second])


# Shipments


def shipment(assistant: Assistant, ref: str, carriers: str = "*") -> dict[str, Any] | None:
    rows = assistant.ask("SELECT * FROM assistant.shipments WHERE ref = %s", (ref,), carriers)
    return rows[0] if rows else None


def test_a_shipment_that_was_not_billed(ready: Connection, assistant: Assistant) -> None:
    assert shipment(assistant, "A1", '["acme"]') == {
        "ref": "A1",
        "known": True,
        "carrier_id": "acme",
        "agreed_price": Decimal("100.00"),
        "currency": "EUR",
        "billed_on": [],
        "billed_by_another": False,
    }


def test_a_shipment_billed_by_another_carrier_says_so_without_naming_it(
    ready: Connection, assistant: Assistant
) -> None:
    invoice_id = accept(ready, send(ready, line("O-1", "A1", amount="777.00"), "other"))
    for_acme = shipment(assistant, "A1", '["acme"]')
    assert for_acme is not None
    assert (for_acme["billed_on"], for_acme["billed_by_another"]) == ([], True)
    assert "other" not in json.dumps(for_acme, default=str).replace("billed_by_another", "")

    # The one that billed it sees that, and not whose it is or what was agreed.
    assert shipment(assistant, "A1", '["other"]') == {
        "ref": "A1",
        "known": True,
        "carrier_id": None,
        "agreed_price": None,
        "currency": None,
        "billed_on": [invoice_id],
        "billed_by_another": False,
    }
    for_all = shipment(assistant, "A1")
    assert for_all is not None
    assert (for_all["billed_on"], for_all["billed_by_another"]) == ([invoice_id], False)


def test_a_billed_shipment_we_do_not_know(ready: Connection, assistant: Assistant) -> None:
    first = accept(ready, send(ready, line("A-1", "ZZ9")))
    second = accept(ready, send(ready, line("O-1", "ZZ9"), "other"))
    found = shipment(assistant, "ZZ9")
    assert found is not None
    assert (found["known"], found["carrier_id"]) == (False, None)
    assert found["billed_on"] == [first, second]
    for_acme = shipment(assistant, "ZZ9", '["acme"]')
    assert for_acme is not None
    assert (for_acme["billed_on"], for_acme["billed_by_another"]) == ([first], True)


# Suggestions


def suggest(
    conn: Connection,
    document_id: int,
    action: str = "accept",
    why: str = "Billed before.",
    person: tuple[str, str] = ("u1", "Ada"),
) -> None:
    conn.execute(
        """INSERT INTO assistant.suggestions (document_id, action, why, person_id, person_name)
           VALUES (%s, %s, %s, %s, %s)""",
        (document_id, action, why, *person),
    )


def test_a_suggestion_is_accept_or_reject_with_a_short_reason(ready: Connection) -> None:
    document_id = send(ready, line("A-1", "A1", amount="120.00"))
    suggest(ready, document_id, "accept", "w" * 300)
    suggest(ready, document_id, "reject")
    for action, why in (("load", "x"), ("accept", "w" * 301), ("accept", ""), ("accept", "  ")):
        with pytest.raises(psycopg.errors.CheckViolation):
            suggest(ready, document_id, action, why)
    for person in ((" ", "Ada"), ("u1", " ")):
        with pytest.raises(psycopg.errors.CheckViolation):
            suggest(ready, document_id, person=person)
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        suggest(ready, document_id + 1)
    rows = ready.execute("SELECT id, suggested_at IS NOT NULL FROM assistant.suggestions")
    assert rows.fetchall() == [(1, True), (2, True)]


# The database


def test_a_database_with_files_in_it_keeps_every_row() -> None:
    tables = ("carriers", "shipments", "originals", "files", "invoices", "documents", "decisions")
    newer = {"kind", "answers"}  # columns that came after 003

    def rows(conn: Connection) -> dict[str, list[Any]]:
        return {
            name: [
                {column: value for column, value in row.items() if column not in newer}
                for (row,) in conn.execute(f"SELECT to_jsonb({name}) FROM {name}".encode())
            ]
            for name in tables
        }

    # The app only writes to the newest tables, so make the rows there and take them back.
    with open_empty(TEST_URL, "invoice_intake_test") as conn:
        migrate(conn)
        store = Store(conn)
        store.save_carrier("acme", "Acme", ACME_BANK, LAYOUT)
        store.save_shipment("A1", "acme", Decimal("100.00"), "EUR")
        send(conn, line("A-1", "A1"))
        reject(conn, send(conn, line("A-2", "A1", amount="120.00")), "Not ours")
        before = rows(conn)
        assert all(before.values())
    with open_empty(TEST_URL, "invoice_intake_test") as conn:
        migrate(conn, up_to="003_same_file.sql")
        for name in tables:
            for row in before[name]:
                conn.execute(
                    f"INSERT INTO {name} OVERRIDING SYSTEM VALUE "
                    f"SELECT * FROM jsonb_populate_record(NULL::{name}, %s)".encode(),
                    (Jsonb(row),),
                )
        assert rows(conn) == before
        migrate(conn)
        assert rows(conn) == before
        assert conn.execute("SELECT DISTINCT kind FROM files").fetchall() == [("csv",)]
        assert conn.execute("SELECT count(*) FROM assistant.suggestions").fetchall() == [(0,)]


def test_the_wiping_helper_leaves_nothing_of_the_assistant(conn: Connection) -> None:
    with open_empty(TEST_URL, "invoice_intake_test") as empty:
        found = empty.execute("SELECT 1 FROM pg_namespace WHERE nspname = 'assistant'").fetchall()
    assert found == []


@pytest.mark.parametrize("senders", [1, 2000])
def test_fifty_documents_of_two_thousand_in_under_a_second(
    ready: Connection, assistant: Assistant, senders: int
) -> None:
    """2,000 different accounts on file and 2,000 more that were only sent."""
    fill(ready, senders)
    for question in (
        "documents WHERE outcome = 'needs_person' ORDER BY received_at",
        "document_reasons ORDER BY document_id",
    ):
        started = time.perf_counter()
        rows = assistant.ask(f"SELECT * FROM assistant.{question} LIMIT 50")
        took = time.perf_counter() - started
        assert len(rows) == 50
        assert took < 1, f"{question} took {took:.2f} seconds"


def fill(conn: Connection, senders: int) -> None:
    conn.execute(
        """INSERT INTO carriers
           SELECT 'c' || n, 'Carrier ' || n, 'GB00 TEST 1000 ' || lpad(n::text, 8, '0')
           FROM generate_series(1, 2000) AS n"""
    )
    conn.execute("INSERT INTO originals SELECT 'f' || n, '' FROM generate_series(1, 2000) AS n")
    conn.execute(
        """INSERT INTO files (name, carrier_id, fingerprint)
           SELECT 'invoices of june ' || n || '.csv', 'c' || (n %% %s + 1), 'f' || n
           FROM generate_series(1, 2000) AS n""",
        (senders,),
    )
    conn.execute(
        """INSERT INTO documents (file_id, position, outcome, was_read, reasons)
           SELECT id, 1, 'needs_person',
                  jsonb_build_object(
                      'number', 'HL-' || id, 'issued_on', '2026-06-01', 'currency', 'EUR',
                      'subtotal', '120.00', 'tax', '0.00', 'total', '120.00',
                      'bank_account', 'SENT ACCT ' || lpad(id::text, 8, '0'),
                      'lines', jsonb_build_array(jsonb_build_object(
                          'shipment_ref', 'NF-' || id, 'description', '', 'amount', '120.00'))),
                  jsonb_build_array(jsonb_build_object(
                      'code', 'shipment_unknown', 'field', 'line 1 shipment', 'may_accept', true,
                      'message', 'We have no shipment NF-' || id || ', which is on line 1.'))
           FROM files"""
    )
