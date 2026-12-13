-- Invoice PDFs kept in S3 (ADR 0084). One file per invoice state (issued, then paid); these columns say which one is stored and where.
-- A row whose pdf_status differs from its status is picked up by the web scheduler's sweep. Grants are unchanged (table-level).
ALTER TABLE invoices ADD COLUMN IF NOT EXISTS pdf_key text;
ALTER TABLE invoices ADD COLUMN IF NOT EXISTS pdf_status text;
ALTER TABLE invoices ADD COLUMN IF NOT EXISTS pdf_stored_at timestamptz;
CREATE INDEX IF NOT EXISTS invoices_pdf_pending_idx ON invoices (issued_at) WHERE pdf_status IS DISTINCT FROM status;
