-- What an AI assistant may see. Its login can read the seven views at the end and no table, so
-- the accounts we know stay hidden whatever the program that uses the login asks for.
--
-- Which carriers, and whether prices, is up to that program. It sets two values at the start of
-- each transaction, and without them there are no rows and no prices:
--   assistant.carriers  * for every carrier, or a JSON list of carrier ids
--   assistant.prices    yes, or anything else for no prices
CREATE SCHEMA assistant;


-- Helpers. The login has to be allowed to call what its views call, so none of them reads a
-- table. Written as RETURN, they are tied to what they mean now, whatever a caller sets later.

CREATE FUNCTION assistant.may_see(carrier_id text) RETURNS boolean STABLE
RETURN CASE current_setting('assistant.carriers', true)
    WHEN '*' THEN true
    -- What an earlier transaction on the same connection leaves behind. It is not JSON.
    WHEN '' THEN false
    -- A ? also finds the names in {"acme": 1}, so anything but a list is refused first.
    -- Never set gives NULL, which ends here as false.
    ELSE coalesce(
        jsonb_typeof(current_setting('assistant.carriers', true)::jsonb) = 'array'
        AND current_setting('assistant.carriers', true)::jsonb ? carrier_id,
        false)
END;

CREATE FUNCTION assistant.may_see_prices() RETURNS boolean STABLE
RETURN coalesce(current_setting('assistant.prices', true) = 'yes', false);

CREATE FUNCTION assistant.price(amount numeric) RETURNS numeric STABLE
RETURN CASE WHEN assistant.may_see_prices() THEN amount END;

-- Only letters and digits, so that spaces, dashes and small letters make no difference.
-- NFKC turns look-alikes such as full width letters into the plain ones.
CREATE FUNCTION assistant.plain(written text) RETURNS text IMMUTABLE
RETURN upper(regexp_replace(normalize(written, NFKC), '[^A-Za-z0-9]', '', 'g'));

-- True for a text with a known account in it, or something shaped like an IBAN: two letters,
-- two digits, and at least eleven more. Digits in two of those places keep out most words.
-- The accounts come as LIKE patterns, because Postgres compares a whole list of those quickly.
CREATE FUNCTION assistant.holds_account(written text, accounts text[]) RETURNS boolean IMMUTABLE
RETURN assistant.plain(written) LIKE ANY (accounts)
    OR assistant.plain(written) ~ '[A-Z]{2}[0-9]{2}[A-Z0-9]{7}[0-9][A-Z0-9]{2}[0-9]';

-- Shorter ones, or ones without a digit, would hide ordinary words and numbers.
CREATE FUNCTION assistant.is_account(plain_account text) RETURNS boolean IMMUTABLE
RETURN length(plain_account) >= 8 AND plain_account ~ '[0-9]';

CREATE FUNCTION assistant.masked(written text, accounts text[]) RETURNS text IMMUTABLE
RETURN CASE WHEN assistant.holds_account(written, accounts) THEN '(hidden)' ELSE written END;

-- Text that a carrier wrote. Masked first, because half an account is no longer recognised.
CREATE FUNCTION assistant.carrier_text(written text, longest integer, accounts text[])
RETURNS text IMMUTABLE
RETURN left(assistant.masked(written, accounts), longest);


-- What someone without prices reads instead of a message, because messages can hold amounts.
CREATE TABLE assistant.reason_sentences (
    code     text PRIMARY KEY,
    sentence text NOT NULL
);
INSERT INTO assistant.reason_sentences VALUES
    ('missing_field', 'Something that every invoice needs is missing.'),
    ('bad_value', 'A value cannot be right or cannot be read.'),
    ('ambiguous_date', 'The date can be read in two ways.'),
    ('lines_do_not_add_up', 'The lines do not add up to the subtotal.'),
    ('total_does_not_add_up', 'The subtotal and tax do not add up to the total.'),
    ('carrier_unknown', 'We do not know this carrier.'),
    ('no_column_map', 'We do not know yet how to read this file.'),
    ('date_in_future', 'The invoice date is in the future.'),
    ('shipment_unknown', 'We do not have one of the shipments.'),
    ('shipment_of_other_carrier', 'One of the shipments belongs to another carrier.'),
    ('shipment_already_billed', 'One of the shipments was already billed.'),
    ('price_differs', 'A line does not charge the price we agreed.'),
    ('bank_changed', 'The bank details are not the ones we have on file.'),
    ('bank_unread', 'The bank details could not be read.'),
    ('credit_note', 'This is a credit note.'),
    ('same_number_different_content',
     'We already have an invoice with this number, and it is not the same.'),
    ('unreadable_file', 'The file cannot be read.'),
    ('empty_file', 'There are no invoices in the file.');

CREATE TABLE assistant.suggestions (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    document_id  bigint NOT NULL REFERENCES public.documents,
    action       text NOT NULL CHECK (action IN ('accept', 'reject')),
    why          text NOT NULL CHECK (btrim(why) <> '' AND length(why) <= 300),
    person_id    text NOT NULL CHECK (btrim(person_id) <> ''),
    person_name  text NOT NULL CHECK (btrim(person_name) <> ''),
    suggested_at timestamptz NOT NULL DEFAULT now()
);


-- Behind the scenes. The login may not read these.

-- The two lists of accounts are MATERIALIZED, so that Postgres makes each of them once for a
-- question. Otherwise it may make them again for every document, and then a list takes seconds.

-- One row. Accounts that we put on file, or that came with an invoice we loaded.
CREATE VIEW assistant.accounts_known_everywhere AS
    WITH known AS (
        SELECT assistant.plain(bank_account) AS account FROM public.carriers
        UNION
        SELECT assistant.plain(bank_account) FROM public.invoices
        UNION
        -- Also the long number on its own, because people leave out the letters in front.
        SELECT run[1]
        FROM public.carriers
             CROSS JOIN regexp_matches(assistant.plain(bank_account), '[0-9]{8,}', 'g') AS run
    ), listed AS MATERIALIZED (
        SELECT coalesce(array_agg('%' || account || '%'), '{}') AS accounts
        FROM known WHERE assistant.is_account(account)
    )
    SELECT accounts FROM listed;

-- One row for each carrier. These only count for its own documents. Otherwise a carrier could
-- send a shipment number as its account, and hide that shipment and the invoice that bills it.
CREATE VIEW assistant.accounts_sent_by_carrier AS
    WITH sent AS (
        SELECT files.carrier_id, assistant.plain(was_read ->> 'bank_account') AS account
        FROM public.documents JOIN public.files ON files.id = file_id
        UNION
        SELECT files.carrier_id, assistant.plain(typed.account)
        FROM public.decisions
             JOIN public.documents ON documents.id = document_id
             JOIN public.files ON files.id = file_id
             CROSS JOIN jsonb_array_elements(changes) AS change
             CROSS JOIN LATERAL (VALUES (change ->> 'from'), (change ->> 'to')) AS typed (account)
        WHERE change ->> 'field' = 'bank_account'
    ), listed AS MATERIALIZED (
        SELECT carrier_id, array_agg('%' || account || '%') AS accounts
        FROM sent WHERE assistant.is_account(account) GROUP BY carrier_id
    )
    SELECT carrier_id, accounts FROM listed;

-- The latest reading of each file, for the carriers this person may see. was_read is empty when
-- it may not be shown: its columns moved, or a person corrected it and the invoice has the values.
CREATE VIEW assistant.visible_documents AS
    SELECT id, position, outcome, carrier_id, file_name, received_at, reasons,
           invoice_id, duplicate_of, values_hidden,
           CASE WHEN invoice_id IS NULL AND NOT values_hidden THEN was_read END AS was_read,
           everywhere.accounts || sent.accounts AS accounts
    FROM (SELECT *, invoice_id IS NULL AND reasons @> '[{"field": "columns"}]' AS values_hidden
          FROM public.current_documents) AS latest
         CROSS JOIN assistant.accounts_known_everywhere AS everywhere
         LEFT JOIN assistant.accounts_sent_by_carrier AS sent USING (carrier_id)
    WHERE assistant.may_see(carrier_id);

-- Without the accounts that were only sent, so that no file can hide an invoice we loaded.
CREATE VIEW assistant.visible_invoices AS
    SELECT invoices.*, everywhere.accounts
    FROM public.invoices CROSS JOIN assistant.accounts_known_everywhere AS everywhere
    WHERE assistant.may_see(carrier_id);


-- What the login may read. Every column is named, so a new one stays hidden until someone adds
-- it here. security_barrier makes Postgres apply our filter before anything a query brings.

CREATE VIEW assistant.carriers WITH (security_barrier) AS
    SELECT id, name FROM public.carriers WHERE assistant.may_see(id);

CREATE VIEW assistant.documents WITH (security_barrier) AS
    SELECT documents.id,
           outcome,
           CASE WHEN carriers.id IS NULL
                THEN assistant.carrier_text(documents.carrier_id, 60, accounts)
                ELSE documents.carrier_id END AS carrier_id,
           carriers.id IS NOT NULL AS carrier_known,
           assistant.carrier_text(
               coalesce(invoices.number, was_read ->> 'number'), 60, accounts) AS number,
           coalesce(invoices.issued_on, (was_read ->> 'issued_on')::date) AS issued_on,
           assistant.carrier_text(
               coalesce(invoices.currency, was_read ->> 'currency'), 60, accounts) AS currency,
           assistant.price(
               coalesce(invoices.subtotal, (was_read ->> 'subtotal')::numeric)) AS subtotal,
           assistant.price(coalesce(invoices.tax, (was_read ->> 'tax')::numeric)) AS tax,
           assistant.price(coalesce(invoices.total, (was_read ->> 'total')::numeric)) AS total,
           assistant.carrier_text(file_name, 60, accounts) AS file_name,
           received_at,
           invoice_id,
           duplicate_of,
           documents.id IN (SELECT document_id FROM public.decisions
                            WHERE changes <> '[]') AS was_corrected,
           values_hidden
    FROM assistant.visible_documents AS documents
         LEFT JOIN public.carriers ON carriers.id = documents.carrier_id
         LEFT JOIN public.invoices ON invoices.id = invoice_id;

CREATE VIEW assistant.document_lines WITH (security_barrier) AS
    SELECT documents.id AS document_id,
           lines.position,
           assistant.carrier_text(lines.shipment, 60, accounts) AS shipment,
           assistant.price(lines.amount) AS amount
    FROM assistant.visible_documents AS documents
         CROSS JOIN LATERAL (
             SELECT position, shipment_ref AS shipment, amount
             FROM public.invoice_lines WHERE invoice_lines.invoice_id = documents.invoice_id
             UNION ALL
             SELECT place, line ->> 'shipment_ref', (line ->> 'amount')::numeric
             FROM jsonb_array_elements(was_read -> 'lines') WITH ORDINALITY AS read (line, place)
         ) AS lines;

CREATE VIEW assistant.document_reasons WITH (security_barrier) AS
    SELECT documents.id AS document_id,
           place AS position,
           reason ->> 'code' AS code,
           CASE WHEN NOT assistant.may_see_prices()
                THEN coalesce(sentence, 'This has to be looked at by a person.')
                -- Only our own words, amounts and currency codes. "Line 12 charges 120.00"
                -- would look like an IBAN.
                WHEN reason ->> 'code' = 'price_differs' THEN reason ->> 'message'
                ELSE assistant.carrier_text(reason ->> 'message', 300, accounts) END AS message,
           reason ->> 'field' AS field,
           (reason ->> 'may_accept')::boolean AS may_accept
    FROM assistant.visible_documents AS documents
         CROSS JOIN jsonb_array_elements(reasons) WITH ORDINALITY AS found (reason, place)
         LEFT JOIN assistant.reason_sentences ON code = reason ->> 'code';

-- number_key and shipment_key are for searching, so they are masked but not cut.
CREATE VIEW assistant.invoices WITH (security_barrier) AS
    SELECT id,
           carrier_id,
           assistant.carrier_text(number, 60, accounts) AS number,
           assistant.masked(number_key, accounts) AS number_key,
           issued_on,
           assistant.carrier_text(currency, 60, accounts) AS currency,
           assistant.price(subtotal) AS subtotal,
           assistant.price(tax) AS tax,
           assistant.price(total) AS total,
           replaced_by,
           loaded_at
    FROM assistant.visible_invoices;

CREATE VIEW assistant.invoice_lines WITH (security_barrier) AS
    SELECT invoice_id,
           position,
           assistant.carrier_text(shipment_ref, 60, accounts) AS shipment,
           assistant.masked(shipment_key, accounts) AS shipment_key,
           assistant.price(amount) AS amount
    FROM public.invoice_lines JOIN assistant.visible_invoices ON visible_invoices.id = invoice_id;

-- A shipment shows when its carrier may be seen, or when an invoice that may be seen bills it.
-- billed_by_another says that an invoice this person may not see bills it, and nothing more.
-- ref is masked but not cut: a cut one would not be found, and look as if it was never billed.
CREATE VIEW assistant.shipments WITH (security_barrier) AS
    WITH billed AS (
        SELECT shipment_key,
               array_agg(DISTINCT visible.id) FILTER (WHERE visible.id IS NOT NULL) AS billed_on,
               bool_or(visible.id IS NULL) AS by_another
        FROM public.invoice_lines
             JOIN public.invoices ON invoices.id = invoice_id AND invoices.replaced_by IS NULL
             LEFT JOIN assistant.visible_invoices AS visible ON visible.id = invoice_id
        GROUP BY shipment_key
    )
    SELECT assistant.masked(coalesce(ref, shipment_key), accounts) AS ref,
           ref IS NOT NULL AS known,
           CASE WHEN assistant.may_see(carrier_id) THEN carrier_id END AS carrier_id,
           CASE WHEN assistant.may_see(carrier_id)
                THEN assistant.price(agreed_price) END AS agreed_price,
           CASE WHEN assistant.may_see(carrier_id) THEN currency END AS currency,
           coalesce(billed_on, '{}') AS billed_on,
           coalesce(by_another, false) AS billed_by_another
    FROM public.shipments
         FULL JOIN billed ON shipment_key = ref
         CROSS JOIN assistant.accounts_known_everywhere
    WHERE (ref IS NOT NULL AND assistant.may_see(carrier_id)) OR billed_on IS NOT NULL;
