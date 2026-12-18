/* Legacy Order -- the product's last purchase offer (scheme) on each order
   line (owner 2026-12-10: "add a column in OrderManagement for the offer and
   scheme details, filled when the order is generated, so the order screens
   never read PurchaseTrans").

     LastOfferBaseQty  -- paid packs of the latest GRN that carried free qty
     LastOfferFreeQty  -- free packs of that GRN; 0 = checked, no offer;
                          NULL = not checked yet (filled on the next read)

   Same two columns, same order, on OrderManagement and OrderManagementBackup:
   the order process copies with a positional INSERT ... SELECT *.
   Idempotent -- applied at runtime by repository._ensure_offer_schema.
*/

IF COL_LENGTH('OrderManagement', 'LastOfferBaseQty') IS NULL
    ALTER TABLE OrderManagement ADD LastOfferBaseQty FLOAT NULL, LastOfferFreeQty FLOAT NULL;
GO

IF COL_LENGTH('OrderManagementBackup', 'LastOfferBaseQty') IS NULL
    ALTER TABLE OrderManagementBackup ADD LastOfferBaseQty FLOAT NULL, LastOfferFreeQty FLOAT NULL;
GO
