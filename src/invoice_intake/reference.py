"""Loads carriers, column maps and shipments from a JSON file, for the demo and the evaluation."""

import json
from decimal import Decimal
from pathlib import Path

from invoice_intake.csv_reader import ColumnMap
from invoice_intake.store import Store


def save_reference(store: Store, path: Path) -> None:
    reference = json.loads(path.read_text(encoding="utf-8"))
    for carrier in reference["carriers"]:
        column_map = ColumnMap(**carrier["column_map"]) if carrier["column_map"] else None
        store.save_carrier(carrier["id"], carrier["name"], carrier["bank_account"], column_map)
    for shipment in reference["shipments"]:
        store.save_shipment(
            shipment["ref"],
            shipment["carrier_id"],
            Decimal(shipment["agreed_price"]),
            shipment["currency"],
        )
