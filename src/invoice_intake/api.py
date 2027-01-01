"""The web API. It turns requests into calls to review.py and intake.py, and decides nothing."""

import sys
from collections import Counter
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from dataclasses import asdict
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal
from urllib.parse import quote, urlsplit

import psycopg
from fastapi import Depends, FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.params import Path, Query
from fastapi.responses import JSONResponse, Response
from pydantic import AfterValidator, BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException

from invoice_intake import review
from invoice_intake.checks import PRICE_TOLERANCE
from invoice_intake.csv_reader import ColumnMap
from invoice_intake.intake import FileResult, load_file
from invoice_intake.model import Reading, Reason
from invoice_intake.reader import Reader
from invoice_intake.review import BadInput, Conflict, Detail
from invoice_intake.store import Connection, Store, StoredDocument, Suggestion, connect

LARGEST_FILE = 5 * 1024 * 1024
OUTCOMES = ("loaded", "needs_person", "duplicate", "rejected")
OWN_HOSTS = {"127.0.0.1", "localhost"}

Json = dict[str, Any]


# What requests look like


def _storable(text: str) -> str:
    """Postgres cannot hold these, so they are refused at the door."""
    if "\0" in text or any("\ud800" <= letter <= "\udfff" for letter in text):
        raise ValueError("unusable characters")
    return text


Text = Annotated[str, AfterValidator(_storable), Field(max_length=2000)]
Id = Annotated[int, Path(ge=1, le=2**63 - 1)]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Accepted(Body):
    code: Text
    field: Text | None
    message: Text


class CheckBody(Body):
    corrections: dict[Text, Text]


class LoadBody(CheckBody):
    accepted: list[Accepted]
    note: Text


class RejectBody(Body):
    note: Text


class MapBody(Body):
    columns: dict[Text, Text]
    date_order: Literal["dmy", "mdy", "ymd"] | None
    decimal_mark: Literal[".", ","]
    delimiter: Text
    encoding: Text

    def column_map(self) -> ColumnMap:
        return ColumnMap(**self.model_dump())


class PreviewBody(Body):
    map: MapBody


class ReadAgainBody(Body):
    attempt: int
    carrier_id: Text
    map: MapBody | None
    replaces: Text | None = None
    no_bank_details: bool = False


class TooBig(Exception):
    pass


def create_app(
    url: str, tolerance: Decimal = PRICE_TOLERANCE, reader: Reader | None = None
) -> FastAPI:
    app = FastAPI(title="Invoice intake", docs_url=None, redoc_url=None, openapi_url=None)
    _add_safety(app)
    _add_errors(app)

    def open_connection() -> Iterator[Connection]:
        with connect(url) as conn:
            yield conn

    Conn = Annotated[Connection, Depends(open_connection)]

    # Files

    @app.get("/api/carriers")
    def carriers(conn: Conn) -> Json:
        return {
            "carriers": [
                {"id": carrier_id, "name": name, "layout_id": layout_id}
                for carrier_id, name, layout_id in Store(conn).carriers()
            ]
        }

    @app.post("/api/files")
    async def send_file(
        request: Request, carrier: Annotated[Text, Query()], name: Annotated[Text, Query()]
    ) -> Json:
        data = await _read_body(request.stream())

        def load() -> Json:
            with connect(url) as conn:
                result = load_file(conn, data, name, carrier, _today(), tolerance, reader)
                return _file_result(conn, result)

        return await run_in_threadpool(load)

    @app.get("/api/files/{file_id}/original")
    def original(conn: Conn, file_id: Id) -> Response:
        file = Store(conn).file(file_id)
        name = quote(file.name, safe="")
        return Response(
            file.content,
            media_type="application/octet-stream",
            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{name}"},
        )

    # Documents

    @app.get("/api/documents")
    def waiting(conn: Conn) -> Json:
        found = review.waiting_list(conn, _today(), tolerance)
        return {"documents": [_listed(document, has) for document, has in found]}

    @app.get("/api/documents/{document_id}")
    def document(conn: Conn, document_id: Id) -> Json:
        return _detail(review.look(conn, document_id, _today(), tolerance))

    @app.post("/api/documents/{document_id}/check")
    def check(conn: Conn, document_id: Id, body: CheckBody) -> Json:
        checked = review.check_corrections(conn, document_id, body.corrections, _today(), tolerance)
        return {
            "values": checked.values,
            "reasons": _reasons(checked.reasons),
            "duplicate": checked.duplicate,
            "earlier": asdict(checked.earlier) if checked.earlier else None,
            "suggestion": _suggestion(checked.suggestion),
        }

    @app.post("/api/documents/{document_id}/load")
    def load(conn: Conn, document_id: Id, body: LoadBody) -> Json:
        accepted = [item.model_dump() for item in body.accepted]
        result = review.load_reviewed(
            conn, document_id, body.corrections, accepted, body.note, _today(), tolerance
        )
        if not result.saved:
            return {
                "saved": False,
                "reasons": _reasons(result.reasons),
                "earlier": asdict(result.earlier) if result.earlier else None,
                "suggestion": _suggestion(result.suggestion),
            }
        detail = review.look(conn, document_id, _today(), tolerance)
        return {"saved": True, "document": _detail(detail)}

    @app.post("/api/documents/{document_id}/reject")
    def reject(conn: Conn, document_id: Id, body: RejectBody) -> Json:
        review.reject(conn, document_id, body.note)
        return _detail(review.look(conn, document_id, _today(), tolerance))

    # Layouts

    @app.get("/api/files/{file_id}/layout")
    def layout(
        conn: Conn, file_id: Id, delimiter: str | None = None, encoding: str | None = None
    ) -> Json:
        return asdict(review.suggest_layout(conn, file_id, delimiter, encoding))

    @app.post("/api/files/{file_id}/layout/preview")
    def preview(conn: Conn, file_id: Id, body: PreviewBody) -> Json:
        count, readings = review.preview_layout(conn, file_id, body.map.column_map())
        return {"count": count, "documents": [_previewed(reading) for reading in readings]}

    @app.post("/api/files/{file_id}/read-again")
    def read_again(conn: Conn, file_id: Id, body: ReadAgainBody) -> Json:
        column_map = body.map.column_map() if body.map else None
        result = review.read_again(
            conn,
            file_id,
            body.attempt,
            body.carrier_id,
            column_map,
            _today(),
            tolerance,
            replaces=body.replaces,
            no_bank_details=body.no_bank_details,
        )
        return _file_result(conn, result)

    # Progress

    @app.get("/api/progress")
    def progress(conn: Conn) -> Json:
        return _progress(Store(conn))

    return app


# What answers look like


def _reasons(reasons: tuple[Reason, ...]) -> list[Json]:
    return [asdict(reason) for reason in reasons]


def _carrier(document: StoredDocument) -> Json:
    return {"id": document.carrier_id, "name": document.carrier_name}


def _file_result(conn: Connection, result: FileResult) -> Json:
    ids = Store(conn).document_ids(result.file_id)
    return {
        "file_id": result.file_id,
        "documents": [
            {
                "id": document_id,
                "number": number,
                "outcome": decision.outcome,
                "reasons": _reasons(decision.reasons),
            }
            for document_id, number, decision in zip(
                ids, result.numbers, result.documents, strict=True
            )
        ],
    }


def _listed(document: StoredDocument, has_suggestion: bool) -> Json:
    invoice = document.was_read
    return {
        "id": document.id,
        "carrier": _carrier(document),
        "number": invoice.number,
        "total": None if invoice.total is None else str(invoice.total),
        "currency": invoice.currency,
        "file_name": document.file_name,
        "received_at": _utc(document.received_at),
        "reasons": _reasons(document.reasons),
        "has_suggestion": has_suggestion,
    }


def _detail(detail: Detail) -> Json:
    document = detail.document
    return {
        "id": document.id,
        "outcome": document.outcome,
        "duplicate": detail.duplicate,
        "file": {
            "id": document.file_id,
            "name": document.file_name,
            "received_at": _utc(document.received_at),
            "kind": document.file_kind,
        },
        "carrier": _carrier(document),
        "line_count": detail.line_count,
        "values": detail.values,
        "header": detail.header,
        "rows": [asdict(row) for row in detail.rows],
        "sources": detail.sources,
        "reasons": _reasons(detail.reasons),
        "earlier": asdict(detail.earlier) if detail.earlier else None,
        "needs_layout": detail.needs_layout,
        "decisions": [
            {**asdict(decision), "decided_at": _utc(decision.decided_at)}
            for decision in detail.decisions
        ],
        "suggestion": _suggestion(detail.suggestion),
    }


def _suggestion(suggestion: Suggestion | None) -> Json | None:
    return {**asdict(suggestion), "at": _utc(suggestion.at)} if suggestion else None


def _previewed(reading: Reading) -> Json:
    return {
        "line_count": len(reading.invoice.lines),
        "values": review.field_values(reading.invoice),
        "problems": _reasons(reading.problems),
    }


def _progress(store: Store) -> Json:
    outcomes = dict.fromkeys(OUTCOMES, 0)
    carriers: dict[str, Json] = {}
    for carrier_id, name, outcome, count in store.outcomes_by_carrier():
        empty = {"id": carrier_id, "name": name, **dict.fromkeys(OUTCOMES, 0)}
        carriers.setdefault(carrier_id, empty)[outcome] = count
        outcomes[outcome] += count

    # A reason counts once for each document, however many lines it is on.
    counts: Counter[str] = Counter()
    by_carrier: dict[str, Counter[str]] = {}
    for document in store.waiting():
        for code in {reason.code for reason in document.reasons}:
            counts[code] += 1
            by_carrier.setdefault(code, Counter())[document.carrier_id] += 1
    reasons = []
    for code, count in sorted(counts.items(), key=lambda item: (-item[1], item[0])):
        carrier_id, carrier_count = by_carrier[code].most_common(1)[0]
        carrier = {"id": carrier_id, "name": carriers[carrier_id]["name"]}
        reasons.append(
            {"code": code, "count": count, "carrier": carrier, "carrier_count": carrier_count}
        )

    return {
        "files": store.file_count(),
        "documents": sum(outcomes.values()),
        "outcomes": outcomes,
        "carriers": list(carriers.values()),
        "reasons": reasons,
    }


def _utc(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _today() -> date:
    return datetime.now(UTC).date()


async def _read_body(stream: AsyncIterator[bytes]) -> bytes:
    """Stops as soon as there is too much, whatever size the sender claimed."""
    data = bytearray()
    async for part in stream:
        data += part
        if len(data) > LARGEST_FILE:
            raise TooBig
    return bytes(data)


# Safety and errors


def _add_safety(app: FastAPI) -> None:
    @app.middleware("http")
    async def only_this_page(
        request: Request, answer: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        # There is no sign-in, so another website must not be able to use the API through
        # the browser of the person at this computer.
        host = request.headers.get("host", "")
        origin = request.headers.get("origin")
        writes = request.method not in ("GET", "HEAD")
        if _host_name(host) not in OWN_HOSTS or (
            writes and origin is not None and origin.partition("://")[2] != host
        ):
            return _error(403, "This only works from its own page on this computer.")
        size = request.headers.get("content-length", "0")
        if not size.isdecimal() or int(size) > LARGEST_FILE:
            return _error(413, "This is over 5 MB, which is more than we accept.")
        response = await answer(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; font-src 'self' data:; "
            "style-src 'self' 'unsafe-inline'"
        )
        return response


def _host_name(host: str) -> str | None:
    try:
        return urlsplit(f"//{host}").hostname
    except ValueError:  # not an address at all
        return None


def _add_errors(app: FastAPI) -> None:
    def answer(kind: type[Exception], status: int, sentence: str | None = None) -> None:
        """Without a sentence, the error's own message was written for the person."""

        @app.exception_handler(kind)
        def handler(_: Request, error: Exception) -> JSONResponse:
            return _error(status, sentence or str(error))

    setup = "The Postgres tables are missing or out of date. Run setup-demo first."
    answer(LookupError, 404)
    answer(Conflict, 409)
    answer(BadInput, 422)
    answer(RequestValidationError, 422, "Something in that request does not make sense.")
    answer(TooBig, 413, "This file is over 5 MB, which is more than we accept.")
    answer(psycopg.OperationalError, 503, "Postgres is not answering. Is it running?")
    answer(psycopg.errors.UndefinedTable, 503, setup)
    answer(psycopg.errors.UndefinedColumn, 503, setup)

    @app.exception_handler(HTTPException)
    def not_there(_: Request, error: HTTPException) -> JSONResponse:
        return _error(error.status_code, "There is nothing here.")

    @app.exception_handler(psycopg.Error)
    def database(_: Request, error: Exception) -> JSONResponse:
        # Only the kind of error is logged: its text can quote an invoice.
        print(f"Postgres refused something: {type(error).__name__}", file=sys.stderr)
        return _error(500, "Postgres refused that, and nothing was saved.")


def _error(status: int, sentence: str) -> JSONResponse:
    return JSONResponse({"error": sentence}, status)
