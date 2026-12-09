"""Fill PurchaseTrans.StockAtPurchase for every month at once (sync.* on
NEXORA_PLATFORM, then every legacy order DB's Purchasetrans). The backend loop
in modules/sync/stock_at_purchase.py does the same a few months per pass; run
this to get the whole history done now. Safe to re-run: only changed rows are
written.

Usage:
    python scripts/backfill_stock_at_purchase.py
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from modules.sync import stock_at_purchase


if __name__ == "__main__":
    result = stock_at_purchase.run_once(backfill_months=-1, full_push=True)
    print(json.dumps(result, indent=2, default=str))
