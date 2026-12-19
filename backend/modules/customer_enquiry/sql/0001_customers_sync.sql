/* Customer Enquiry -- the store POS Customers master becomes a synced table
   (owner 2026-12-19: "if customer table not in sync list add to sync list with
   required columns with cpphone; next sync will sync data").

   Target: NEXORA_PLATFORM (every HO). Idempotent; applied at runtime by
   customer_enquiry.customers.ensure_customer_sync(). The store agents read
   sync_table_master / sync_column_mapping, so the next sync cycle uploads the
   rows and schema_evolution.ensure_table creates sync.Customers
   (store_id + Customercode primary key).

   UPSERT (a master table, like Suppliers). Only the columns the enquiry
   customer search and the customer-sale match need: code, name, the three
   phone numbers (Phone, CPPhone, WhatsAppNumber) and a few identifying fields.
   Nothing is registered when this HO's schema catalog has no Customers
   columns (a table with no columns would only be skipped by the builder). */
SET NOCOUNT ON;

IF NOT EXISTS (SELECT 1 FROM sync.sync_table_master WHERE LTRIM(RTRIM(table_name)) = 'Customers')
   AND EXISTS (SELECT 1 FROM sync.sync_schema_catalog WHERE table_name = 'Customers' AND column_name = 'Customercode' AND is_active = 1)
    INSERT INTO sync.sync_table_master
        (sync_table_id, table_name, is_active, sync_mode, watermark_column, window_days, window_months, custom_where, sync_order, created_at)
    VALUES (NEWID(), 'Customers', 1, 'UPSERT', NULL, NULL, NULL, NULL,
            (SELECT ISNULL(MAX(sync_order), 0) + 1 FROM sync.sync_table_master), GETDATE());

DECLARE @cu uniqueidentifier = (SELECT TOP 1 sync_table_id FROM sync.sync_table_master WHERE LTRIM(RTRIM(table_name)) = 'Customers');
IF @cu IS NOT NULL
INSERT INTO sync.sync_column_mapping
    (mapping_id, sync_table_id, table_name, column_name, data_type, is_selected, is_pk, is_hash, is_watermark, column_order, created_at)
SELECT NEWID(), @cu, 'Customers', c.column_name, c.data_type, 1,
       CASE WHEN c.column_name = 'Customercode' THEN 1 ELSE 0 END, 1, 0, c.ordinal_position, GETDATE()
FROM sync.sync_schema_catalog c
WHERE c.table_name = 'Customers' AND c.is_active = 1
  AND c.column_name IN ('Customercode', 'Customername', 'Address1', 'Address2', 'Pincode', 'Phone', 'Officephone',
                        'CPPhone', 'ContactPerson', 'WhatsAppNumber', 'Email', 'isActive', 'Creationdate',
                        'ModifiedDate', 'LastBillDate', 'CreatedStore')
  AND NOT EXISTS (SELECT 1 FROM sync.sync_column_mapping m WHERE m.sync_table_id = @cu AND m.column_name = c.column_name);
