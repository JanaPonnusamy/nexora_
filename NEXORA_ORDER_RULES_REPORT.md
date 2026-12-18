# Nexora order rules: code review report

Date: 11 Dec 2026. Scope: the backend order engines, the scheduled runs, supplier choice, the ML model, supplier portals, customer enquiries, and the expiry and non-moving modules.

No code was changed. Every claim cites a file and line number (paths are relative to `backend/modules/` unless they start with `desktop/`). Where the code does not settle something, the report says so.

**What was not reviewed:**
- the legacy VB.NET desktop app;
- stored procedures inside the OrderNMC / OrderSMS databases (apart from what the Python ports show);
- the Stock Client UI, except the supplier website check.

---

## 1. Executive summary

| Status | Count | Rules |
|---|---|---|
| IMPLEMENTED | 0 | – |
| PARTIAL | 9 | 1, 2, 5, 6, 8, 9, 12, 15, 17 |
| MISSING | 9 | 3, 4, 7, 10, 11, 13, 14, 16, 18 |

Nexora reliably works out **how much** a store needs from its own last 90 days of sales. It does this every day, automatically, for every store:
- a morning run;
- an evening run that compares with the earlier order;
- a Saturday run;
- an "auto order entry" run.

What it does **not** yet do is most of the business logic on top of that quantity:
- protect fast movers from going nil;
- pick the supplier on current rates and stock;
- coordinate across stores;
- use customer-level demand;
- treat each category differently;
- stop expiry before it happens.

**Top 5 risks**

1. **Fast movers drop out of the order once they have been nil for more than 15 days.** The order only includes products that sold in the last 15 days (warehouse: 90). A product at zero stock cannot sell, so after 15 days at nil it disappears from every order, including the fast-mover rule, which only adjusts lines that are already in the order. *(Confirmed: `legacy_order/sql/order_local.sql:1`, `WHERE ps.lastsaledate >= DATEADD(day, 0 - @recencydays, GETDATE())`; default 15 at `legacy_order/service.py:25,48-51`.)*
2. **Stock that is ordered but not yet received counts as zero.** All three engines subtract only stock on hand, so an unreceived order is ordered again at the next run. The only safety nets are the "compare with previous order" rules and the manual pending list. *(See §3.6 and Bugs B3.)*
3. **"Best margin" supplier choice looks backwards.** It looks only at the store's own last 5 GRNs. It ignores supplier stock, today's rates and other stores, and it runs only when a PM clicks "Bulk Assign · Best Margin". Stores in the same group can still buy the same product on the same day at different margins. *(`legacy_order/repository.py:1978-2037`.)*
4. **No auto-order safety gate.** Scheduled runs order every line the formula produces. Nothing checks "90+ days of history, more than 2 sales a week, sells within 15 days". There are no category rules (chronic vs one-time), and new products get no PM review. A one-time cosmetic sold once is reordered like any other line.
5. **Expiry prevention is reporting only.** The non-moving analysis is explicitly read-only and never touches the order (`nonmoving_analysis/service.py:1-4`). Nothing covers:
   - supplier return windows (60 days / WMM 4–5 months);
   - regular customers who skip a month;
   - doctor brand switches;
   - the reason behind each expiry.

---

## 2. Architecture and how an order is made

### 2.1 Building blocks

| Layer | What it is | Where |
|---|---|---|
| Billing data | The client's billing DB (Shopaid / Wondersoft), copied to HO by the Store Agent into OrderNMC / OrderSMS (`ProductSaleInformation`, `PurchaseTrans`, `ProductTrans`, `Products`, `Batches`) and NEXORA_PLATFORM `sync.*` | `legacy_order/sync_engine.py`, `sync/` |
| Order engine (live) | **LEGACY**: a ported VB.NET SQL query. **RULEBOOK**: a Python "profile T". Chosen per store in `dbo.LegacyOrderEngine` (default LEGACY). | `legacy_order/order_process.py:847-863`, `legacy_order/rulebook_order.py:24-26` |
| Post-rules | Fast-mover cover rule, skip carry-over, offer flags, compare with the previous order | `legacy_order/fast_mover.py`, `legacy_order/order_process.py:341-360`, `legacy_order/repository.py:2880` |
| Supplier choice | PM action: Bulk Assign Best Margin, bulk or manual assign, supplier live-stock compare card, website check | `legacy_order/repository.py:1978-2160`, `1500`, `1661`; `desktop/nextech-mediq/src/modules/procurement-workspace/siteCheck.js` |
| Output | `OrderManagement` (current order), `OrderManagementBackup`, `OrderHeaderDetails`; supplier export, mail and WhatsApp | `legacy_order/order_process.py:205-370`, `supplier_whatsapp.py`, `supplier_order_mail.py` |
| Schedulers | Morning (07:45–09:00), evening (18:15 + compare), Saturday (15:00–16:00, no compare), auto order entry (5–10 minutes after a PM submit) | `morning_order.py:1-45`, `evening_order.py:1-20`, `saturday_order.py:1-14`, `auto_order_entry.py:1-22,47-50` |
| Advisory | AI Qty (LightGBM), shown to super admin only; web Procurement decision engine (PR-BR rules) | `ai_order_qty/service.py:1-20`; `procurement/decision_rules.py` |

### 2.2 End to end, step by step

1. **Trigger.**
   - a PM clicks Order Process (`service.start_order_process` / `start_pm_order`, `legacy_order/service.py:197-220,443`);
   - or a schedule fires (morning, evening, Saturday);
   - or an auto-order-entry worker starts 5–10 minutes after a PM's submit (`auto_order_entry.py:47-50,259-288`).
2. **Pre-checks.**
   - A PM order needs the last bill and last GRN entered, and the previous day's order finalised (`service.py:197-220`).
   - The morning run waits until the store is online and a sale bill dated today has synced (`morning_order.py:5-12`).
3. **Fresh data.** The store's data is relayed to the central copy (agent-synced or "nexora" mode), and the warehouse stock (SHP for SMS, NMW otherwise) is pushed into `SupplierStock` (`order_process.py:803-845`).
4. **Engine.**
   - LEGACY runs `sql/order_local.sql` or `sql/order_remote.sql` (warehouse: `order_warehouse.sql`).
   - RULEBOOK reads `sql/order_rulebook_inputs.sql` and applies `quantity_profile_t.evaluate_profile_t` (`order_process.py:850-863`).
5. **Fast-mover rule.** Optional per store; never used for a warehouse or for an HO order (Min days over 25) (`order_process.py:865-892`, `fast_mover.py:327-410`).
6. **Write.** Backup the old order, delete it, insert the new one. "Additional Row" lines are forced to qty 0 / status 2. IsOffer and last-offer columns are filled, and carried skips are applied (`order_process.py:205-370`).
7. **Header.** `OrderHeaderDetails` gets the last bill / last GRN watermarks, Min/Max, RunType (Manual/Scheduled) and OrderType (HO if Min over 25, else REGULAR) (`order_process.py:372-484`).
8. **Compare** (evening or per-store compare mode). Today's earlier order is carried onto the new one (`repository.py:2880-2925`; `service.py:682-711`).
9. **PM review.** Qty Check, then supplier assignment (Best Margin, manual, live-stock card, website check, or a store-to-store transfer), then export, mail or WhatsApp to the supplier. There is **no automatic PO without a PM** (except the supplier WhatsApp auto-send batch, which only sends lines a PM has already assigned, `supplier_whatsapp.py:1-11`).

```mermaid
flowchart TD
    A[Billing DB at store<br/>Shopaid / Wondersoft] -->|Store Agent sync| B[HO copy: OrderNMC / OrderSMS<br/>+ NEXORA_PLATFORM sync.*]
    T1[Morning 07:45-09:00] --> C
    T2[Evening 18:15 + compare] --> C
    T3[Saturday 15:00] --> C
    T4[PM Order Process / Auto order entry] --> C
    C{Pre-checks<br/>last bill+GRN, yesterday finalised,<br/>today's bill synced} --> D[Push warehouse stock<br/>SHP / NMW -> SupplierStock]
    D --> E{Engine per store}
    E -->|LEGACY| F[order_local / remote / warehouse.sql<br/>90-day sales, min/max, recency 15d,<br/>sold since last GRN]
    E -->|RULEBOOK| G[profile T<br/>gross = max cover/bill/day terms]
    F --> H[Fast-mover rule 8/10 days<br/>top 100 by bills - optional]
    G --> H
    H --> I[Write OrderManagement<br/>backup, Additional Row -> qty 0,<br/>IsOffer, carried skips]
    I --> J[OrderHeaderDetails<br/>watermarks, HO/REGULAR]
    J --> K{Compare mode?}
    K -->|yes| L[Carry earlier order:<br/>assigned -> status 2,<br/>sold since -> reopen]
    K -->|no| M
    L --> M[PM Qty Check]
    M --> N[Supplier choice: Best Margin last 5 GRNs,<br/>manual, live-stock card, website check,<br/>store transfer]
    N --> O[Export / Mail / WhatsApp to supplier]
    P[AI Qty - advisory, super admin only] -.-> M
```

---

## 3. Order rules explained

### 3.1 Which products are considered (LEGACY engine)

`legacy_order/sql/order_local.sql:1`. The remote and warehouse SQL use the same gates.

| Gate | In plain words | Threshold |
|---|---|---|
| Sales window | Only retail sale lines in the last 90 days count (`SeriesTransID = 1`, valid, `DontConsiderInOrder = 0`, active product) | 90 days (`order_process.py:799`) |
| Recently sold | Last sale (from `ProductTrans.LastBillDate`) within the recency window | 15 days for stores, 90 for warehouses (`service.py:25,37,48-51`; per-store override `LegacyOrderEngine.RecencyDays`, `rulebook_order.py:83-90`) |
| Sold since last receipt | Last sale on or after the last GRN date; if stock arrived after the last sale, wait | `ps.lastsaledate >= ps.LastReceivedDate` |
| Below minimum | Stock is below the minimum level | `ps.minqty > ps.TotalStock` |
| Something to order | (Max − stock) / pack size > 0 | – |

### 3.2 How much (LEGACY)

`order_local.sql:1`; explained in plain words in `order_reason.py:7-16`.

- `avg/day = sales in 90 days ÷ 90`
- `min = MAX( CEIL(avg/day × MinDays), CEIL(sales ÷ number of sale lines) )`
- `max = MAX( CEIL(avg/day × MaxDays), biggest single sale line )`
- `packs = CEIL( (max − stock) ÷ SaleUnit )`

MinDays / MaxDays come from the store's saved defaults (13/18 is the rule-book default, `rulebook_order.py:50`; SMS is set to 10/15, `rulebook_order.py:330-338`; warehouse 32/35, `service.py:38-39`).

**Worked example (13/18 days).** Dolo 650 sold 450 tablets in 90 days on 150 sale lines. The biggest line was 20, stock is 40, and SaleUnit is 10.
1. avg/day = 5.
2. min = MAX(65, 3) = **65**.
3. max = MAX(90, 20) = **90**.
4. Stock 40 is below 65, so the product is ordered.
5. packs = CEIL((90 − 40) ÷ 10) = **5 strips**.

WantedType labels, as rewritten in the final SELECT: "Regular Order Based Min & Max", "Min & Max Based MaxsaleQTY", "Once Sold Last 90 days", "Rare Moment" and "Additional Row" (`order_reason.py:25-31`).

**Additional Row** is a second branch: stock ≤ 1, min ≤ 1, more than 1 sale line, more than 1 unit sold, and sold since the last GRN. It asks for 1 pack. **However, the write step resets every Additional Row to qty 0, status 2** (`order_process.py:324-329`), so the legacy engine never orders these lines (see §6).

### 3.3 RULEBOOK engine (profile T)

`procurement/quantity_profile_t.py:50-119`, called from `legacy_order/rulebook_order.py:350-443`.

| Step | Rule | Line |
|---|---|---|
| Block | No or zero SaleUnit → not ordered | `quantity_profile_t.py:73-74` |
| Exclude | No sales in the window; no sale in the recency window (15); last sale before last receipt | `:80-88` |
| Gross | `MAX(avg/day × MaxDays, biggest bill, biggest day, average bill)` | `:94-100` |
| Net | `gross − stock − confirmed pending` (pending is **always 0**, `rulebook_order.py:362`) | `:101` |
| Rare mover | net ≤ 0 but stock ≤ 1, keeps selling → 1 pack, "Manual Review" | `:103-112` |
| Packs | `CEIL(net ÷ SaleUnit)` | `:115` |

**Difference from LEGACY.** The rule book has **no minimum trigger**: any product whose stock is below the gross target is ordered.

**Worked example.** In the Dolo example with stock at 80:
- LEGACY orders nothing (80 ≥ min 65).
- RULEBOOK orders CEIL((90 − 80) ÷ 10) = **1 strip**.

Rule-book orders are more frequent and smaller.

### 3.4 Fast-mover cover rule

`legacy_order/fast_mover.py:1-30`, `304-321`, `327-410`.

- **Which products:** the top N by bill count in 90 days (default 100) plus products pinned FAST; products pinned NEVER are skipped.
- **When it applies:** per-store switches, one for manual runs and one for automatic runs (`fast_mover.py:48,262-267`). Never for a warehouse, and never for an HO order (Min days over 25, `:53`).
- **Fast quantities:**
  - fast max = MIN(normal max, MAX(avg × 10, biggest bill));
  - fast min = MIN(normal min, avg × 8);
  - if stock ≥ fast min, the line is **removed from the order** (`:382-386`);
  - otherwise packs = CEIL((fast max − stock) ÷ SaleUnit), capped at the normal quantity.

**Worked example.** Dolo with stock 40 on an 8/10 plan:
1. fast min = MIN(65, 40) = 40.
2. Stock 40 ≥ 40, so the line is **dropped** from the order.

**What this rule does not do.** It only **reduces** cover for fast movers. It does not add fast movers that the engine left out (rule 3).

### 3.5 Supplier choice (Bulk Assign · Best Margin)

`legacy_order/repository.py:1978-2160`. It runs only when a PM opens or applies it (`router.py:1397-1411`).

- **Lines considered:** reviewed, unassigned lines (`qtycheck = 1`, `status = 0`, `orderqty > 0`) (`:1991-1995`).
- **Margin per supply:** (MRP − net cost) ÷ MRP, where net cost = ItemCost × received ÷ (received + free) (`:1998-2009`).
- **Window:** the product's **last 5 GRNs at this store** (`:1989,2057-2079`).
- **Pick:** for each active supplier, the margin of its most recent supply in those 5. The highest margin wins; ties go to more supplies, then the most recent (`:2012-2033`).
- **No usable supply:** fall back to the most frequent supplier (purchases first, then past assignments) (`:2034-2036,2080-2096`).
- **Ignored:** live supplier stock, current rate lists, and other stores' GRNs.

**Worked example.** MRP 100. Supplier A's last GRN cost 70 net (30%). Supplier B billed 72 with 10 + 1 free, so net = 65.45 (34.5%). **B is chosen**, even if B now has no stock.

The live-stock compare card (`repository.py:1661-1700`) and the website check (`siteCheck.js:1-6`) show stock and discount side by side, but the PM decides.

### 3.6 Stock used, and pending supply

| Engine | Stock used | Ordered but not received |
|---|---|---|
| LEGACY | `Products.TotalStock` (`order_local.sql:1`) | Ignored |
| RULEBOOK | `TotalStock` | `confirmed_pending = 0` (`rulebook_order.py:362`; `quantity_profile_t.py:7-8`) |
| Web decision engine | `ProductTrans.StockInHand` (said to disagree with `TotalStock` for about 26% of products) | Receivable / in-transit / reserved default to 0 (`procurement/decision_repository.py:62-75`) |
| AI Qty | stock + pending (from recent orders) | Used (`ai_order_qty/service.py:40,194`) |

**Mitigations that do exist:**
- **Compare with previous order** (`repository.py:2880-2925`):
  - Rule 1: a product already assigned earlier today is marked processed (status 2) with the earlier supplier and qty.
  - Rule 4: if stock fell since then, the line reopens as "After Order Sold".
- **Order Gap Review pending list:** reminders only (`repository.py:3352-3358,3709-3725`).

### 3.7 Other conditions on the order

| Condition | What it does | Where |
|---|---|---|
| Skip rules | "This order only" or "until next sale/demand"; the second carries into new orders until the product sells | `sql/0010_order_skip_rules.sql:1-20`; `order_process.py:359-360` |
| IsOffer / last offer | Marks products ever bought with free goods, plus the last scheme | `order_process.py:341-356` |
| Store transfer | The PM moves part of a line to another store's spare stock; the current order line is reduced | `store_transfer.py:1-19,159-217` |
| Duplicate lines | One line per product; the demand line beats the Additional Row | `order_process.py:222-230` |
| Unique OrderId | Moves to the next free second if another store holds the id | `order_process.py:739-773` |

---

## 4. Rule-by-rule table

| # | Rule | Status | File(s) / function(s) | Bugs / gaps |
|---|---|---|---|---|
| 1 | Compare supplier stock lists; order from the highest-margin supplier; stop same-group stores buying the same product the same day at different margins | PARTIAL | Supplier stock import / harvest (`supplier_stock_harvest.py:1-20`, `procurement/supplier_stock_import.py`); compare card `repository.supplier_stock_compare` (:1661); Best Margin (:1978-2160) | The pick uses the last 5 GRNs of **this store** only, not current lists or stock. It is not automatic. There is **no cross-store same-day check** (nothing found in `legacy_order`, `procurement`, `supplier_rate_engine`). |
| 2 | Log in to supplier portals, check nil-stock items, list stock for the PM | PARTIAL | Portal credentials (Fernet) `supplier_portal.py:1-18`; website check in MediQ `siteCheck.js:1-6,220-234`; harvest to `SupplierStock` `supplier_stock_harvest.py` | Operator-started, and it covers open unassigned order lines, not the nil-stock list. No schedule. Memory notes some logins fail (not verified in code). |
| 3 | Fast movers never nil: 2 reminders, then auto-order from the best supplier | MISSING | Fast-mover rule only shortens cover (`fast_mover.py:1-30`). The order notice counts nil stock by fast, medium and slow (`order_notice.py:7,143-152`). | No reminder sequence and no escalation to auto-order. Nil fast movers fall out after 15 days (B1). |
| 4 | Auto-order only with 90+ days of history, more than 2 sales a week, and sells within 15 days; else warn and send to PM | MISSING | Profile T returns `auto_order`, but `rulebook_order.order_rows` ignores it (`rulebook_order.py:380-382`) | All scheduled runs order every computed line. The only "manual review" is the 1-pack rare mover in RULEBOOK. |
| 5 | Refill nil stock by the end of the next day; shrink the nil list month on month | PARTIAL | Daily morning, evening and Saturday runs; Order Gap Review pending list (`repository.py:3352`); nil counts on the order notice | The recency gate drops long-nil items (B1). There is no "nil since" tracking and no month-on-month KPI. |
| 6 | One ML model per store sets the exact order qty | PARTIAL | `ai_order_qty/*` | One model per **tenant**, or HO-wide (`service.py:98,123-136`; `train.py:238-256`), with store as a feature. Advisory only: written to `AiOrderSuggestion`, never to OrderQty, and visible to super admin in MediQ only (`service.py:9-11`). |
| 7 | Customer-level monthly forecast and missed-purchase WhatsApp | MISSING | No customer-level demand code found (`customer` / `mobile` appear only in `customer_enquiry`) | – |
| 8 | Separate PO per customer and product; soft WhatsApp on arrival | PARTIAL | Customer Enquiry: items, supplier set by the PM, WhatsApp notify (`customer_enquiry/router.py:1-14,405,526`) | The enquiry is not linked to OrderManagement or a PO. Arrival is a manual status change, not GRN-driven (not seen in code). |
| 9 | Enquiry: check supply in 5–10 minutes while the customer waits; take an advance before ordering | PARTIAL | `GET /check` (other stores' stock, supplier stock, best margin) `router.py:648-735`; `advance_amount` field (:41) | No timer or SLA, and no rule that an advance is required before ordering. |
| 10 | Category rules: chronic restocked; one-time not reordered until the third purchase | MISSING | No category logic ("chronic" appears nowhere) | A product sold once is still ordered ("Once Sold Last 90 days"). |
| 11 | New product: repeat order goes to PM review | MISSING | – | Not in either engine. |
| 12 | Detect slow / non-moving early, cut orders, keep minimal stock | PARTIAL | Recency gate stops ordering after 15 days without a sale; non-moving analysis (bands 30/60/90/180/365) `nonmoving_analysis/service.py:1-25`; `nonmoving_report` | The analysis is read-only and never feeds the order. No "falling frequency" signal. |
| 13 | Customer skips a month → call; return stock within 60 days if lost | MISSING | – | – |
| 14 | Return windows: 60 days normal, 4–5 months WMM | MISSING | – (supplier WhatsApp shows recent PR in the footer only, `supplier_whatsapp.py:10-11`) | – |
| 15 | Transfer non-moving stock; suppress the receiver's new orders until used | PARTIAL | `store_transfer.py` + `procurement/nonmoving_network.py` | Only the **current** order line is reduced. The next order ignores OPEN transfers (B4). |
| 16 | Doctor brand switch → flag bulk stock | MISSING | Doctor-wise sales report only (`reports/service.py:131,157`) | No switch detection. |
| 17 | Flag costly slow movers sold loose; check other stores' cut strips before cutting | PARTIAL | Expiry Stock flags "Cutting" (less than one pack) `expiry_stock/repository.py:1-15` | No cost threshold and no cross-store cut-strip check. |
| 18 | Expiry report with the reason for each expiry | MISSING | `expiry_report` = supplier given / received / pending only (`expiry_report/service.py:1-30`) | – |

### Earlier audit findings: checked

| Finding | Verdict | Evidence |
|---|---|---|
| Order SQL drops products with no sale in the last 15 days | **Confirmed.** The default is 15 days (env `LEGACY_RECENCY_DAYS`, per-store override); 90 for warehouses. `run_order_process`'s own default of 10 is always overridden by the service. | `order_local.sql:1`; `service.py:25,48-51,528-531`; `order_process.py:777` |
| "Best margin" = last 5 GRNs of the store, no current rates or stock, no cross-store check | **Confirmed.** Also PM-triggered only, with a fallback to the most frequent supplier. | `repository.py:1978-2116` |
| A transfer only reduces the current order | **Confirmed.** | `store_transfer.py:1-19`; no reference to `StoreTransferRequest` in any order SQL |
| ML is one model per client, advisory, super admin only, never changes qty | **Confirmed.** One per tenant or HO-wide; the store is a feature. | `ai_order_qty/service.py:1-20,98-136`; `train.py:238-256` |
| Ordered but not received = zero | **Confirmed for all order engines.** Only AI Qty uses pending; compare rules partly cover same-day re-runs. | §3.6 |

---

## 5. Bugs found

| # | Severity | Location | Problem |
|---|---|---|---|
| B1 | **High** | `legacy_order/sql/order_local.sql:1` (also `order_remote.sql`; `quantity_profile_t.py:83-84`; `procurement/decision_rules.py:300-308`) | **Recency gate removes nil fast movers.** Nil stock means no sale, and no sale for 15 days takes the product off every future order. Nothing adds it back (the fast-mover rule works only on rows already in the order). |
| B2 | High | `legacy_order/repository.py:2012-2033` | **Best-margin pick.** It judges each supplier on one most-recent GRN out of the last 5 at this store. Stock, today's rate list, MOQ / scheme and other stores are ignored, so the pick can be a supplier who is out of stock or no longer cheapest. |
| B3 | High | `rulebook_order.py:362`; `order_local.sql:1`; `procurement/decision_repository.py:73-75` | **Open orders are not subtracted.** A morning order not received by the evening run is ordered again unless the compare mode is on and the line was assigned. |
| B4 | Medium | `legacy_order/store_transfer.py:1-19` | **Transfer not reserved at the receiving store.** OPEN transfers are reserved only at the giver (`reserved_units`, :95-109). The receiver's next order recomputes from TotalStock and orders the same packs again. |
| B5 | Medium | `legacy_order/sql/order_local.sql:1` (`ps.lastsaledate >= ps.LastReceivedDate`) | **"Sold since last GRN" gate blocks partial supplies.** If a supplier delivers only part of the order after the last sale, the product is held out of every order until it sells again, even if it is still short. |
| B6 | Medium | `legacy_order/order_process.py:324-329` | **Additional Row zeroed.** Every "Additional Row" (the 1-pack top-up for items at stock ≤ 1 that keep selling) is written with OrderQty 0 / Status 2, so the legacy engine never orders them. If this is intended it is hidden logic; if not, it is a nil-stock gap. *Unclear which; confirm with the owner.* |
| B7 | Medium | `legacy_order/sql/order_remote.sql` (WHERE and Orderqty: `/ ps.SaleUnit`) | **Divide-by-zero in remote mode.** Unlike `order_local.sql` (`NULLIF(ps.SaleUnit, 0)`), the remote query divides by SaleUnit directly. One product with SaleUnit 0 makes SQL Server raise a divide-by-zero error and **the whole remote order fails**. |
| B8 | Low | `order_remote.sql` (`maxQtyInPeriod` / `MaxSaleInfo`) | **Spike uses cancelled bills.** The spike sub-queries lack `transactionvalidity = 0`, which the local query has, so cancelled bills can inflate "max sale". |
| B9 | Low | `order_local.sql:1` ("Rare Moment" CASE) | **Dead code.** The Orderqty = 1 branch for `TotalStock = 0 AND maxqty − stock ≤ 0` cannot happen, because the WHERE requires a positive net. |
| B10 | Low | `legacy_order/repository.py:2884-2890` | **Compare Rule 1 skips the supplier code.** It copies `OrSupplier` and `OrQty` but not `OrSupplierCode`. Any screen or export keyed on the supplier code may miss those lines. *Impact not confirmed in this review.* |
| B11 | Medium | `procurement/decision_repository.py:62-67` vs `order_local.sql` | **Two stock figures.** The web decision engine uses `ProductTrans.StockInHand`; the live order uses `Products.TotalStock`. They disagree for about 26% of products (per the module's own docstring), so the two screens can disagree on the same product. |
| B12 | Low | `procurement/decision_rules.py:70` | **Default recency mismatch.** `DecisionParameters.recency_days` defaults to 10, while live runs bind 15 (`legacy_order_parity.py:40-47`). Any caller that does not bind it gets 10. |

---

## 6. Hidden logic (in the code, not in the rule list)

- **HO order.** Min days over 25 means OrderType HO: no fast-mover rule, and only REGULAR orders carry the GRN watermark (`order_process.py:467-469`; `fast_mover.py:49-53`; `service.py:495`).
- **Warehouse orders.**
  - Demand includes Transfer-Out to branches; recency is 90 days; cover is 32/35 days (`service.py:32-39`; `sql/order_warehouse.sql:7,29-30`).
  - Before each retail order, the warehouse stock is pushed into the store's `SupplierStock`, reused for 15 minutes (`order_process.py:493-540,839-845`).
- **PM order pre-conditions.** Last bill and last GRN must be entered, and the previous day's order must be finalised (`service.py:197-220`).
- **Morning order.**
  - It needs a sale bill dated today to be synced before it starts.
  - It retries every 10 minutes until 09:00, or with no limit when "extend" is on.
  - The Store Agent is auto-updated and repaired first.
  - The first store in the list that is online goes first (`morning_order.py:1-45`).
- **Automatic order entry.** A PM's submit runs 5–10 minutes later, after polling until the entered bill and GRN appear (`auto_order_entry.py:47-50,244-258`).
- **Compare rules** (`repository.py:2880-2925`):
  1. A line assigned earlier keeps its supplier and qty and is closed (status 2).
  2. A line with a supplier and qty chosen but still open is closed.
  3. A line the PM set to 0 is closed.
  4. If stock fell since then, the line reopens for OrgOrderQty − OrQty ("After Order Sold").
- **Skip carry.** "Until next sale/demand" skips survive new orders until a sale after the skip time (`sql/0010_order_skip_rules.sql:7-12`).
- **IsOffer / last offer.** Any past purchase with free goods marks the product as an offer item (`order_process.py:341-356`).
- **RULEBOOK has no min trigger.** It orders whenever stock is below the gross target (§3.3).
- **Average-bill floor in the minimum.** `CEIL(sales ÷ sale lines)` can lift the minimum for lumpy items (`order_local.sql:1`; `decision_rules.py:133-150`).
- **Customer enquiry duplicate warning.** The same customer / mobile / product on the same day in any store of the tenant raises a warning (`customer_enquiry/router.py:11-12`).

---

## 7. Prioritised roadmap

| Priority | Item | Rules | Effort (dev days) |
|---|---|---|---|
| 1 | **Nil fast-mover guard.** Keep a "nil since" list per store from `ProductTrans` / stock. Exempt fast movers (top N or pinned) from the recency and sold-since-GRN gates while stock ≤ 0 and they sold in the 90-day window. Order to the fast-mover max. | 3, 5 (B1, B5) | 3–4 |
| 2 | **Subtract open supply.** Pending = assigned and exported lines with no matching GRN after the order date, plus OPEN transfers to the store. Use it in LEGACY (as a joined CTE), RULEBOOK (`confirmed_pending`) and the decision engine. | B3, B4, 15 | 4–5 |
| 3 | **Fix remote SQL safety.** Add `NULLIF` on SaleUnit and the validity filter; decide on the Additional Row behaviour. | B6–B8 | 1 |
| 4 | **Supplier pick on current data.** Rank by today's supplier rate list / stock (SupplierStock, harvested portals) first and last GRNs second. Require stock > 0. Add a tenant-wide same-day check: one supplier and margin per product per day across stores, with a warning when another store bought it cheaper today. | 1 (B2) | 6–8 |
| 5 | **Fast-mover nil reminders.** 2 WhatsApp reminders to the PM (reuse the `morning_alert` / order notice outbox), then auto-assign to the best supplier on current data and queue the order. | 3 | 3–4 |
| 6 | **Auto-order gate.** Require 90+ days of history, more than 2 bills a week, and expected sale within 15 days; otherwise a warning flag and PM review. Use profile T's `auto_order`, which is already computed. | 4, 11 | 2–3 |
| 7 | **Category rules.** Chronic / one-time category on products (or via therapeutic class). One-time items are not reordered until the 3rd purchase or enquiry. | 10 | 4–5 |
| 8 | **Expiry and return windows.** Supplier return window (60 days, WMM 120–150 days) with alerts before it closes. Feed non-moving classes into the order (cap qty for Slow and worse). | 12, 14 | 4–5 |
| 9 | **Transfer suppression.** The receiver's next orders skip the product until the transferred units are used. | 15 | 1–2 (after item 2) |
| 10 | **Customer layer.** Customer × product monthly profile from bills with a mobile number; "missed purchase" list and WhatsApp; customer-specific PO line linked to the enquiry; GRN-driven arrival message. | 7, 8, 9, 13 | 10–15 |
| 11 | **ML per store, live.** Per-store models or store-weighted training; A/B against the engine; allow AI qty to set OrderQty for whitelisted stores once the backtest beats the engine. | 6 | 6–10 |
| 12 | **Expiry reasons.** Classify each expired batch: customer stopped, one-time restocked, enquiry not collected, doctor switch (via doctor-wise sales trend), loose-strip leftover, shelf. Flag loose costly items and check other stores' cut strips. | 16, 17, 18 | 6–8 |
| 13 | **One stock source.** Align `Products.TotalStock` and `ProductTrans.StockInHand` (or pick one platform-wide). | B11 | 2–3 |

Estimates assume one developer who knows the codebase, and include tests and a dry-run comparison on one store before rollout.
