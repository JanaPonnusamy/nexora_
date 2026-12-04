/* Legacy Order -- OrderType (HO / REGULAR) on OrderHeaderDetails.

   Target database: every tenant's own central database. Idempotent.

   Owner ruling (2026-12-03): an HO order is one whose MinDays > 25; anything
   else is a REGULAR order. Only REGULAR orders count for the last GRN /
   last bill watermark -- an HO order's generation never moves it.
   order_process.update_order_header_details stamps it on every new header.

   Rollback: ALTER TABLE OrderHeaderDetails DROP COLUMN OrderType;
*/

IF NOT EXISTS (SELECT 1 FROM sys.columns WHERE object_id = OBJECT_ID('OrderHeaderDetails') AND name = 'OrderType')
    ALTER TABLE OrderHeaderDetails ADD OrderType VARCHAR(10) NULL;
GO

UPDATE OrderHeaderDetails SET OrderType = CASE WHEN MinDays > 25 THEN 'HO' ELSE 'REGULAR' END
WHERE OrderType IS NULL;
GO
