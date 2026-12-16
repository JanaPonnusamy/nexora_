/* Tenant Analysis - sync additions (idempotent; run on every HO's NEXORA_PLATFORM).
   EventLog = the billing software's own change log: price / MRP changes (type 3), master
   corrections incl. purchase cost edits and bill-discount limits (4), rate changes during
   billing (10 "Billing F8 Correction"), bill modifications (65), stock adjustments (1), ...
   EventTypeMaster names the types. Rolling 365 days on EventDate; the agents pick the
   new table up from sync_table_master on their next cycle and the HO table is created
   by schema evolution on the first upload. */
SET NOCOUNT ON;

IF NOT EXISTS (SELECT 1 FROM sync.sync_table_master WHERE LTRIM(RTRIM(table_name)) = 'EventLog')
    INSERT INTO sync.sync_table_master
        (sync_table_id, table_name, is_active, sync_mode, watermark_column, window_days, window_months, custom_where, sync_order, created_at)
    VALUES (NEWID(), 'EventLog', 1, 'ROLLING_WINDOW', 'EventDate', 365, NULL, NULL,
            (SELECT ISNULL(MAX(sync_order), 0) + 1 FROM sync.sync_table_master), GETDATE());

IF NOT EXISTS (SELECT 1 FROM sync.sync_table_master WHERE LTRIM(RTRIM(table_name)) = 'EventTypeMaster')
    INSERT INTO sync.sync_table_master
        (sync_table_id, table_name, is_active, sync_mode, watermark_column, window_days, window_months, custom_where, sync_order, created_at)
    VALUES (NEWID(), 'EventTypeMaster', 1, 'UPSERT', NULL, NULL, NULL, NULL,
            (SELECT ISNULL(MAX(sync_order), 0) + 1 FROM sync.sync_table_master), GETDATE());

DECLARE @el uniqueidentifier = (SELECT TOP 1 sync_table_id FROM sync.sync_table_master WHERE LTRIM(RTRIM(table_name)) = 'EventLog');
INSERT INTO sync.sync_column_mapping
    (mapping_id, sync_table_id, table_name, column_name, data_type, is_selected, is_pk, is_hash, is_watermark, column_order, created_at)
SELECT NEWID(), @el, 'EventLog', c.column_name, c.data_type, 1,
       CASE WHEN c.column_name = 'EventID' THEN 1 ELSE 0 END, 1,
       CASE WHEN c.column_name = 'EventDate' THEN 1 ELSE 0 END, c.ordinal_position, GETDATE()
FROM sync.sync_schema_catalog c
WHERE c.table_name = 'EventLog' AND c.is_active = 1
  AND c.column_name IN ('EventID','EventType','EventDate','EventTime','Master','MasterCode','MasterName','TransID','TransNo',
                        'TransDate','UserName','Description','SystemName','Status','Batchcode')
  AND NOT EXISTS (SELECT 1 FROM sync.sync_column_mapping m WHERE m.sync_table_id = @el AND m.column_name = c.column_name);

DECLARE @et uniqueidentifier = (SELECT TOP 1 sync_table_id FROM sync.sync_table_master WHERE LTRIM(RTRIM(table_name)) = 'EventTypeMaster');
INSERT INTO sync.sync_column_mapping
    (mapping_id, sync_table_id, table_name, column_name, data_type, is_selected, is_pk, is_hash, is_watermark, column_order, created_at)
SELECT NEWID(), @et, 'EventTypeMaster', c.column_name, c.data_type, 1,
       CASE WHEN c.column_name = 'EventType' THEN 1 ELSE 0 END, 1, 0, c.ordinal_position, GETDATE()
FROM sync.sync_schema_catalog c
WHERE c.table_name = 'EventTypeMaster' AND c.is_active = 1 AND c.column_name IN ('EventType','EventDescription')
  AND NOT EXISTS (SELECT 1 FROM sync.sync_column_mapping m WHERE m.sync_table_id = @et AND m.column_name = c.column_name);

/* A table first created from the catalog type 'text' cannot take Description values over 255 characters
   through the chunk staging; keep it a bounded varchar. */
IF EXISTS (SELECT 1 FROM sys.columns c JOIN sys.types t ON t.user_type_id = c.user_type_id
           WHERE c.object_id = OBJECT_ID('sync.EventLog') AND c.name = 'Description' AND t.name = 'text')
    ALTER TABLE sync.EventLog ALTER COLUMN Description varchar(8000) NULL;

/* Until the HO staging binds string columns at their real size, a chunk with a value over ~255 characters fails
   (fast_executemany sizing on the #stage temp table). Type 101 is the only event type with long descriptions and
   carries nothing the reports use. */
UPDATE sync.sync_table_master
SET custom_where = '[EventType] <> ''101'' AND ISNULL(DATALENGTH([Description]), 0) <= 500'
WHERE LTRIM(RTRIM(table_name)) = 'EventLog' AND custom_where IS NULL;

SELECT 'EventLog selected' AS what, COUNT(*) AS n FROM sync.sync_column_mapping WHERE table_name = 'EventLog' AND is_selected = 1
UNION ALL SELECT 'EventTypeMaster selected', COUNT(*) FROM sync.sync_column_mapping WHERE table_name = 'EventTypeMaster' AND is_selected = 1;
