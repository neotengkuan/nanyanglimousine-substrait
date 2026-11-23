-- Retention for customer memory.
--
-- The rule is inactivity, not age: a row a customer keeps using should not be deleted
-- just because it was created long ago. last_used_at is therefore its own column, set
-- whenever a known number looks up its memory.
--
-- Single-clause statements only: OceanBase rejects combined multi-clause ALTERs.

ALTER TABLE customer_memory ADD COLUMN last_used_at DATETIME NULL;

-- Existing rows were used at least when they were last written.
UPDATE customer_memory SET last_used_at = updated_at WHERE last_used_at IS NULL;

-- Retention sweeps scan by this column.
CREATE INDEX ix_customer_memory_last_used ON customer_memory (last_used_at);