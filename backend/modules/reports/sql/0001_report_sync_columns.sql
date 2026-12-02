/* Reports module - sync additions (idempotent; run on every HO's NEXORA_PLATFORM).
   1) SaleInformation: user / terminal / doctor / discount / payment split.
   2) IndentInformation (purchase invoice header) becomes a synced table.
   New columns are is_hash=1 so every existing row's hash changes and the store
   agents re-upload it -> the new columns are backfilled on the next sync cycle. */
SET NOCOUNT ON;

DECLARE @si uniqueidentifier = (SELECT TOP 1 sync_table_id FROM sync.sync_table_master WHERE LTRIM(RTRIM(table_name)) = 'SaleInformation');
IF @si IS NOT NULL
INSERT INTO sync.sync_column_mapping
    (mapping_id, sync_table_id, table_name, column_name, data_type, is_selected, is_pk, is_hash, is_watermark, column_order, created_at)
SELECT NEWID(), @si, 'SaleInformation', c.column_name, c.data_type, 1, 0, 1, 0,
       (SELECT ISNULL(MAX(column_order), 0) FROM sync.sync_column_mapping WHERE sync_table_id = @si) + ROW_NUMBER() OVER (ORDER BY c.ordinal_position),
       GETDATE()
FROM sync.sync_schema_catalog c
WHERE c.table_name = 'SaleInformation' AND c.is_active = 1
  AND c.column_name IN ('Username','TerminalNumber','SeriesTransID','Doctorname','Discountamount','Totalitems',
                        'Splitcashamt','Splitcardamt','Splitcreditamt','SplitOthPayAmt','Usercancelled')
  AND NOT EXISTS (SELECT 1 FROM sync.sync_column_mapping m WHERE m.sync_table_id = @si AND m.column_name = c.column_name);

IF NOT EXISTS (SELECT 1 FROM sync.sync_table_master WHERE LTRIM(RTRIM(table_name)) = 'IndentInformation')
    INSERT INTO sync.sync_table_master
        (sync_table_id, table_name, is_active, sync_mode, watermark_column, window_days, window_months, custom_where, sync_order, created_at)
    VALUES (NEWID(), 'IndentInformation', 1, 'ROLLING_WINDOW', 'Grndate', 365, NULL, NULL,
            (SELECT ISNULL(MAX(sync_order), 0) + 1 FROM sync.sync_table_master), GETDATE());

DECLARE @ii uniqueidentifier = (SELECT TOP 1 sync_table_id FROM sync.sync_table_master WHERE LTRIM(RTRIM(table_name)) = 'IndentInformation');
INSERT INTO sync.sync_column_mapping
    (mapping_id, sync_table_id, table_name, column_name, data_type, is_selected, is_pk, is_hash, is_watermark, column_order, created_at)
SELECT NEWID(), @ii, 'IndentInformation', c.column_name, c.data_type, 1,
       CASE WHEN c.column_name IN ('Grnnumber','Grndate','InvoiceSeries') THEN 1 ELSE 0 END, 1,
       CASE WHEN c.column_name = 'Grndate' THEN 1 ELSE 0 END, c.ordinal_position, GETDATE()
FROM sync.sync_schema_catalog c
WHERE c.table_name = 'IndentInformation' AND c.is_active = 1
  AND c.column_name IN ('Grnnumber','Grndate','InvoiceSeries','Suppliercode','Discountpercentage','Discountamount','ProductDiscount',
      'Invoicenumber','Invoiceamount','Invoicedate','Duedate','Grossamount','Netamount','Nettax','Otherdebits','Othercredits',
      'Cancelleddate','Remarks','Transactiontime','UserName','Usercancelled','Totalitems','Totalquantity','TotalFreeQty',
      'SeriesTransID','PaymentMode','TransactionValidity','TransNo','CreditNoteValue','DebitNoteValue',
      'TotMarginPercentage','TotMarginValue','TotalGSTAmt')
  AND NOT EXISTS (SELECT 1 FROM sync.sync_column_mapping m WHERE m.sync_table_id = @ii AND m.column_name = c.column_name);

SELECT 'SaleInformation selected' AS what, COUNT(*) AS n FROM sync.sync_column_mapping WHERE table_name='SaleInformation' AND is_selected=1
UNION ALL SELECT 'IndentInformation selected', COUNT(*) FROM sync.sync_column_mapping WHERE table_name='IndentInformation' AND is_selected=1;
