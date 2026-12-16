/* Tenant Analysis - Products.DoNotCheckCostInBill joins the sync (idempotent; run on every HO's NEXORA_PLATFORM).
   Yes = the billing software lets the item be sold below its cost. Staff switch it on just before billing a loss
   (NMV, Dec 2026: 62 times in 12 months, never switched back). is_hash = 1 so existing rows re-upload once and the
   column is filled on the next sync cycle. */
SET NOCOUNT ON;

DECLARE @pr uniqueidentifier = (SELECT TOP 1 sync_table_id FROM sync.sync_table_master WHERE LTRIM(RTRIM(table_name)) = 'Products');
IF @pr IS NOT NULL
INSERT INTO sync.sync_column_mapping
    (mapping_id, sync_table_id, table_name, column_name, data_type, is_selected, is_pk, is_hash, is_watermark, column_order, created_at)
SELECT NEWID(), @pr, 'Products', c.column_name, c.data_type, 1, 0, 1, 0,
       (SELECT ISNULL(MAX(column_order), 0) FROM sync.sync_column_mapping WHERE sync_table_id = @pr) + 1, GETDATE()
FROM sync.sync_schema_catalog c
WHERE c.table_name = 'Products' AND c.is_active = 1 AND c.column_name = 'DoNotCheckCostInBill'
  AND NOT EXISTS (SELECT 1 FROM sync.sync_column_mapping m WHERE m.sync_table_id = @pr AND m.column_name = c.column_name);

SELECT 'Products DoNotCheckCostInBill mapped' AS what, COUNT(*) AS n FROM sync.sync_column_mapping
WHERE table_name = 'Products' AND column_name = 'DoNotCheckCostInBill' AND is_selected = 1;
