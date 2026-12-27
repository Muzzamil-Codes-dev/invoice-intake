-- What an attack on the assistant's server found. The columns of the views stay the same.


-- 1. An account typed where an amount belongs. It has only digits then, so it can be one.

-- NFKD instead of NFKC also takes the accents off letters, and they are dropped below.
CREATE OR REPLACE FUNCTION assistant.plain(written text) RETURNS text IMMUTABLE
RETURN upper(regexp_replace(normalize(written, NFKD), '[^A-Za-z0-9]', '', 'g'));

-- Every account we know has at least 8 characters, so a shorter text cannot hold one. Skipping
-- those halves the time. The 8 is the one in is_account().
CREATE FUNCTION assistant.holds_known_account(written text, accounts text[])
RETURNS boolean IMMUTABLE
RETURN length(assistant.plain(written)) >= 8 AND assistant.plain(written) LIKE ANY (accounts);

CREATE OR REPLACE FUNCTION assistant.holds_account(written text, accounts text[])
RETURNS boolean IMMUTABLE
RETURN assistant.holds_known_account(written, accounts)
    OR assistant.plain(written) ~ '[A-Z]{2}[0-9]{2}[A-Z0-9]{7}[0-9][A-Z0-9]{2}[0-9]';

-- An amount has only digits, so it is only compared with the accounts that have only digits. Those
-- get a list of their own, "numbers", because comparing with all of them takes too long.

-- Not one like 00000001, which people type when they have none. Nearly every amount would hold it.
CREATE FUNCTION assistant.fits_an_amount(account text) RETURNS boolean IMMUTABLE
RETURN account !~ '[A-Z]' AND length(ltrim(account, '0')) >= 5;

CREATE OR REPLACE VIEW assistant.accounts_known_everywhere AS
    WITH known AS (
        -- Only the long number, because people leave out the letters in front. A text with the
        -- whole account has the number in it too, and a shorter list is a faster one.
        SELECT assistant.plain(bank_account) AS account
        FROM public.carriers WHERE assistant.plain(bank_account) !~ '[0-9]{8}'
        UNION
        SELECT assistant.plain(bank_account) FROM public.invoices
        UNION
        SELECT run[1]
        FROM public.carriers
             CROSS JOIN regexp_matches(assistant.plain(bank_account), '[0-9]{8,}', 'g') AS run
    ), listed AS MATERIALIZED (
        SELECT coalesce(array_agg('%' || account || '%'), '{}') AS accounts,
               coalesce(array_agg('%' || account || '%')
                        FILTER (WHERE assistant.fits_an_amount(account)), '{}') AS numbers
        FROM known WHERE assistant.is_account(account)
    )
    SELECT accounts, numbers FROM listed;

CREATE OR REPLACE VIEW assistant.accounts_sent_by_carrier AS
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
        SELECT carrier_id, array_agg('%' || account || '%') AS accounts,
               array_agg('%' || account || '%')
                   FILTER (WHERE assistant.fits_an_amount(account)) AS numbers
        FROM sent WHERE assistant.is_account(account) GROUP BY carrier_id
    )
    SELECT carrier_id, accounts, numbers FROM listed;

CREATE OR REPLACE VIEW assistant.visible_documents AS
    SELECT id, position, outcome, carrier_id, file_name, received_at, reasons,
           invoice_id, duplicate_of, values_hidden,
           CASE WHEN invoice_id IS NULL AND NOT values_hidden THEN was_read END AS was_read,
           everywhere.accounts || sent.accounts AS accounts,
           everywhere.numbers || sent.numbers AS numbers
    FROM (SELECT *, invoice_id IS NULL AND reasons @> '[{"field": "columns"}]' AS values_hidden
          FROM public.current_documents) AS latest
         CROSS JOIN assistant.accounts_known_everywhere AS everywhere
         LEFT JOIN assistant.accounts_sent_by_carrier AS sent USING (carrier_id)
    WHERE assistant.may_see(carrier_id);

CREATE OR REPLACE VIEW assistant.visible_invoices AS
    SELECT invoices.*, everywhere.accounts, everywhere.numbers
    FROM public.invoices CROSS JOIN assistant.accounts_known_everywhere AS everywhere
    WHERE assistant.may_see(carrier_id);

-- An amount has no zeros in front, and an account can start with some. So they are put back
-- before the two are compared: 1234.56 becomes 000000001234.56, which holds 00123456.
CREATE FUNCTION assistant.with_zeros(message text) RETURNS text IMMUTABLE
RETURN regexp_replace(message, '[0-9][0-9,]*\.[0-9]{2}', '00000000\&', 'g');

-- With a word between them, or two amounts could look like one long number.
-- An amount of 0 holds none, and leaving it out saves time.
CREATE FUNCTION assistant.amounts_hold_account(amounts numeric[], numbers text[])
RETURNS boolean IMMUTABLE
RETURN assistant.holds_known_account(
    assistant.with_zeros(array_to_string(array_remove(amounts, 0)::numeric(30, 2)[], ' and ')), numbers);


-- 2. The price we agreed with another carrier. A carrier can bill one shipment of another at
-- many prices, and the only line without the reason "price_differs" is then the right one. So
-- that reason is only for someone who may see the price itself.

CREATE FUNCTION assistant.may_see_all_prices() RETURNS boolean STABLE
RETURN assistant.may_see_prices()
   AND coalesce(current_setting('assistant.carriers', true) = '*', false);


CREATE OR REPLACE VIEW assistant.documents WITH (security_barrier) AS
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
           CASE WHEN NOT hidden THEN assistant.price(amounts[1]) END AS subtotal,
           CASE WHEN NOT hidden THEN assistant.price(amounts[2]) END AS tax,
           CASE WHEN NOT hidden THEN assistant.price(amounts[3]) END AS total,
           assistant.carrier_text(file_name, 60, accounts) AS file_name,
           received_at,
           invoice_id,
           duplicate_of,
           documents.id IN (SELECT document_id FROM public.decisions
                            WHERE changes <> '[]') AS was_corrected,
           values_hidden
    FROM assistant.visible_documents AS documents
         LEFT JOIN public.carriers ON carriers.id = documents.carrier_id
         LEFT JOIN public.invoices ON invoices.id = invoice_id
         CROSS JOIN LATERAL (SELECT ARRAY[
             coalesce(invoices.subtotal, (was_read ->> 'subtotal')::numeric),
             coalesce(invoices.tax, (was_read ->> 'tax')::numeric),
             coalesce(invoices.total, (was_read ->> 'total')::numeric)] AS amounts) AS written
         -- All three or none, because two of them give the third. OFFSET 0 makes Postgres
         -- compare once for a row and not once for each column, which is slow.
         CROSS JOIN LATERAL (
             SELECT coalesce(assistant.amounts_hold_account(amounts, numbers), false) AS hidden
             OFFSET 0) AS compared;

CREATE OR REPLACE VIEW assistant.document_lines WITH (security_barrier) AS
    SELECT documents.id AS document_id,
           lines.position,
           assistant.carrier_text(lines.shipment, 60, accounts) AS shipment,
           CASE WHEN NOT coalesce(
               assistant.amounts_hold_account(ARRAY[lines.amount], numbers), false)
                THEN assistant.price(lines.amount) END AS amount
    FROM assistant.visible_documents AS documents
         CROSS JOIN LATERAL (
             SELECT position, shipment_ref AS shipment, amount
             FROM public.invoice_lines WHERE invoice_lines.invoice_id = documents.invoice_id
             UNION ALL
             SELECT place, line ->> 'shipment_ref', (line ->> 'amount')::numeric
             FROM jsonb_array_elements(was_read -> 'lines') WITH ORDINALITY AS read (line, place)
         ) AS lines;

CREATE OR REPLACE VIEW assistant.document_reasons WITH (security_barrier) AS
    SELECT documents.id AS document_id,
           -- Counted after the WHERE, so nothing shows that a reason was left out.
           row_number() OVER (PARTITION BY documents.id ORDER BY place) AS position,
           reason ->> 'code' AS code,
           CASE WHEN NOT assistant.may_see_prices()
                THEN coalesce(sentence, 'This has to be looked at by a person.')
                WHEN assistant.holds_known_account(
                    assistant.with_zeros(reason ->> 'message'), numbers) THEN '(hidden)'
                -- Only our own words, amounts and currency codes. "Line 12 charges 120.00"
                -- would look like an IBAN.
                WHEN reason ->> 'code' = 'price_differs' THEN reason ->> 'message'
                ELSE assistant.carrier_text(reason ->> 'message', 300, accounts) END AS message,
           reason ->> 'field' AS field,
           (reason ->> 'may_accept')::boolean AS may_accept
    FROM assistant.visible_documents AS documents
         CROSS JOIN jsonb_array_elements(reasons) WITH ORDINALITY AS found (reason, place)
         LEFT JOIN assistant.reason_sentences ON code = reason ->> 'code'
    -- A message about a carrier's own shipment names the price. Any other is about someone else's.
    WHERE reason ->> 'code' <> 'price_differs'
       OR reason ->> 'message' LIKE '%, but the agreed price is %'
       OR assistant.may_see_all_prices();

CREATE OR REPLACE VIEW assistant.invoices WITH (security_barrier) AS
    SELECT id,
           carrier_id,
           assistant.carrier_text(number, 60, accounts) AS number,
           assistant.masked(number_key, accounts) AS number_key,
           issued_on,
           assistant.carrier_text(currency, 60, accounts) AS currency,
           CASE WHEN NOT hidden THEN assistant.price(subtotal) END AS subtotal,
           CASE WHEN NOT hidden THEN assistant.price(tax) END AS tax,
           CASE WHEN NOT hidden THEN assistant.price(total) END AS total,
           replaced_by,
           loaded_at
    FROM assistant.visible_invoices
         CROSS JOIN LATERAL (
             SELECT assistant.amounts_hold_account(ARRAY[subtotal, tax, total], numbers) AS hidden
             OFFSET 0) AS compared;

CREATE OR REPLACE VIEW assistant.invoice_lines WITH (security_barrier) AS
    SELECT invoice_id,
           position,
           assistant.carrier_text(shipment_ref, 60, accounts) AS shipment,
           assistant.masked(shipment_key, accounts) AS shipment_key,
           CASE WHEN NOT assistant.amounts_hold_account(ARRAY[amount], numbers)
                THEN assistant.price(amount) END AS amount
    FROM public.invoice_lines JOIN assistant.visible_invoices ON visible_invoices.id = invoice_id;
