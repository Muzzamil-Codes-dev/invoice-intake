-- PDFs and emails. A model says once where the values are, and its answers stay with the file,
-- because the original is read again each time somebody opens it.
ALTER TABLE files ADD COLUMN kind text NOT NULL DEFAULT 'csv'
    CHECK (kind IN ('csv', 'pdf', 'email'));

-- One entry for each part of the file, or null for a part that no model had to read:
-- {"reader", "answer", "problem", "input_tokens", "output_tokens"}
ALTER TABLE files ADD COLUMN answers jsonb NOT NULL DEFAULT '[]';

INSERT INTO assistant.reason_sentences VALUES
    ('not_read', 'We could not read an invoice from this PDF or email.'),
    ('also_says', 'The PDF or email also says something that does not fit this invoice.');
