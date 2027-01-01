import ast
import json
from collections import Counter
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from evaluation.generate import generate
from invoice_intake.model import MAY_ACCEPT

EVALUATION = Path(__file__).parent.parent / "evaluation"
HANDMADE = EVALUATION / "handmade"
STOPPED = {"needs_person", "rejected"}


def contents(folder: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in folder.iterdir()}


def read_json(folder: Path, name: str) -> Any:
    return json.loads((folder / name).read_text(encoding="utf-8"))


def documents(folder: Path) -> list[dict[str, Any]]:
    return [doc for file in read_json(folder, "labels.json")["files"] for doc in file["documents"]]


@pytest.fixture(scope="module")
def generated(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("generated")
    generate(7, folder)
    return folder


@pytest.fixture(params=["generated", "handmade"])
def labelled_set(request: pytest.FixtureRequest, generated: Path) -> Path:
    return generated if request.param == "generated" else HANDMADE


def test_same_seed_gives_identical_bytes(generated: Path, tmp_path: Path) -> None:
    generate(7, tmp_path)
    assert contents(tmp_path) == contents(generated)


def test_another_seed_gives_other_documents(generated: Path, tmp_path: Path) -> None:
    generate(8, tmp_path)
    assert contents(tmp_path) != contents(generated)
    assert [doc["codes"] for doc in documents(tmp_path)] == [
        doc["codes"] for doc in documents(generated)
    ]


def test_there_are_45_documents_and_25_are_clean(generated: Path) -> None:
    outcomes = Counter(doc["outcome"] for doc in documents(generated))
    assert outcomes.total() == 45
    assert outcomes["loaded"] == 25
    assert outcomes["duplicate"] >= 2


def test_single_and_multi_invoice_files_are_mixed(generated: Path) -> None:
    sizes = [len(file["documents"]) for file in read_json(generated, "labels.json")["files"]]
    assert 1 in sizes
    assert max(sizes) > 1


def test_every_reason_code_is_planted_at_least_twice(generated: Path) -> None:
    planted = Counter(code for doc in documents(generated) for code in doc["codes"])
    # bank_unread only appears once a person starts correcting, so no file arrives with it.
    assert set(planted) == set(MAY_ACCEPT) - {"bank_unread", "not_read"}
    assert {code for code, count in planted.items() if count < 2} == set()


def test_one_duplicate_is_the_same_file_and_one_is_written_differently(generated: Path) -> None:
    seen: set[bytes] = set()
    resent = []
    for file in read_json(generated, "labels.json")["files"]:
        data = (generated / file["file"]).read_bytes()
        if any(doc["outcome"] == "duplicate" for doc in file["documents"]):
            resent.append(data in seen)
        seen.add(data)
    assert sorted(resent) == [False, True]


def test_carriers_have_different_layouts(generated: Path) -> None:
    carriers = read_json(generated, "reference.json")["carriers"]
    maps = [carrier["column_map"] for carrier in carriers]
    assert len(maps) == 3
    for setting in ["delimiter", "encoding", "date_order"]:
        assert len({column_map[setting] for column_map in maps}) == 3
    assert {column_map["decimal_mark"] for column_map in maps} == {".", ","}
    assert None in {column_map["date_order"] for column_map in maps}


def test_clean_dates_are_clear_when_the_carrier_has_no_date_order(generated: Path) -> None:
    carriers = read_json(generated, "reference.json")["carriers"]
    unclear = {c["id"] for c in carriers if c["column_map"]["date_order"] is None}
    days = [
        int(doc["invoice"]["issued_on"][-2:])
        for file in read_json(generated, "labels.json")["files"]
        if file["carrier_id"] in unclear
        for doc in file["documents"]
        if doc["invoice"]
    ]
    assert days
    assert min(days) > 12


def test_generator_imports_nothing_from_the_app() -> None:
    tree = ast.parse((EVALUATION / "generate.py").read_text(encoding="utf-8"))
    imported = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0
            imported.append(node.module or "")
    assert imported
    assert not [name for name in imported if name.split(".")[0] in {"invoice_intake", "importlib"}]


def test_every_csv_is_labelled_once(labelled_set: Path) -> None:
    labelled = [file["file"] for file in read_json(labelled_set, "labels.json")["files"]]
    assert sorted(labelled) == sorted(path.name for path in labelled_set.glob("*.csv"))


def test_codes_and_true_values_match_the_outcome(labelled_set: Path) -> None:
    for doc in documents(labelled_set):
        assert doc["codes"] == sorted(set(doc["codes"]))
        assert set(doc["codes"]) <= set(MAY_ACCEPT)
        assert bool(doc["codes"]) == (doc["outcome"] in STOPPED)
        assert (doc["invoice"] is not None) == (doc["outcome"] == "loaded")


def test_clean_invoices_add_up_and_bill_known_shipments(labelled_set: Path) -> None:
    reference = read_json(labelled_set, "reference.json")
    shipments = {shipment["ref"]: shipment for shipment in reference["shipments"]}
    billed = []
    for file in read_json(labelled_set, "labels.json")["files"]:
        for invoice in [doc["invoice"] for doc in file["documents"] if doc["invoice"]]:
            subtotal = sum(Decimal(line["amount"]) for line in invoice["lines"])
            assert subtotal == Decimal(invoice["subtotal"])
            assert subtotal + Decimal(invoice["tax"]) == Decimal(invoice["total"])
            for line in invoice["lines"]:
                shipment = shipments[line["shipment_ref"]]
                assert shipment["carrier_id"] == file["carrier_id"]
                assert shipment["currency"] == invoice["currency"]
                gap = Decimal(line["amount"]) - Decimal(shipment["agreed_price"])
                assert abs(gap) <= Decimal("0.50")
                billed.append(line["shipment_ref"])
    assert len(billed) == len(set(billed))


def test_handmade_set_has_five_files() -> None:
    assert len(list(HANDMADE.glob("*.csv"))) == 5


def test_the_two_sets_can_share_a_database(generated: Path) -> None:
    ours, theirs = read_json(generated, "reference.json"), read_json(HANDMADE, "reference.json")
    for group, key in [("carriers", "id"), ("shipments", "ref")]:
        first = {item[key] for item in ours[group]}
        second = {item[key] for item in theirs[group]}
        assert first and second
        assert not first & second
    assert all(item["ref"].isupper() for item in ours["shipments"] + theirs["shipments"])
