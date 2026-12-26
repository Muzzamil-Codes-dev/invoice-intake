-- To find earlier arrivals of the same file.
CREATE INDEX files_by_fingerprint ON files (fingerprint);
