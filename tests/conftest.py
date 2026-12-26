import os
from collections.abc import Iterator

import pytest

from evaluation.scratch_db import open_empty
from invoice_intake.store import Connection, migrate

TEST_URL = os.environ.get("INVOICE_INTAKE_TEST_URL", "postgresql://localhost/invoice_intake_test")


@pytest.fixture
def conn() -> Iterator[Connection]:
    connection = open_empty(TEST_URL, "invoice_intake_test")
    migrate(connection)
    with connection:
        yield connection
