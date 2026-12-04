-- Label Exporter: per-product box size.
--
-- per_box = how many products share one box label. NULL means the default (7,
-- the TAB/CAP box capacity); 1 means "single product box" (one label, one
-- product). Chosen in the review grid and honoured by Assign Locations.
--
-- Idempotent: guarded by COL_LENGTH, so ensure_schema() can run it every startup.

IF COL_LENGTH('dbo.label_review', 'per_box') IS NULL
BEGIN
    ALTER TABLE dbo.label_review ADD per_box TINYINT NULL;
END
