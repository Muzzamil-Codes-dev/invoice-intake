-- The same answers in about half the time. Every account we know has at least 8 characters, and
-- an IBAN has more, so a shorter text can hold neither. Without this, even "EUR" is compared
-- with every account there is.
--
-- Counted after plain(), because that is the text the accounts are compared with. The 8 is the
-- one in is_account(): when that goes down, this has to go down too.
CREATE OR REPLACE FUNCTION assistant.holds_account(written text, accounts text[])
RETURNS boolean IMMUTABLE
RETURN length(assistant.plain(written)) >= 8
    AND (assistant.plain(written) LIKE ANY (accounts)
         OR assistant.plain(written) ~ '[A-Z]{2}[0-9]{2}[A-Z0-9]{7}[0-9][A-Z0-9]{2}[0-9]');
