CREATE TABLE carriers (
    id           text PRIMARY KEY,
    name         text NOT NULL,
    bank_account text
);

-- How each carrier names its columns and writes dates and amounts.
CREATE TABLE column_maps (
    carrier_id   text PRIMARY KEY REFERENCES carriers,
    columns      jsonb NOT NULL,
    date_order   text CHECK (date_order IN ('dmy', 'mdy', 'ymd')),
    decimal_mark text NOT NULL CHECK (decimal_mark IN ('.', ',')),
    delimiter    text NOT NULL,
    encoding     text NOT NULL
);

CREATE TABLE shipments (
    ref          text PRIMARY KEY CHECK (ref = upper(ref)),
    carrier_id   text NOT NULL REFERENCES carriers,
    agreed_price numeric(14, 2) NOT NULL,
    currency     text NOT NULL
);

-- The file exactly as it came, kept once however often it is sent.
CREATE TABLE originals (
    fingerprint text PRIMARY KEY,
    content     bytea NOT NULL
);

-- Each arrival of a file. carrier_id is what the sender claimed, so it may be unknown.
CREATE TABLE files (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name        text NOT NULL,
    carrier_id  text NOT NULL,
    fingerprint text NOT NULL REFERENCES originals,
    received_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE invoices (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    carrier_id   text NOT NULL REFERENCES carriers,
    number       text NOT NULL,
    number_key   text NOT NULL,
    issued_on    date NOT NULL,
    currency     text NOT NULL,
    subtotal     numeric(14, 2) NOT NULL,
    tax          numeric(14, 2) NOT NULL,
    total        numeric(14, 2) NOT NULL CHECK (total = subtotal + tax),
    bank_account text,
    replaced_by  bigint REFERENCES invoices,
    loaded_at    timestamptz NOT NULL DEFAULT now()
);

-- The second guard against loading one invoice twice. The first is the lock per carrier.
CREATE UNIQUE INDEX one_active_invoice_per_number
    ON invoices (carrier_id, number_key) WHERE replaced_by IS NULL;

CREATE TABLE invoice_lines (
    invoice_id   bigint NOT NULL REFERENCES invoices,
    position     integer NOT NULL,
    shipment_ref text NOT NULL,
    shipment_key text NOT NULL,
    description  text NOT NULL,
    amount       numeric(14, 2) NOT NULL,
    PRIMARY KEY (invoice_id, position)
);
CREATE INDEX invoice_lines_by_shipment ON invoice_lines (shipment_key);

-- One row for every document in every file, whatever happened to it.
CREATE TABLE documents (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    file_id      bigint NOT NULL REFERENCES files,
    position     integer NOT NULL,
    outcome      text NOT NULL
                 CHECK (outcome IN ('loaded', 'needs_person', 'duplicate', 'rejected')),
    reasons      jsonb NOT NULL,
    was_read     jsonb NOT NULL,
    invoice_id   bigint REFERENCES invoices,
    duplicate_of bigint REFERENCES invoices,
    UNIQUE (file_id, position),
    CHECK ((outcome = 'loaded') = (invoice_id IS NOT NULL)),
    CHECK ((outcome = 'duplicate') = (duplicate_of IS NOT NULL))
);
