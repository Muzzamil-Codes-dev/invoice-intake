"""The made-up PDFs and emails: what they should give, and what wrong answers may not do."""

import json
import os
from collections.abc import Iterator
from pathlib import Path

import pytest

from evaluation.documents import FOLDER, RECORDED, build, write
from evaluation.score import Judged, run, score
from evaluation.scratch_db import open_empty
from evaluation.wrong_answers import MISTAKES, WrongReader
from invoice_intake.model import MAY_ACCEPT
from invoice_intake.reader import RecordedReader
from invoice_intake.store import Connection, migrate

URL = os.environ.get("INVOICE_INTAKE_EVAL_URL", "postgresql://localhost/invoice_intake_eval")


@pytest.fixture
def empty() -> Iterator[Connection]:
    with open_empty(URL, "invoice_intake_eval") as conn:
        migrate(conn)
        yield conn


def test_the_files_in_the_repository_are_what_the_script_writes(tmp_path: Path) -> None:
    write(build(), tmp_path, tmp_path / "recorded.json")
    assert (tmp_path / "recorded.json").read_bytes() == RECORDED.read_bytes()
    (tmp_path / "recorded.json").unlink()
    assert {item.name for item in tmp_path.iterdir()} == {item.name for item in FOLDER.iterdir()}
    for item in tmp_path.iterdir():
        assert item.read_bytes() == (FOLDER / item.name).read_bytes(), item.name


def test_the_labels_only_use_codes_we_have() -> None:
    labels = json.loads((FOLDER / "labels.json").read_text(encoding="utf-8"))
    codes = {code for file in labels["files"] for doc in file["documents"] for code in doc["codes"]}
    assert codes <= set(MAY_ACCEPT)


def test_right_answers_reach_the_targets(empty: Connection) -> None:
    result = score(*run(empty, FOLDER, RecordedReader()))
    assert result.wrongly_loaded == 0
    assert result.duplicates_caught[0] == result.duplicates_caught[1]
    assert result.clean_loaded[0] / result.clean_loaded[1] >= 0.8
    assert result.right_reason[0] / result.right_reason[1] >= 0.9


@pytest.mark.parametrize("mistake", MISTAKES)
def test_no_wrong_answer_loads_a_wrong_invoice(empty: Connection, mistake: str) -> None:
    reader = WrongReader(MISTAKES[mistake])
    labels, results = run(empty, FOLDER, reader)
    wrong: dict[tuple[str, int], Judged] = {
        key: result
        for key, result in results.items()
        if result.outcome == "loaded" and result != labels[key]
    }
    assert wrong == {}
    assert reader.changed or mistake == "makes no mistakes"
