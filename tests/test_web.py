from pathlib import Path

import pytest
import uvicorn
from fastapi.testclient import TestClient

from invoice_intake import cli, web
from invoice_intake.api import create_app
from invoice_intake.store import Connection
from tests.conftest import TEST_URL


@pytest.fixture
def built(tmp_path: Path) -> Path:
    page = tmp_path / "dist"
    (page / "assets").mkdir(parents=True)
    (page / "index.html").write_text("<p>the page</p>")
    (page / "assets" / "app.js").write_text("run()")
    (tmp_path / "private.txt").write_text("private")
    return page


def test_the_page_is_served_for_every_address_that_is_not_a_file(built: Path) -> None:
    app = create_app(TEST_URL)
    web.add_page(app, built)
    with TestClient(app, base_url="http://localhost") as client:
        for path in (
            "/",
            "/person",
            "/documents/9",
            "/%2e%2e/private.txt",
            "/..%2fprivate.txt",
            "/%00",
        ):
            assert client.get(path).text == "<p>the page</p>"
        assert client.get("/assets/app.js").text == "run()"
        assert client.get("/api/nothing").json() == {"error": "There is nothing here."}


def test_serve_listens_on_this_computer_only(
    conn: Connection, built: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started: dict[str, object] = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **options: started.update(options))
    monkeypatch.setattr(web, "BUILT_PAGE", built)
    monkeypatch.setenv("INVOICE_INTAKE_DATABASE_URL", TEST_URL)
    assert cli.main(["serve", "--port", "8123"]) == 0
    assert (started["host"], started["port"]) == ("127.0.0.1", 8123)


def test_serve_says_when_the_page_is_not_built(
    conn: Connection,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(web, "BUILT_PAGE", tmp_path)
    monkeypatch.setenv("INVOICE_INTAKE_DATABASE_URL", TEST_URL)
    assert cli.main(["serve"]) == 1
    assert "npm run build" in capsys.readouterr().err


def test_serve_before_setup(
    conn: Connection, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("INVOICE_INTAKE_DATABASE_URL", TEST_URL)
    conn.execute("DROP VIEW current_documents CASCADE")
    conn.execute("ALTER TABLE files DROP COLUMN attempt")
    assert cli.main(["serve"]) == 1
    assert "setup-demo" in capsys.readouterr().err


def test_serve_after_an_update_without_setup(
    conn: Connection, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("INVOICE_INTAKE_DATABASE_URL", TEST_URL)
    monkeypatch.setattr(uvicorn, "run", lambda *_, **__: None)
    conn.execute("DROP SCHEMA assistant CASCADE")
    assert cli.main(["serve"]) == 1
    assert "setup-demo" in capsys.readouterr().err
