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

-- An amount that a carrier wrote. price() is for our own.
CREATE FUNCTION assistant.carrier_price(amount numeric, accounts text[]) RETURNS numeric STABLE
RETURN CASE WHEN NOT assistant.holds_known_account(amount::text, accounts)
            THEN assistant.price(amount) END;


-- 2. The price we agreed with another carrier. A carrier can bill one shipment of another at
-- many prices, and the only line without the reason "price_differs" is then the right one. So
-- that reason is only for someone who may see the price itself.

CREATE FUNCTION assistant.may_see_everything() RETURNS boolean STABLE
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
           assistant.carrier_price(
               coalesce(invoices.subtotal, (was_read ->> 'subtotal')::numeric), accounts
           ) AS subtotal,
           assistant.carrier_price(
               coalesce(invoices.tax, (was_read ->> 'tax')::numeric), accounts) AS tax,
           assistant.carrier_price(
               coalesce(invoices.total, (was_read ->> 'total')::numeric), accounts) AS total,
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

CREATE OR REPLACE VIEW assistant.document_lines WITH (security_barrier) AS
    SELECT documents.id AS document_id,
           lines.position,
           assistant.carrier_text(lines.shipment, 60, accounts) AS shipment,
           assistant.carrier_price(lines.amount, accounts) AS amount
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
           place AS position,
           reason ->> 'code' AS code,
           CASE WHEN NOT assistant.may_see_prices()
                THEN coalesce(sentence, 'This has to be looked at by a person.')
                -- Only our own words, amounts and currency codes. "Line 12 charges 120.00"
                -- would look like an IBAN, so only the accounts we know are looked for.
                WHEN reason ->> 'code' = 'price_differs'
                THEN CASE WHEN assistant.holds_known_account(reason ->> 'message', accounts)
                          THEN '(hidden)' ELSE reason ->> 'message' END
                ELSE assistant.carrier_text(reason ->> 'message', 300, accounts) END AS message,
           reason ->> 'field' AS field,
           (reason ->> 'may_accept')::boolean AS may_accept
    FROM assistant.visible_documents AS documents
         CROSS JOIN jsonb_array_elements(reasons) WITH ORDINALITY AS found (reason, place)
         LEFT JOIN assistant.reason_sentences ON code = reason ->> 'code'
    -- A message about a carrier's own shipment names the price. Any other is about someone else's.
    WHERE reason ->> 'code' <> 'price_differs'
       OR reason ->> 'message' LIKE '%, but the agreed price is %'
       OR assistant.may_see_everything();

CREATE OR REPLACE VIEW assistant.invoices WITH (security_barrier) AS
    SELECT id,
           carrier_id,
           assistant.carrier_text(number, 60, accounts) AS number,
           assistant.masked(number_key, accounts) AS number_key,
           issued_on,
           assistant.carrier_text(currency, 60, accounts) AS currency,
           assistant.carrier_price(subtotal, accounts) AS subtotal,
           assistant.carrier_price(tax, accounts) AS tax,
           assistant.carrier_price(total, accounts) AS total,
           replaced_by,
           loaded_at
    FROM assistant.visible_invoices;

CREATE OR REPLACE VIEW assistant.invoice_lines WITH (security_barrier) AS
    SELECT invoice_id,
           position,
           assistant.carrier_text(shipment_ref, 60, accounts) AS shipment,
           assistant.masked(shipment_key, accounts) AS shipment_key,
           assistant.carrier_price(amount, accounts) AS amount
    FROM public.invoice_lines JOIN assistant.visible_invoices ON visible_invoices.id = invoice_id;
