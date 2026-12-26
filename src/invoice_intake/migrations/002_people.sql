-- The map a file was read with, so the original can be read the same way again.
ALTER TABLE files ADD COLUMN column_map jsonb;
UPDATE files SET column_map = jsonb_build_object(
    'columns', columns, 'date_order', date_order, 'decimal_mark', decimal_mark,
    'delimiter', delimiter, 'encoding', encoding)
FROM column_maps WHERE column_maps.carrier_id = files.carrier_id;

-- A file can be read again with a better map. Only its latest attempt counts.
ALTER TABLE files ADD COLUMN attempt integer NOT NULL DEFAULT 1;
ALTER TABLE documents ADD COLUMN attempt integer NOT NULL DEFAULT 1;
ALTER TABLE documents DROP CONSTRAINT documents_file_id_position_key;
ALTER TABLE documents ADD UNIQUE (file_id, attempt, position);

-- Goes up with every decision, so an old browser tab cannot overwrite a newer one.
ALTER TABLE documents ADD COLUMN version integer NOT NULL DEFAULT 1;

CREATE VIEW current_documents AS
    SELECT documents.*, files.carrier_id, files.name AS file_name, files.received_at
    FROM documents JOIN files ON files.id = file_id AND files.attempt = documents.attempt;

-- What a person did. documents.was_read is never changed.
CREATE TABLE decisions (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    document_id bigint NOT NULL REFERENCES documents,
    action      text NOT NULL
                CHECK (action IN ('loaded', 'duplicate', 'rejected', 'read_again')),
    changes     jsonb NOT NULL, -- [{"field", "from", "to"}]
    accepted    jsonb NOT NULL, -- the reasons a person accepted
    note        text NOT NULL,
    decided_at  timestamptz NOT NULL DEFAULT now()
);
