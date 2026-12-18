// Ported verbatim from desktop/supplier-stock-client/src/ProcurementWorkspace.jsx
// (owner instruction: copy logic/functions/components unchanged, only adapt
// API plumbing and theme). Mechanical changes from the source only:
//   - api.<name>(…, session) calls -> direct service imports, session dropped
//     (this app's apiGet/apiPost/etc. pull the bearer token from sessionStore
//     internally — see src/services/legacyOrderService.js's own header note).
//   - the `ui` prop bundle (IntelPanel/DocumentCard/ExportCard/SupplierPicker/
//     exportKit), built once in supplier-stock-client's App.jsx as
//     PROCUREMENT_UI and passed down so this file never imported App.jsx
//     back, is now assembled locally in this same file from the ported
//     OwIntelligencePanel/OwDocumentCard/OwSharedControls/OwExportKit modules
//     instead of being threaded in as a prop — same pieces, same shape.
//   - `hidden`/`session` props: `hidden` is kept as-is. `session` is no
//     longer a prop passed down from App.jsx — this file reconstructs the
//     same `{ user }` shape locally from this app's useAuth() so every
//     existing non-API-call read of `session` (role checks via
//     pwIsSuperAdmin(session), tenantId fallback, components that still
//     take a `session` prop) keeps working unchanged. Only actual API-call
//     arguments drop `session`, since the service layer reads the bearer
//     token from sessionStore itself.
// No other logic, state, handler, or JSX was changed.
import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useVirtualizer } from '@tanstack/react-virtual';
import { useAuth } from '../../contexts/AuthContext.jsx';
import { LoadingState } from '../../components/states/LoadingState.jsx';
import {
  legacyQtyCheckRows, legacyPendingOrderRows, legacyOrdersBySupplier, legacyAllOpenOrders, legacyAssignedOrders,
  legacyRemoveUnavailable, legacyUnassignAll, legacyAutoAssign, legacyAssignSupplier, legacySkipProduct,
  legacyUpdateQtyCheck, legacyUpdateOrderQty, legacyOrderWorkflow, legacyOrderHeader, legacyFinalizeOrder,
  legacyReopenOrder, legacyAbnormalSales, legacySetDontConsider, legacyOrderHistory, legacySuppliers,
  legacySupplierMatchCodes, legacySupplierPortal, legacyStores, legacyExportOrder, legacyExportPendingOrder, legacySupplierMailStatus, legacyProductWhy,
  procurementExportDefaults, procurementSaveExportDefaults, listStores, procurementPriceCheck,
} from '../../services/legacyOrderService.js';
import { AbnormalMark, AbnormalSalesStrip, useAbnormalSales } from './abnormalSales.jsx';
import { PW_DOCKS, PW_PANEL_DEFS, pwAssignRefusal, pwCollapseRows, pwColumnOrder, pwCompareSuppliers, pwColumnWidth, pwExportGuard, pwFinalizePlan, pwGrnForSelection, pwKey, pwNormalizePanels, pwOfferRemark, pwOfferText, pwQtyKeyAction, pwSupplierLine, pwWholeQty } from './procurementWorkspaceView.js';
import { SuggestionPanel, invalidateProductSuggestions, useNetworkStock, useProductSuggestions } from './suggestionPanel.jsx';
import {
  CoverCell, FastMoversCard, TransferCell, TransfersCard, setCoverRule, useOpenTransfers, useOrderCover,
} from './coverTransfers.jsx';
import { legacyCreateTransfer } from '../../services/legacyOrderService.js';
import { legacyAiQty } from '../../services/legacyOrderService.js';
import { isSuperAdmin } from '../../navigation/access.js';
import { StoreTrendsPanel } from './storeTrends.jsx';
import { DETAIL_GET, detailFetch, dropPrefetch } from './detailQueue.js';
import { forgetPreloaded, useDetailChanges, useDetailPreload } from './detailPreload.js';
import { SupplierCompareBadge, SupplierCompareCard, useSupplierCompare } from './supplierCompare.jsx';
import WebPanel from './webPanel.jsx';
import { SiteCheckBar, SiteMark, useSiteCheck } from './siteCheckBar.jsx';
import { MatchReview, fmtDur, useHarvest, useMatchReview } from './harvestReview.jsx';
import { OwBulkAssign } from './bulkAssign.jsx';
import { roEnter, siteAvailable, siteCheckOne, siteKind, siteScript } from './siteCheck.js';
import { WhatsAppSendDialog, storeWhatsAppAvailable } from './storeWhatsApp.jsx';
import { SupplierWhatsAppDialog, useSupplierWhatsApp } from './supplierWhatsApp.jsx';
import { OrderIntelligence } from './OwIntelligencePanel.jsx';
import { OwDocumentCard } from './OwDocumentCard.jsx';
import { OrderCacheChip } from './orderCacheLocal.jsx';
import { orderCache } from './orderCacheSync.js';
import { clearStoreGridCache, gridCacheKey, readGridCacheEntry, writeGridCache } from './gridRowsCache.js';
import { GridCacheChip } from './GridCacheChip.jsx';
import OrderMailSentCard from './OrderMailSentCard.jsx';
import { OrderWhyCard, OrderWhyDialog, invalidateOrderWhy, useOrderWhy } from './OrderWhy.jsx';
import { PageTitleIcon } from '../../ui/PageTitleIcon.jsx';
import { PriceMark, PriceSummaryChip, PriceWhyDialog } from './priceCheck.jsx';
import { AiWhyCard, aiForSupplier, aiGap, aiWhy, aiWithOffer, wholeAiItems } from './aiQtyWhy.jsx';
import { OwExportCard, OwSupplierPicker, OW_EXPORT_COLUMN_DEFS } from './OwSharedControls.jsx';
import { useBusyCard } from '../../ui/pulse/busyCard.jsx';
import { PulseMonitor } from '../../ui/pulse/PulseMonitor.jsx';
import {
  owDefaultExportSettings, readOwExportSettings, writeOwExportSettings, owExportDateFolder, owSaveExport,
  owSafeFileName, owSafePathSegment,
} from './OwExportKit.js';

// Local equivalent of supplier-stock-client's App.jsx PROCUREMENT_UI bundle
// (see file header note) — same five pieces, assembled here instead of
// threaded in as a prop.
const PROCUREMENT_UI = {
  IntelPanel: OrderIntelligence,
  DocumentCard: OwDocumentCard,
  ExportCard: OwExportCard,
  SupplierPicker: OwSupplierPicker,
  exportKit: {
    columnDefs: OW_EXPORT_COLUMN_DEFS,
    defaults: owDefaultExportSettings,
    read: readOwExportSettings,
    write: writeOwExportSettings,
    dateFolder: owExportDateFolder,
    save: owSaveExport,
    safeFileName: owSafeFileName,
    safePathSegment: owSafePathSegment,
  },
};

// Monthly Trend: look back 6 calendar months, draw the latest 4 that have
// data, or 5 when the detail column is wide enough.
const PW_TREND_FIT = { fetch: 6, min: 4, max: 5 };

// Mirrors App.jsx's isSuperAdmin (this file never imports App.jsx back, see
// PROCUREMENT_UI comment) -- used only to lock the export card's file
// type/columns to the tenant's superadmin-set defaults for every other role.
function pwIsSuperAdmin(session) {
  const roles = session?.user?.roles || [];
  const roleNames = roles.map((role) => String(role?.role_name || role?.role || '').toLowerCase().replace(/[^a-z]/g, ''));
  return roleNames.some((name) => name.includes('superadmin') || name.includes('platformowner'));
}

// Procurement -- ONE workspace (owner ruling 2026-10-25): the Order
// Workspace's model (legacy OrderNMC order via /api/legacy-order, its
// processes Qty Check -> Pending Order / Rejected -> By Supplier -> Supplier
// Orders -> Export, its keys and Finalize) in the UniNex Purchase Manager
// design: process tabs, product grid | Supplier Recommendation cards | product
// detail column, totals footer. The old Order Workspace stays untouched.
//
// Supplier cards come from the platform recommendation (store + product code,
// suggestionPanel.jsx); a card's real supplier code is resolved to the
// store's legacy UnifiedSupplierCODE before it is assigned.
//
// Order Workspace building blocks (detail panels, record card, export card,
// supplier picker, export file helpers) come in through `ui`, so this file
// never imports App.jsx back.

const PW_PROCESSES = [
  { key: 'qty', label: 'Qty Check', view: 'qty' },
  // Abnormal = the Qty Check rows (same loader, same Or Qty keys) limited to
  // products with a 5x abnormal bill still to review.
  { key: 'abnormal', label: 'Abnormal', view: 'qty', abnormal: true },
  { key: 'pending', label: 'Pending Order', view: 'pending', scope: 'order' },
  { key: 'rejected', label: 'Rejected', view: 'pending', scope: 'rejected' },
  { key: 'supplier', label: 'By Supplier', view: 'supplier' },
  { key: 'assigned', label: 'Supplier Orders', view: 'assigned' },
];
// Website (owner 2026-11-04): the open, unassigned products checked one by one
// on the supplier's own site in the Sites panel (siteCheckBar.jsx).
const PW_SUPPLIER_MODES = [['history', 'History'], ['stock', 'Live Stock'], ['all', 'All products'], ['site', 'Website']];
const PW_EXPORT_NAME_TAG = { stock: 'Live Stock', all: 'All Products', site: 'Website' };
const PW_PRODUCT_TYPES =['All', 'Pharma', 'Non Pharma'];
const PW_STATE_LABEL = { pending: 'Not Reviewed', checked: 'Reviewed', rejected: 'Rejected', assigned: 'Assigned', closed: 'Closed' };
const PW_DETAIL_TABS = [['summary', 'Summary'], ['history', 'History'], ['decisions', 'Decisions']];
// Skip modes -- the platform's skipModes.ts codes (backend repository.
// SKIP_MODES). The two "Until next" skips carry into later orders until the
// product sells again; Current Order is this order only.
const PW_SKIP_MODES = [['current_refresh', 'Current Order'], ['until_next_sales', 'Until Next Sales'], ['until_next_demand', 'Until Next Demand']];
const PW_SKIP_MODE_KEY = 'nexora.desktop.pwSkipMode';

// Grid columns. #, Product, Or Qty and State are always shown; the rest are
// toggled in ⚙ and also hide themselves when no row of the list carries the
// field (each process returns a different shape).
const PW_COLUMNS = [
  { key: 'sno', label: 'S.No', width: 56, align: 'right', fixed: true },
  { key: 'name', label: 'Product', fixed: true },
  { key: 'offer', label: '🎁', width: 34, align: 'center', title: 'Free-qty offer in purchase history' },
  // Same positions as the Order Workspace grid: QCheck/state, Or Qty, Stock,
  // Pack, Desc, Sls Qty, MRP, LRD, LSD, Max Qty, Wanted, then supplier extras.
  { key: 'state', label: 'State', fixed: true },
  { key: 'qty', label: 'Or Qty', width: 88, align: 'right', fixed: true },
  { key: 'xfer', label: 'Transfer', width: 90, title: 'Packs coming from another store (store transfer request)' },
  // Export remark, next to the final qty (owner 2026-11-04): fills with the
  // offer the qty matches ("9+1"), or the operator types a short note
  // ("12%"). Export file only -- never saved to the order.
  { key: 'xremark', label: 'Remark', menu: 'Export remark', width: 64,
    title: 'Export remark: goes into the order export only, not saved to the order. Fills with the offer the qty matches (9+1); type up to 10 characters (12%, 9+1)' },
  // Org Qty sits just before AI Qty so the two read side by side (AI review).
  { key: 'org', label: 'Org Qty', width: 60, align: 'right', title: 'Original order qty from the order process' },
  // AI suggested qty (backend modules/ai_order_qty): forecast sales over the
  // order's cover days minus stock and pending (last order sent to a supplier,
  // not received yet). Read-only; super admin only (owner 2026-12-09).
  { key: 'ai', label: 'AI Qty', width: 56, align: 'right',
    title: 'AI suggested qty (packs): forecast sales for the cover days minus stock and pending orders' },
  // AI review (owner 2026-12-10): AI Qty minus Org Qty, and the main reason
  // in a few words (the row panel shows the full working, aiQtyWhy.jsx).
  { key: 'aidiff', label: 'AI−Org', width: 56, align: 'right', title: 'AI Qty minus Org Qty (packs): red = AI orders less, green = AI orders more' },
  { key: 'aiwhy', label: 'AI Why', menu: 'AI reason', width: 140, title: 'Main reason for the AI qty; select the row for the full working' },
  { key: 'stock', label: 'Stock', width: 52, align: 'right' },
  // The picked supplier's live stock + its offer sit right after Stock
  // (owner 2026-11-04), so both are read together with the store's stock.
  { key: 'sstock', label: 'S.Stock', width: 58, align: 'right', title: "Supplier's own live stock" },
  { key: 'soffer', label: 'S.Offer', width: 56, align: 'right', title: "Supplier's live offer for this product (sch + free)" },
  { key: 'pack', label: 'Pack', width: 44, align: 'right' },
  { key: 'unit', label: 'Unit', width: 56 },
  { key: 'sls', label: 'Sls Qty', width: 54, align: 'right', title: 'Sales qty in the order window' },
  { key: 'mrp', label: 'MRP', width: 62, align: 'right' },
  { key: 'lrd', label: 'LPD', width: 40, align: 'right', title: 'Days since last purchase (received)' },
  { key: 'lsd', label: 'LSD', width: 40, align: 'right', title: 'Days since last sale' },
  { key: 'maxqty', label: 'Max Qty', width: 58, align: 'right', title: 'Largest single sale' },
  // Wider than the old 88px clip ("Regular Or...") without pushing the grid
  // into a horizontal scrollbar at 1366. A saved width still wins. The cell
  // title carries the full value when it does not fit.
  { key: 'wanted', label: 'Wanted', width: 116 },
  { key: 'disc', label: 'Disc', width: 46, align: 'right' },
  { key: 'minqty', label: 'Min Qty', width: 58, align: 'right' },
  { key: 'rack', label: 'Rack', width: 60 },
  { key: 'remarks', label: 'Remarks', menu: 'Order remarks', width: 130 },
  // Optional extras (off by default; ticked in ⚙ settings).
  { key: 'code', label: 'Code', width: 64, align: 'right', title: 'Product code' },
  { key: 'diff', label: 'Diff', width: 54, align: 'right', title: 'Or Qty minus Org Qty' },
  { key: 'type', label: 'Type', width: 76, title: 'Pharma / Non Pharma' },
  { key: 'offerpat', label: 'Last Offer', width: 64, align: 'right', title: 'Last free-qty offer seen in purchases (base + free)' },
  { key: 'lrddate', label: 'Last GRN', width: 68, align: 'right', title: 'Last received date' },
  { key: 'lsddate', label: 'Last Sale', width: 68, align: 'right', title: 'Last sale date' },
  // Fast-mover cover rule (owner 2026-11-29): which plan the line uses --
  // at the far right (owner 2026-12-10: not beside Or Qty) --
  // normal (13/18) or fast (8/10) -- and a click switches it; plus the packs
  // coming by store transfer from another store's non-moving stock.
  { key: 'cover', label: 'Cover', width: 74, align: 'center', title: 'Days plan of the line: normal (13/18) or ⚡ fast mover (8/10). Click to switch.' },
  // Last column: the assigned supplier (owner ruling) -- it shows itself as
  // soon as any listed row is assigned (empty columns hide).
  { key: 'supplier', label: 'Supplier', width: 150 },
  // Row actions (Assign / Unassign / Remove ×): always the LAST column (owner
  // 2026-11-29). Not movable and never in the saved column order, so an old
  // saved layout can't push it elsewhere; shown only while a supplier is picked.
  { key: 'act', label: 'Action', width: 112, align: 'center', fixed: true },
];
// sno + name always lead; every other column can be moved in ⚙ settings.
const PW_LEAD_KEYS = ['sno', 'name'];
const PW_TAIL_KEYS = ['act'];
const PW_MOVABLE_KEYS = PW_COLUMNS.map((c) => c.key).filter((k) => !PW_LEAD_KEYS.includes(k) && !PW_TAIL_KEYS.includes(k));
const PW_OPTIONAL_COLUMNS = PW_COLUMNS.filter((c) => !c.fixed);
// Wanted is optional (off by default, owner ruling) -- enable it in ⚙.
const PW_DEFAULT_COLUMNS = ['cover', 'xfer', 'xremark', 'ai', 'aidiff', 'aiwhy', 'offer', 'pack', 'stock', 'sstock', 'soffer', 'sls', 'lsd', 'lrd', 'mrp', 'disc', 'minqty', 'rack', 'supplier'];
// Columns added after people saved their own column list: switched on once
// for them too (they can still untick them in ⚙).
const PW_ADDED_COLUMNS = [['nexora.desktop.pwCoverColsAdded', ['cover', 'xfer']], ['nexora.desktop.pwAiColAdded', ['ai']], ['nexora.desktop.pwAiWhyColsAdded', ['aidiff', 'aiwhy']]];
// Shown to a super admin only (the AI Qty trial).
const PW_AI_KEYS = new Set(['ai', 'aidiff', 'aiwhy']);
// Shown on an empty list (nothing to probe for data yet).
const PW_EMPTY_LIST_COLUMNS = new Set(['xremark', 'offer', 'pack', 'unit', 'stock', 'sls', 'lsd', 'lrd', 'mrp', 'maxqty', 'wanted']);
const PW_ROW_HEIGHT = { compact: 28, normal: 32, large: 38 };
// Export remarks: short notes only (owner: 8-10 characters, no essays).
const PW_NOTE_MAX = 10;
const PW_NOTES_PREFIX = 'nexora.desktop.pwExportRemarks::';
// Product (the one flexible column) never shrinks below this; past it the
// grid scrolls sideways inside its own box instead of hiding the name.
const PW_PRODUCT_MIN = 170;
// Column spacing (⚙ settings, owner 2026-12-10): Tight (default) narrows
// the cell padding and these columns; a width the operator set still wins.
const PW_SPACINGS = [['tight', 'Tight'], ['normal', 'Normal']];
const PW_TIGHT_WIDTHS = {
  sno: 44, qty: 70, cover: 62, xfer: 76, xremark: 48, org: 52, ai: 44, aidiff: 50, aiwhy: 116,
  stock: 46, sstock: 52, soffer: 50, pack: 40, sls: 50, mrp: 58, lrd: 36, lsd: 36, maxqty: 50, disc: 40, minqty: 50,
};

const PW_STATUS_STYLES = [['tick', 'Tick'], ['text', 'Text']];
const PW_GEAR_PATH = 'M19.14 12.94c.04-.3.06-.61.06-.94s-.02-.64-.07-.94l2.03-1.58a.49.49 0 0 0 .12-.61l-1.92-3.32a.49.49 0 0 0-.59-.22l-2.39.96a7 7 0 0 0-1.62-.94l-.36-2.54a.48.48 0 0 0-.48-.41h-3.84a.47.47 0 0 0-.47.41l-.36 2.54c-.59.24-1.13.57-1.62.94l-2.39-.96a.48.48 0 0 0-.59.22L2.74 8.87a.47.47 0 0 0 .12.61l2.03 1.58c-.05.3-.09.63-.09.94s.02.64.07.94l-2.03 1.58a.49.49 0 0 0-.12.61l1.92 3.32c.12.22.37.29.59.22l2.39-.96c.5.38 1.03.7 1.62.94l.36 2.54c.05.24.24.41.48.41h3.84c.24 0 .44-.17.47-.41l.36-2.54c.59-.24 1.13-.56 1.62-.94l2.39.96c.22.08.47 0 .59-.22l1.92-3.32a.47.47 0 0 0-.12-.61l-2.01-1.58ZM12 15.6a3.6 3.6 0 1 1 0-7.2 3.6 3.6 0 0 1 0 7.2Z';
const PW_EXPORT_KEY_MAP = {
  productCode: 'product_code', productName: 'product_name', orderQty: 'order_qty',
  saleUnit: 'sale_unit', mrp: 'mrp', discount: 'discount', category: 'category',
  subLocation: 'sub_location', rack: 'rack',
  // These two were missing, so checking "Supplier Code"/"Supplier Name" in
  // the export dialog sent `undefined` (-> JSON null) inside `columns`,
  // which the backend's `columns: list[str]` schema rejects with a 422
  // ("Unprocessable Entity") — see OW_EXPORT_COLUMN_DEFS in
  // OwSharedControls.jsx and _EXPORT_COLUMN_MAP in order_export.py.
  supplierProductCode: 'supplier_product_code', supplierProductName: 'supplier_product_name',
};

// One row shape for every process. Qty Check / Pending rows come lowercase,
// By Supplier / Supplier Orders rows PascalCase (the legacy queries' own
// shapes); `raw` keeps the original for anything not mapped here.
function pwNorm(view, r) {
  if (view === 'qty' || view === 'pending') {
    return {
      raw: r, code: r.productcode, key: pwKey(r.productcode), name: r.productname,
      qty: r.orderqty, org: r.orgorderqty ?? r.orderqty,
      stock: r.totalstock, pack: r.saleunit, unit: r.unitdescription, sls: r.slsqty, mrp: r.mrp,
      lrd: r.lastreceiveddate, lsd: r.lastsaledate, maxqty: r.maxsaleqty, wanted: r.wantedtype,
      offer: Boolean(r.IsOffer), type: r.producttypename, remarks: r.remarks ?? null,
      qtycheck: view === 'pending' ? 1 : 0, status: 0, supplier: null, skipReason: r.SkipReason ?? null,
    };
  }
  return {
    raw: r, code: r.ProductCode, key: pwKey(r.ProductCode), name: r.ProductName,
    qty: r.OrderQty, org: r.OrgOrderQty ?? r.OrderQty,
    stock: r.TotalStock, pack: r.SaleUnit, unit: r.UnitDescription, sls: r.SLSQty, mrp: r.MRP,
    lrd: r.LastReceivedDate ?? r.lastreceiveddate, lsd: r.LastSaleDate ?? r.lastsaledate,
    maxqty: r.MaxSaleQty ?? r.maxsaleqty, wanted: r.WantedType, offer: Boolean(r.IsOffer), type: r.ProductTypeName,
    qtycheck: r.Qtycheck == null ? null : Number(r.Qtycheck),
    status: view === 'assigned' ? 1 : (Number(r.Status) || 0),
    supplier: r.OrSupplier ?? null, sstock: r.S_Stock, sch: r.Sch, free: r.Free, disc: r.Discount, minqty: r.MinQty, rack: r.Rack,
    remarks: r.Remarks ?? null, skipReason: r.SkipReason ?? null,
  };
}

// Status 1 = assigned to a supplier, 2 = closed by Compare; otherwise the
// Qty Check result (server Qtycheck or reviewed in this session) with qty 0
// meaning "don't order" (Rejected).
function pwState(row, reviewedHere) {
  if (row.status === 1) return 'assigned';
  if (row.status === 2) return 'closed';
  if (!(row.qtycheck === 1 || reviewedHere)) return 'pending';
  return Number(row.qty) > 0 ? 'checked' : 'rejected';
}

function pwQty(value) {
  if (value === null || value === undefined || value === '') return '—';
  const n = Number(value) + 0; // no "-0"
  return Number.isFinite(n) ? n.toLocaleString(undefined, { maximumFractionDigits: 2 }) : '—';
}
function pwMoney(value) {
  if (value === null || value === undefined || value === '') return '—';
  const n = Number(value);
  return Number.isFinite(n) ? n.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : '—';
}
function pwRupees(value) {
  const text = pwMoney(value);
  return text === '—' ? text : `₹${text}`;
}
function pwDate(value) {
  if (!value) return '—';
  const parts = String(value).slice(0, 10).split('-');
  return parts.length === 3 ? `${parts[2]}/${parts[1]}/${parts[0].slice(2)}` : String(value);
}
function pwDateTime(value) {
  if (!value) return '';
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return '';
  return `${pwDate(value)} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
}
// Whole days since a date (LSD / LPD).
function pwDaysAgo(value) {
  if (!value) return '—';
  const then = new Date(String(value).slice(0, 10));
  if (Number.isNaN(then.getTime())) return '—';
  const days = Math.floor((Date.now() - then.getTime()) / 86400000);
  return days < 0 ? '—' : String(days);
}
function pwCleanName(name) {
  return String(name ?? '').replace(/\s+/g, ' ').trim();
}
// Backspace with nothing left to delete doubles as "don't order".
function pwIsClearKeypress(e) {
  const el = e.target;
  return el.value === '' || (el.selectionStart === 0 && el.selectionEnd === String(el.value).length);
}
function pwLoad(key, fallback) {
  try { const v = localStorage.getItem(key); return v == null ? fallback : JSON.parse(v); } catch { return fallback; }
}
function pwSave(key, value) {
  try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* best effort */ }
}
function pwAsArray(value) {
  return Array.isArray(value) ? value : Array.isArray(value?.items) ? value.items : [];
}
function pwHasValue(row, key) {
  if (key === 'offer') return row.offer;
  if (key === 'code') return Boolean(row.key);
  if (key === 'diff') return row.org != null;
  if (key === 'lrddate') return Boolean(row.lrd);
  if (key === 'lsddate') return Boolean(row.lsd);
  if (key === 'offerpat') return Number(row.raw?.LastOfferFreeQty) > 0;
  const v = row[key];
  return v !== null && v !== undefined && v !== '';
}

// AI mode: more than one earlier order of the product sent to a supplier and
// not received yet (backend _mark_pending) -- warn before ordering again.
function PendingOrdersCard({ rows, name }) {
  const open = rows.filter((h) => Number(h.PendingQty) > 0);
  if (open.length < 2) return null;
  const total = open.reduce((t, h) => t + Number(h.PendingQty || 0), 0);
  return (
    <div className="pw-pending-card" role="alert">
      <div className="pw-pending-head">
        <span className="pw-pending-icon" aria-hidden="true">⏳</span>
        <strong className="pw-pending-name" title={name}>{name}</strong>
        <span className="pw-pending-text">{open.length} earlier orders not received yet</span>
        <span className="pw-pending-total">{pwQty(total)} packs pending</span>
      </div>
      <div className="pw-pending-list">
        <table>
          <thead><tr><th>Ordered on</th><th>Supplier</th><th className="ow-num">Ordered</th><th className="ow-num">Received</th><th className="ow-num">Pending</th></tr></thead>
          <tbody>
            {open.map((h, i) => (
              <tr key={i}>
                <td>{pwDate(h.OrderDate)}</td>
                <td className="pw-pending-sup" title={h.Orsupplier || ''}>{pwCleanName(h.Orsupplier) || '—'}</td>
                <td className="ow-num">{pwQty(h.Orqty)}</td>
                <td className="ow-num">{pwQty(h.ReceivedQty)}</td>
                <td className="ow-num"><b>{pwQty(h.PendingQty)}</b></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

// Row height / weight follow the operator's Order Workspace layout settings.
function pwReadLayout() {
  const saved = pwLoad('nexora.desktop.owLayout', {}) || {};
  return {
    rowSize: ['compact', 'normal', 'large'].includes(saved.rowSize) ? saved.rowSize : 'normal',
    rowWeight: saved.rowWeight === 'bold' ? 'bold' : 'normal',
  };
}

function PwIcon({ path }) {
  return <svg viewBox="0 0 24 24" aria-hidden="true"><path d={path} /></svg>;
}

function PwQtyDiff({ from, to }) {
  const diff = Number(to) - Number(from);
  if (!Number.isFinite(diff) || diff === 0) return null;
  const up = diff > 0;
  const body = Math.abs(diff).toLocaleString(undefined, { maximumFractionDigits: 2 });
  return (
    <span className={`ow-qty-diff ${up ? 'ow-qty-diff-up' : 'ow-qty-diff-down'}`} title={`Original ${pwQty(from)} (${up ? '+' : '-'}${body})`}>
      {up ? '▲' : '▼'}{body}
    </span>
  );
}

export default function ProcurementWorkspace({ settings, hidden, productScope = null, orderAlert = null }) {
  const { IntelPanel, DocumentCard, ExportCard, SupplierPicker, exportKit } = PROCUREMENT_UI;
  // Reconstructs the shape every unchanged `session.user.*` read below
  // expects (see file header) — not a new session mechanism, just this
  // app's own logged-in user wrapped the way the source's session prop was.
  const { user } = useAuth();
  const session = useMemo(() => ({ user }), [user]);

  // ---- store: legacy order DB name (NMC, NMW...) = platform store_code ----
  const [stores, setStores] = useState([]);
  const [store, setStore] = useState(() => {
    try { return localStorage.getItem('nexora.desktop.pwLegacyStore') || ''; } catch { return ''; }
  });
  const [platformStores, setPlatformStores] = useState([]);
  const [suppliers, setSuppliers] = useState([]);
  // Declared here (not nearer its other use further down) because an
  // earlier useEffect's dependency array already references tenantId --
  // dependency arrays are evaluated during render, so the const had to be
  // readable before that point or it throws a temporal-dead-zone
  // ReferenceError the moment this screen renders (found 2026-11-13 via
  // live ERP-sidebar click-through testing; no existing test renders this
  // component, so it had never been exercised before).
  const platformStore = platformStores.find((s) => String(s.store_code || '').toUpperCase() === String(store).toUpperCase()) || null;
  const tenantId = platformStore?.tenant_id || settings?.tenantId || session?.user?.tenant_id || '';

  // ---- process / data ----
  const [processKey, setProcessKey] = useState('qty');
  const process = PW_PROCESSES.find((p) => p.key === processKey) || PW_PROCESSES[0];
  const view = process.view;
  const [supplierMode, setSupplierMode] = useState('history');
  const [supplier, setSupplier] = useState(null);
  const siteMode = view === 'supplier' && supplierMode === 'site';
  // "Check in site" on History / Live Stock / All products: the same website
  // check over that view's rows, without switching to the Website view.
  const [siteCheckOn, setSiteCheckOn] = useState(false);
  useEffect(() => { setSiteCheckOn(false); }, [supplierMode, supplier?.supplier_code, store]);
  const siteChecking = siteMode || (view === 'supplier' && siteCheckOn);
  const [rows, setRows] = useState([]);
  const [loading, setLoading] = useState(false);
  // Cached rows are on screen while the live read runs (gridRowsCache.js).
  const [refreshing, setRefreshing] = useState(false);
  // Where the grid's rows came from: { source: 'cache'|'live', at, rows, failed? } (GridCacheChip).
  const [gridInfo, setGridInfo] = useState(null);
  const gridKeyRef = useRef(null);
  // Row changes made while a refresh is in flight (key -> patch, or null for a
  // dropped row), laid over the fresh rows so a save is not undone by them.
  const localPatchesRef = useRef(new Map());
  const [error, setError] = useState('');
  const [banner, setBanner] = useState('');
  useEffect(() => {
    if (!orderAlert) return;
    clearStoreGridCache(orderAlert.store);
    setStore(orderAlert.store);
    setProcessKey('qty');
    setReloadTick((t) => t + 1);
    setBanner(`New order${orderAlert.orderNo ? ` #${orderAlert.orderNo}` : ''} for ${orderAlert.store}: Qty Check${productScope ? ` (${productScope})` : ''} is ready.`);
  }, [orderAlert?.nonce]); // eslint-disable-line react-hooks/exhaustive-deps
  // Export & Mail: can the picked supplier be mailed + the centre success card.
  const [mailInfo, setMailInfo] = useState(null);
  const [mailSent, setMailSent] = useState(null);
  const closeMailSent = useCallback(() => setMailSent(null), []);
  const [workflow, setWorkflow] = useState(null);
  const [orderHeader, setOrderHeader] = useState(null);
  const [reloadTick, setReloadTick] = useState(0);
  // Fast-mover lines of the current order + open store transfers into it
  // (coverTransfers.jsx); both follow the grid's reloads.
  const cover = useOrderCover(store, reloadTick);
  const transfers = useOpenTransfers(store, reloadTick);
  const [coverBusy, setCoverBusy] = useState(null);
  const [fastOpen, setFastOpen] = useState(false);
  const [xferOpen, setXferOpen] = useState(false);
  const [xferBusy, setXferBusy] = useState(false);

  // ---- working set (cleared on every reload) ----
  const [edits, setEdits] = useState({});
  const [reviewedHere, setReviewedHere] = useState(() => new Set());
  const [stickyKeys, setStickyKeys] = useState(() => new Set());
  const [removedKeys, setRemovedKeys] = useState(() => new Set());
  const [savingKey, setSavingKey] = useState(null);
  // Qty Check / skip saves the HO did not take (connection lost): key ->
  // { store, code, name, kind: 'qty'|'skip', value, mode }. The grid keeps
  // showing the operator's value, they retry in the background, and export /
  // finalize wait until every one is saved -- otherwise the HO's OLD qty
  // would be assigned and sent to the supplier.
  // Kept on this PC too (owner 2026-12-10): a restart while the HO is
  // unreachable keeps the queued changes and sends them when it is back.
  const [unsaved, setUnsaved] = useState(() => {
    const saved = pwLoad('nexora.desktop.pwUnsaved', {});
    return saved && typeof saved === 'object' && !Array.isArray(saved) ? saved : {};
  });
  useEffect(() => { pwSave('nexora.desktop.pwUnsaved', unsaved); }, [unsaved]);
  const unsavedRef = useRef(unsaved);
  unsavedRef.current = unsaved;
  const [assigningKey, setAssigningKey] = useState(null);
  const [selectedKey, setSelectedKey] = useState(null);

  // ---- filters ----
  const [search, setSearch] = useState('');
  // A PM's default product type (user_prefs, set in User Management): the
  // filter opens on it, and the PM may change it to All / the other type.
  const [productType, setProductType] = useState(productScope || 'All');
  useEffect(() => { setProductType(productScope || 'All'); }, [productScope]);
  const [wantedFilter, setWantedFilter] = useState('All');
  // AI review filter (super admin): lines where AI Qty is below / above Org Qty, biggest gap first.
  const [aiFilter, setAiFilter] = useState('all');

  // ---- layout / settings ----
  const [layout, setLayout] = useState(pwReadLayout);
  const [skipMode, setSkipMode] = useState(() => {
    const saved = pwLoad(PW_SKIP_MODE_KEY, 'current_refresh');
    return PW_SKIP_MODES.some(([code]) => code === saved) ? saved : 'current_refresh';
  });
  useEffect(() => { pwSave(PW_SKIP_MODE_KEY, skipMode); }, [skipMode]);
  const [statusStyle, setStatusStyle] = useState(() => (pwLoad('nexora.desktop.pwStatusStyle2', 'tick') === 'text' ? 'text' : 'tick'));
  const [shownCols, setShownCols] = useState(() => {
    const saved = pwLoad('nexora.desktop.pwLegacyColumns4', null);
    let kept = PW_DEFAULT_COLUMNS;
    if (Array.isArray(saved)) {
      kept = saved.filter((k) => PW_OPTIONAL_COLUMNS.some((c) => c.key === k));
      PW_ADDED_COLUMNS.forEach(([flag, keys]) => {
        if (pwLoad(flag, false) === true) return;
        kept = [...kept, ...keys.filter((k) => !kept.includes(k))];
        pwSave(flag, true);
      });
    }
    // Org Qty beside AI Qty for the AI review, once, for a super admin.
    if (isSuperAdmin(user) && pwLoad('nexora.desktop.pwAiOrgColAdded', false) !== true) {
      if (!kept.includes('org')) kept = [...kept, 'org'];
      pwSave('nexora.desktop.pwAiOrgColAdded', true);
    }
    return kept;
  });
  // Column position + width overrides (⚙ settings), saved per PC like the
  // Order Workspace grids. Keys missing from an older save keep their
  // default slot.
  const [colOrder, setColOrder] = useState(() => {
    const order = pwColumnOrder(pwLoad('nexora.desktop.pwColumnOrder4', null), PW_MOVABLE_KEYS);
    // Cover moved to the far right (owner 2026-12-10), once for a saved order too.
    if (pwLoad('nexora.desktop.pwCoverRightMoved', false) === true) return order;
    pwSave('nexora.desktop.pwCoverRightMoved', true);
    const rest = order.filter((k) => k !== 'cover');
    const at = rest.indexOf('supplier');
    return at < 0 ? [...rest, 'cover'] : [...rest.slice(0, at), 'cover', ...rest.slice(at)];
  });
  const [colWidths, setColWidths] = useState(() => {
    const saved = pwLoad('nexora.desktop.pwColumnWidths', null);
    return saved && typeof saved === 'object' && !Array.isArray(saved) ? saved : {};
  });
  const [detailHidden, setDetailHidden] = useState(() => pwLoad('nexora.desktop.pwDetailHidden', false) === true);
  // 🌐 Sites: the supplier portals take the right-hand columns (owner 2026-11-04).
  const [webOn, setWebOn] = useState(() => pwLoad('nexora.desktop.pwWebPanel', false) === true);
  // ⚡ Auto Assign: one-click, assign the whole reviewed order to the best
  // supplier by purchase history (bulkAssign.jsx / legacyAutoAssign) -- no
  // website, no per-supplier screen switching.
  const [bulkOpen, setBulkOpen] = useState(false);
  const [bulkSel, setBulkSel] = useState(null);
  // Auto Assign gate: confirm live stock on the supplier's own site before
  // assigning (for suppliers that have a web order portal).
  const [assignCheckStock, setAssignCheckStock] = useState(() => pwLoad('nexora.desktop.pwAssignCheckStock', true) !== false);
  // Supplier stock compare card under the current row (By Supplier /
  // Supplier Orders); on by default, ⚙ turns it off per PC.
  const [compareOn, setCompareOn] = useState(() => pwLoad('nexora.desktop.pwCompareCard', true) !== false);
  // The other-supplier stock card under the current row, switched separately
  // from the compare badges (Settings: "Show other-supplier stock card").
  // Default (owner 2026-11-29): hidden for super admin, shown for purchase
  // managers; either can flip it in ⚙ and the choice is kept per PC. New key
  // (…Show2): the old one was auto-saved as "on" for everyone, which would
  // have masked the new default.
  const [compareCardOn, setCompareCardOn] = useState(() => {
    const saved = pwLoad('nexora.desktop.pwCompareCardShow2', null);
    return saved == null ? !pwIsSuperAdmin(session) : saved !== false;
  });
  // Detail panels: show/hide, dock (middle/side/bottom) and order, saved per PC.
  const [panels, setPanels] = useState(() => pwNormalizePanels(pwLoad('nexora.desktop.pwPanels', null)));
  const setPanel = (key, patch) => setPanels((cur) => cur.map((p) => (p.key === key ? { ...p, ...patch } : p)));
  const movePanel = (index, dir) => setPanels((cur) => {
    const j = index + dir;
    if (j < 0 || j >= cur.length) return cur;
    const next = [...cur];
    [next[index], next[j]] = [next[j], next[index]];
    return next;
  });
  const [settingsOpen, setSettingsOpen] = useState(false);
  const settingsRef = useRef(null);
  const [record, setRecord] = useState(null);
  const [decisions, setDecisions] = useState({ loading: false, rows: [] });
  // Latest GRN of the product the detail panels last loaded (OrderIntelligence
  // onLatest: cost, PTR, MRP, discount, received, free, supplier, dates).
  const [latestGrn, setLatestGrn] = useState(null);
  const onLatestPurchase = useCallback((info) => {
    setLatestGrn((cur) => (cur && info && JSON.stringify(cur) === JSON.stringify(info) ? cur : info));
  }, []);

  // ---- export ----
  const [exportSettings, setExportSettings] = useState(exportKit.defaults);
  const [exportOpen, setExportOpen] = useState(false);
  const [splitCount, setSplitCount] = useState(0);
  // An order placed with the HO / warehouse supplier (the store's Ho_code, e.g.
  // NMW for Nathan stores) is split 17 products per file unless the operator
  // types another number.
  const HO_SPLIT_DEFAULT = 17;
  const splitDefault = (() => {
    const ho = stores.find((s) => String(s.store_name || s.name || '').toUpperCase() === String(store || '').toUpperCase())?.ho_code;
    return ho && supplier && String(supplier.supplier_code).split(',').map((x) => x.trim()).includes(String(ho).trim()) ? HO_SPLIT_DEFAULT : 0;
  })();
  const toWarehouse = splitDefault > 0;
  const [exportDefaults, setExportDefaults] = useState(null);
  const canEditExportLock = pwIsSuperAdmin(session);
  const [exporting, setExporting] = useState(false);
  useBusyCard(exporting, 'Exporting the order…');
  const [removingUnavailable, setRemovingUnavailable] = useState(false);
  const [lastExport, setLastExport] = useState(null);
  const [waSendOpen, setWaSendOpen] = useState(false);
  const [waContactOpen, setWaContactOpen] = useState(false);
  const exportBtnRef = useRef(null);

  const gridRef = useRef(null);
  const qtyRefs = useRef([]);
  const rowRefs = useRef([]);

  useEffect(() => { if (!hidden) setLayout(pwReadLayout()); }, [hidden]);
  useEffect(() => { pwSave('nexora.desktop.pwStatusStyle2', statusStyle); }, [statusStyle]);
  const [colSpacing, setColSpacing] = useState(() => (pwLoad('nexora.desktop.pwColSpacing', 'tight') === 'normal' ? 'normal' : 'tight'));
  useEffect(() => { pwSave('nexora.desktop.pwColSpacing', colSpacing); }, [colSpacing]);
  const tight = colSpacing === 'tight';
  useEffect(() => { pwSave('nexora.desktop.pwLegacyColumns4', shownCols); }, [shownCols]);
  useEffect(() => { pwSave('nexora.desktop.pwColumnOrder4', colOrder); }, [colOrder]);
  useEffect(() => { pwSave('nexora.desktop.pwColumnWidths', colWidths); }, [colWidths]);
  useEffect(() => { pwSave('nexora.desktop.pwDetailHidden', detailHidden); }, [detailHidden]);
  useEffect(() => { pwSave('nexora.desktop.pwWebPanel', webOn); }, [webOn]);
  useEffect(() => { pwSave('nexora.desktop.pwAssignCheckStock', assignCheckStock); }, [assignCheckStock]);
  useEffect(() => { pwSave('nexora.desktop.pwCompareCard', compareOn); }, [compareOn]);
  useEffect(() => { pwSave('nexora.desktop.pwCompareCardShow2', compareCardOn); }, [compareCardOn]);
  useEffect(() => { pwSave('nexora.desktop.pwPanels', panels); }, [panels]);
  useEffect(() => { if (store) { try { localStorage.setItem('nexora.desktop.pwLegacyStore', store); } catch { /* best effort */ } } }, [store]);
  useEffect(() => {
    exportKit.read().then((loaded) => {
      if (loaded._migratedSupplierWiseOff || loaded._migratedFileFormatXls) exportKit.write(loaded);
      setExportSettings(loaded);
    });
  }, [exportKit]);
  useEffect(() => {
    if (!tenantId) return;
    let live = true;
    procurementExportDefaults(tenantId)
      .then((d) => { if (live) setExportDefaults(d?.locked ? d : null); })
      .catch(() => { if (live) setExportDefaults(null); });
    return () => { live = false; };
  }, [tenantId]);
  // A non-super-admin with tenant defaults set is locked to them: force the
  // file type/columns onto exportSettings (rows-per-file stays untouched).
  useEffect(() => {
    if (!exportDefaults || canEditExportLock) return;
    setExportSettings((cur) => {
      const columns = { ...cur.columns };
      exportKit.columnDefs.forEach((c) => { columns[c.key] = exportDefaults.columns.includes(c.key); });
      const next = { ...cur, fileFormat: exportDefaults.file_format, columns };
      exportKit.write(next);
      return next;
    });
  }, [exportDefaults, canEditExportLock, exportKit]);
  const exportLocked = Boolean(exportDefaults) && !canEditExportLock;
  const updateExportSettings = (patch) => setExportSettings((cur) => {
    const next = { ...cur, ...patch };
    exportKit.write(next);
    return next;
  });
  useEffect(() => {
    if (!settingsOpen) return undefined;
    const onDown = (e) => { if (!settingsRef.current?.contains(e.target)) setSettingsOpen(false); };
    const onKey = (e) => { if (e.key === 'Escape') { e.stopPropagation(); setSettingsOpen(false); } };
    document.addEventListener('mousedown', onDown);
    window.addEventListener('keydown', onKey, true);
    return () => { document.removeEventListener('mousedown', onDown); window.removeEventListener('keydown', onKey, true); };
  }, [settingsOpen]);

  // ---- stores ----
  useEffect(() => {
    legacyStores()
      .then((list) => {
        const arr = pwAsArray(list);
        setStores(arr);
        setStore((cur) => (cur && arr.some((s) => s.store_name === cur) ? cur : (arr[0]?.store_name || '')));
      })
      .catch((e) => setError(e.message));
    listStores().then((list) => setPlatformStores(pwAsArray(list))).catch(() => setPlatformStores([]));
  }, []);

  // The store's legacy supplier list: the By Supplier picker AND the card ->
  // UnifiedSupplierCODE resolution.
  // A failed load used to leave the list silently empty until a restart (the
  // app asks right at start-up, when the session/HO route can still be settling).
  // Retry a few times, then show the reason and let the picker ask again.
  const [suppliersError, setSuppliersError] = useState('');
  const [suppliersTick, setSuppliersTick] = useState(0);
  const [suppliersLoaded, setSuppliersLoaded] = useState(false);
  useEffect(() => {
    setSuppliers([]); setSupplier(null); setSuppliersError(''); setSuppliersLoaded(false);
    if (!store) return undefined;
    let cancelled = false;
    let timer;
    const delays = [1500, 4000, 10000];
    const load = (attempt) => {
      legacySuppliers(store, '')
        .then((r) => { if (!cancelled) { setSuppliers(pwAsArray(r)); setSuppliersError(''); setSuppliersLoaded(true); } })
        .catch((e) => {
          if (cancelled) return;
          if (attempt < delays.length) timer = setTimeout(() => load(attempt + 1), delays[attempt]);
          else setSuppliersError((e && e.message) || 'Could not load the supplier list');
        });
    };
    load(0);
    return () => { cancelled = true; clearTimeout(timer); };
  }, [store, suppliersTick]);

  const loadWorkflow = useCallback(() => {
    if (!store) return;
    legacyOrderWorkflow(store).then(setWorkflow).catch((e) => setError(e.message));
  }, [store]);
  useEffect(() => { setWorkflow(null); setOrderHeader(null); }, [store]);
  useEffect(() => { loadWorkflow(); }, [loadWorkflow]);
  useEffect(() => {
    if (!store) return undefined;
    let cancelled = false;
    legacyOrderHeader(store)
      .then((r) => { if (!cancelled) setOrderHeader(r); })
      .catch(() => { if (!cancelled) setOrderHeader({ error: true }); });
    return () => { cancelled = true; };
  }, [store, reloadTick]);

  // Back on this screen after time elsewhere: reload if the order moved
  // (regenerated or edited elsewhere) -- same fingerprint as Order Workspace.
  const wasHidden = useRef(hidden);
  const leftFingerprint = useRef(null);
  useEffect(() => {
    if (hidden) {
      if (orderHeader?.order_id != null) leftFingerprint.current = `${orderHeader.order_id}|${orderHeader.updated_at ?? ''}`;
    } else if (wasHidden.current && store) {
      legacyOrderHeader(store).then((fresh) => {
        if (fresh.order_id == null) return;
        const fp = `${fresh.order_id}|${fresh.updated_at ?? ''}`;
        if (leftFingerprint.current !== null && leftFingerprint.current !== fp) {
          setBanner('Order data changed elsewhere — the latest order has been loaded.');
          setReloadTick((t) => t + 1);
        }
        setOrderHeader(fresh);
      }).catch(() => {});
    }
    wasHidden.current = hidden;
  }, [hidden, store]); // eslint-disable-line react-hooks/exhaustive-deps

  // While this screen is open: a new order generated elsewhere (Order
  // Process on the web page) must replace the grid. The hidden->shown check
  // above never fires if the operator stays on this screen, which left a
  // fresh NMS order unseen (2026-10-26). Checks every minute and when the
  // app window regains focus. Also while the screen is hidden (owner
  // 2026-12-10): a new order is loaded into this PC's grid cache in the
  // background, so opening Procurement shows it at once.
  const orderIdRef = useRef(null);
  useEffect(() => { orderIdRef.current = orderHeader?.order_id ?? null; }, [orderHeader]);
  useEffect(() => {
    if (!store) return undefined;
    let cancelled = false;
    const check = () => {
      legacyOrderHeader(store).then((fresh) => {
        if (cancelled || fresh?.order_id == null) return;
        if (orderIdRef.current != null && String(fresh.order_id) !== String(orderIdRef.current)) {
          setBanner(`New order #${fresh.order_no ?? fresh.order_id} (${fresh.order_id}) generated — loaded.`);
          clearStoreGridCache(store);
          setReloadTick((t) => t + 1);
          loadWorkflow();
        }
        setOrderHeader(fresh);
      }).catch(() => {});
    };
    const timer = setInterval(check, 60000);
    window.addEventListener('focus', check);
    return () => { cancelled = true; clearInterval(timer); window.removeEventListener('focus', check); };
  }, [hidden, store, loadWorkflow]);

  // ---- grid data for the active process ----
  useEffect(() => {
    if (!store) return undefined;
    let cancelled = false;
    setError(''); setSelectedKey(null);
    setReviewedHere(new Set()); setStickyKeys(new Set()); setRemovedKeys(new Set());
    localPatchesRef.current = new Map();
    // A reload must not hide a qty the HO has not saved yet.
    const pendingEdits = () => Object.fromEntries(Object.entries(unsavedRef.current)
      .filter(([, u]) => u.store === store && u.kind === 'qty' && String(u.orderId ?? '') === String(orderIdRef.current ?? '')).map(([key, u]) => [key, u.value]));
    const needsPick = view !== 'qty' && view !== 'pending' && !(view === 'supplier' && (supplierMode === 'all' || supplierMode === 'site')) && !supplier;
    const key = needsPick ? null : gridCacheKey(store, view, supplier?.supplier_code, view === 'supplier' ? supplierMode : '');
    gridKeyRef.current = key;
    const entry = key ? readGridCacheEntry(key) : null;
    const cached = entry?.rows ?? null;
    setEdits(pendingEdits());
    if (cached) { setRows(cached); setLoading(false); setRefreshing(true); setGridInfo({ source: 'cache', at: entry.at, rows: cached.length }); }
    else { setRows([]); setLoading(true); setRefreshing(false); setGridInfo(null); }
    let req;
    if (view === 'qty') req = legacyQtyCheckRows(store);
    else if (view === 'pending') req = legacyPendingOrderRows(store);
    else if (view === 'supplier') {
      // Served from this PC's order cache when it has one (orderCacheLocal.jsx), else live SQL.
      if (supplierMode === 'all' || supplierMode === 'site') req = orderCache.allOpen(store, () => legacyAllOpenOrders(store));
      else if (supplier) {
        const { supplier_code: code } = supplier;
        req = orderCache.bySupplier(store, code, supplierMode, () => legacyOrdersBySupplier(store, code, supplierMode));
      }
    } else if (supplier) req = legacyAssignedOrders(store, supplier.supplier_code);
    if (!req) { setLoading(false); setRefreshing(false); return undefined; }
    req
      .then((r) => {
        if (cancelled) return;
        const patches = localPatchesRef.current;
        const fresh = pwCollapseRows(pwAsArray(r).map((row) => pwNorm(view, row)))
          .filter((row) => patches.get(row.key) !== null)
          .map((row) => (patches.has(row.key) ? { ...row, ...patches.get(row.key) } : row));
        localPatchesRef.current = new Map();
        setRows(fresh);
        if (key) writeGridCache(key, fresh);
        setGridInfo({ source: 'live', at: Date.now(), rows: fresh.length, hadCache: Boolean(cached) });
        if (!cached) setEdits(pendingEdits());
      })
      .catch((e) => {
        if (cancelled) return;
        if (cached) setGridInfo((cur) => (cur ? { ...cur, failed: true } : cur));
        setError(cached ? `Showing the last loaded rows — refresh failed: ${e.message}` : e.message);
      })
      .finally(() => { if (!cancelled) { setLoading(false); setRefreshing(false); } });
    return () => { cancelled = true; };
  }, [store, view, supplier, supplierMode, reloadTick]);
  useEffect(() => {
    const key = gridKeyRef.current;
    if (!key || loading || refreshing || !rows.length) return undefined;
    const timer = setTimeout(() => { if (gridKeyRef.current === key) writeGridCache(key, rows); }, 800);
    return () => clearTimeout(timer);
  }, [rows, loading, refreshing]);
  useEffect(() => { setExportOpen(false); }, [processKey]);

  // AI suggested qty for the current order, keyed by product code -- super
  // admin only. The HO scores a new order on first request (a few seconds)
  // or in its own loop; an HO without the feature returns no items, so the
  // column stays hidden.
  const superAdmin = isSuperAdmin(user);
  const [aiQty, setAiQty] = useState({});
  // Normal order / AI powered order (owner 2026-12-10, super admin): AI mode
  // shows the AI columns, filter and working, and the Or Qty box of every
  // line not reviewed yet starts at the AI qty -- saved like any edit when
  // the line is reviewed (Enter). Normal mode is the plain screen.
  const [orderMode, setOrderMode] = useState(() => (pwLoad('nexora.desktop.pwOrderMode', 'normal') === 'ai' ? 'ai' : 'normal'));
  useEffect(() => { pwSave('nexora.desktop.pwOrderMode', orderMode); }, [orderMode]);
  const aiOn = superAdmin && orderMode === 'ai';
  // By Supplier too (owner 2026-12-11, for Live Stock): an open line not
  // Qty-Checked yet starts at the AI qty, and Assign saves it. Website
  // check keeps its own cart qty.
  const aiQtyView = view === 'qty' || (view === 'supplier' && supplierMode !== 'site');
  const aiDefault = (row) => {
    const s = aiOn && aiQtyView && row.status === 0 && Number(row.qtycheck || 0) === 0 ? aiView[row.key] : null;
    return s ? Math.max(0, Math.ceil((Number(s.qty) || 0) - 1e-9)) : null;
  };
  // The Or Qty a line shows before any edit: the AI qty in AI mode, else the order's.
  const baseQty = (row) => aiDefault(row) ?? row.qty;
  useEffect(() => {
    if (!store || hidden || !superAdmin) { setAiQty({}); return undefined; }
    let cancelled = false;
    let timer = null;
    setAiQty({});
    // A new order may still be scoring (NMW 2026-12-18: 5 min), and an empty
    // or failed answer left AI order mode on the Org qty until the order was
    // reopened: ask again every 30 s until the AI qty is there.
    const load = (tries) => legacyAiQty(store, orderHeader?.order_id ?? null)
      .catch(() => ({ order_id: -1 }))
      .then((r) => {
        if (cancelled) return;
        const items = r?.items || {};
        // order_id null = AI off on this HO / no order: nothing to wait for.
        if (Object.keys(items).length) setAiQty(wholeAiItems(items));
        else if (r?.order_id != null && tries > 1) timer = setTimeout(() => load(tries - 1), 30000);
      });
    load(20);
    return () => { cancelled = true; clearTimeout(timer); };
  }, [store, hidden, superAdmin, orderHeader?.order_id]);

  // ---- supplier live stock: S.Stock / S.Offer columns, compare card ----
  // Loaded for every view (one cheap call per store): S.Stock / S.Offer fill
  // in History / All products / Supplier Orders, not only Live Stock, and the
  // offer remark reads in-stock suppliers' offers in Qty Check / Pending.
  // The ⚙ compare setting only gates the badge + card.
  const supplierView = view === 'supplier' || view === 'assigned';
  const compare = useSupplierCompare({ store, enabled: true, reloadKey: reloadTick });
  const currentCodes = useMemo(() => (supplier ? String(supplier.supplier_code).split(',').map((c) => c.trim()).filter(Boolean) : []), [supplier]);
  // The picked supplier's stock + offer for a row: Live Stock rows carry
  // their own SupplierStock line; other views look it up. null = the
  // supplier does not list the product (no stock).
  const supplierStock = useCallback((row) => {
    if (row.sstock != null) return { stock: row.sstock, sch: row.sch, free: row.free, offer: pwOfferText(row.sch, row.free) };
    const line = supplierView ? pwSupplierLine(compare.byCode[row.key], currentCodes) : null;
    return line ? { stock: line.stock, sch: line.sch, free: line.free, offer: pwOfferText(line.sch, line.free) } : null;
  }, [supplierView, compare.byCode, currentCodes]);
  // Supplier views (owner 2026-12-14): the AI qty follows how the store buys
  // from the picked supplier (its own bills' offer / billing unit / box --
  // backend detail.by_sup), then that supplier's live offer: half an offer or
  // more takes whole offers, less with stock in hand waits for sales
  // (aiQtyWhy.aiForSupplier / aiWithOffer). An order to the warehouse never
  // takes an offer (owner 2026-12-15: it buys the offer, sends stores loose).
  const aiView = useMemo(() => {
    if (!supplierView) return aiQty;
    const byKey = new Map(rows.map((r) => [r.key, r]));
    const out = {};
    for (const [k, s] of Object.entries(aiQty)) {
      const row = byKey.get(k);
      const sup = row ? supplierStock(row) : null;
      const own = aiForSupplier(s, currentCodes);
      out[k] = toWarehouse ? own : aiWithOffer(own, sup?.sch, sup?.free);
    }
    return out;
  }, [aiQty, rows, supplierView, supplierStock, currentCodes, toWarehouse]);

  const finalized = workflow?.status === 'FINALIZED';
  // Supplier-wise WhatsApp: saved targets + auto-send while assigning.
  const supplierWa = useSupplierWhatsApp({
    store, exportKit, exportSettings,
    columnsFor: () => exportKit.columnDefs.filter((c) => c.required || exportSettings.columns[c.key]).map((c) => PW_EXPORT_KEY_MAP[c.key]).filter(Boolean),
    remarksFor: () => exportRemarks(),
    orderNo: workflow?.order_no != null ? String(workflow.order_no) : workflow?.order_id != null ? String(workflow.order_id) : '',
    onBanner: setBanner, onError: setError,
  });
  const supplierContact = supplier ? supplierWa.contacts[String(supplier.supplier_code)] : null;

  // ---- abnormal sales (open order's products); first load opens on them ----
  // Reloads only for a new order or the ⟳ button -- not on every export /
  // assign tick: the server read is heavy and overlapping copies starved the
  // export itself (2026-11-02).
  const [abnTick, setAbnTick] = useState(0);
  const abnormal = useAbnormalSales({
    enabled: Boolean(store) && orderHeader != null,
    key: `${store}|${orderHeader?.order_id ?? ''}|${abnTick}`,
    load: () => legacyAbnormalSales(store),
    save: (productCode, bill, value) => legacySetDontConsider(store, {
      product_code: String(productCode), bill_no: bill.bill_no, bill_date: bill.bill_date, dont_consider: value,
    }),
  });
  // Products whose bills were marked in THIS session keep their strip and stay
  // listed (so a mark can be undone); on the next load a product whose every
  // flagged bill is "don't consider" (level 'reviewed') is not shown again.
  const [abnTouched, setAbnTouched] = useState(() => new Set());
  useEffect(() => { setAbnTouched(new Set()); }, [store, reloadTick]);
  const toggleAbnormal = useCallback((productCode, bill, value) => {
    setAbnTouched((cur) => new Set(cur).add(pwKey(productCode)));
    return abnormal.toggle(productCode, bill, value);
  }, [abnormal.toggle]); // eslint-disable-line react-hooks/exhaustive-deps
  const abnInfo = (key) => {
    const info = abnormal.byCode[key];
    return info && (info.level !== 'reviewed' || abnTouched.has(key)) ? info : null;
  };
  // The Qty Check "Abnormal sales" list: 5x-rule products only (3x warnings
  // show their bills when the row is reviewed).
  const abnormalKeys = useMemo(() => new Set(abnormal.items.filter((i) => i.level === 'abnormal').map((i) => pwKey(i.product_code))), [abnormal.items]);
  // A new store starts on Qty Check. Abnormal opens only when the operator
  // clicks its tab (the tab count still shows how many are waiting).
  useEffect(() => { setProcessKey((k) => (k === 'abnormal' ? 'qty' : k)); }, [store]);
  const pickProcess = setProcessKey;
  const abnormalView = Boolean(process.abnormal);

  // ---- filtering ----
  const term = search.trim().toLowerCase();
  const visible = useMemo(() => rows.filter((r) => {
    if (removedKeys.has(r.key)) return false;
    const sticky = stickyKeys.has(r.key);
    if (process.scope === 'order' && !(Number(r.qty) > 0) && !sticky) return false;
    if (process.scope === 'rejected' && Number(r.qty) > 0 && !sticky) return false;
    if (abnormalView && !abnormalKeys.has(r.key) && !abnTouched.has(r.key) && !sticky) return false;
    if (siteMode && !(r.status === 0 && Number(r.qty) > 0) && !sticky) return false;
    if (term && !pwCleanName(r.name).toLowerCase().includes(term) && !r.key.includes(term)) return false;
    if (productType !== 'All' && r.type !== productType) return false;
    if (wantedFilter !== 'All' && (r.wanted ?? '—') !== wantedFilter) return false;
    if (aiOn && aiFilter !== 'all') {
      const g = aiGap(aiView[r.key], r.org);
      if (g == null) return false;
      if (aiFilter === 'lower' && !(g < 0)) return false;
      if (aiFilter === 'higher' && !(g > 0)) return false;
      if (aiFilter === 'same' && g !== 0) return false;
      if (aiFilter === 'zero' && !(Number(aiView[r.key].qty) === 0 && Number(r.org) > 0)) return false;
    }
    return true;
  }).sort((a, b) => (!aiOn || aiFilter === 'all' ? 0 : Math.abs(aiGap(aiView[b.key], b.org) ?? 0) - Math.abs(aiGap(aiView[a.key], a.org) ?? 0))),
  [rows, removedKeys, stickyKeys, process.scope, abnormalView, abnormalKeys, abnTouched, siteMode, term, productType, wantedFilter, aiFilter, aiView, aiOn]);
  const aiSummary = useMemo(() => {
    let org = 0; let ai = 0; let lower = 0; let higher = 0; let same = 0;
    rows.forEach((r) => {
      const g = aiGap(aiView[r.key], r.org);
      if (g == null) return;
      org += Number(r.org || 0); ai += Number(aiView[r.key].qty || 0);
      if (g < 0) lower += 1; else if (g > 0) higher += 1; else same += 1;
    });
    return { org, ai, lower, higher, same, lines: lower + higher + same };
  }, [rows, aiView]);
  useEffect(() => { if (!aiOn && aiFilter !== 'all') setAiFilter('all'); }, [aiOn, aiFilter]);
  const wantedOptions = useMemo(() => [...new Set(rows.map((r) => r.wanted ?? '—'))].sort(), [rows]);
  useEffect(() => { if (wantedFilter !== 'All' && !wantedOptions.includes(wantedFilter)) setWantedFilter('All'); }, [wantedOptions, wantedFilter]);

  // Price check (owner 2026-11-29): as soon as a supplier's list loads, every
  // product's last purchase cost with THIS supplier is compared with the
  // cheapest other supplier's (same source as the Supplier Recommendation
  // panel). Red = another supplier was cheaper (loss), green = best price.
  // Keyed on the joined product list, so qty edits / assigns don't refetch.
  const [priceCheck, setPriceCheck] = useState({ byCode: {}, loading: false, error: '' });
  const priceStoreId = platformStore?.store_id || '';
  const priceCodesKey = useMemo(() => [...new Set(rows.map((r) => String(r.key || '').trim()).filter(Boolean))].join(','), [rows]);
  const priceSupplierKey = currentCodes.join(',');
  useEffect(() => {
    if (!supplierView || !priceSupplierKey || !priceStoreId || !tenantId || !priceCodesKey) {
      setPriceCheck({ byCode: {}, loading: false, error: '' });
      return undefined;
    }
    let cancelled = false;
    setPriceCheck((cur) => ({ ...cur, loading: true, error: '' }));
    procurementPriceCheck(tenantId, priceStoreId, priceSupplierKey.split(','), priceCodesKey.split(','))
      .then((r) => { if (!cancelled) setPriceCheck({ byCode: r?.products || {}, loading: false, error: '' }); })
      .catch((e) => { if (!cancelled) setPriceCheck({ byCode: {}, loading: false, error: e?.message || 'Price check failed' }); });
    return () => { cancelled = true; };
  }, [supplierView, priceSupplierKey, priceStoreId, tenantId, priceCodesKey]);
  const priceSummary = useMemo(() => {
    let loss = 0; let best = 0;
    visible.forEach((r) => {
      const v = priceCheck.byCode[r.key]?.verdict;
      if (v === 'loss') loss += 1; else if (v === 'best') best += 1;
    });
    return { loss, best };
  }, [visible, priceCheck.byCode]);
  // "Last Stock Update" under Live Stock: newest SupplierStock import time
  // among the picked supplier's compare lines (each import stamps them all).
  const stockUpdatedAt = useMemo(() => {
    let latest = '';
    for (const lines of Object.values(compare.byCode)) {
      for (const l of lines || []) {
        if (l.updated_at && l.updated_at > latest && currentCodes.includes(l.supplier_code)) latest = l.updated_at;
      }
    }
    return latest;
  }, [compare.byCode, currentCodes]);
  // The export remark box stays on even while every remark is empty.
  const hasValue = (r, key) => (key === 'xremark' ? true : key === 'sstock' ? supplierStock(r) != null
    : key === 'soffer' ? Boolean(supplierStock(r)?.offer)
      : key === 'cover' ? cover.byKey.has(r.key)
        : key === 'xfer' ? transfers.byKey.has(r.key)
          : PW_AI_KEYS.has(key) ? aiOn && aiView[r.key] != null : pwHasValue(r, key));

  const columns = useMemo(() => [...PW_LEAD_KEYS, ...colOrder.filter((k) => !PW_TAIL_KEYS.includes(k)), ...PW_TAIL_KEYS].map((k) => PW_COLUMNS.find((c) => c.key === k)).filter((c) => {
    if (!c) return false;
    if (c.key === 'act') return (view === 'supplier' || view === 'assigned') && Boolean(supplier);
    if (c.fixed) return true;
    if (!shownCols.includes(c.key)) return false;
    return rows.length ? rows.some((r) => hasValue(r, c.key)) : PW_EMPTY_LIST_COLUMNS.has(c.key);
  }).map((c) => {
    // State is just the status now (actions live in the last 'act' column).
    // A bare tick/dash needs no more than the header.
    if (c.key === 'state') return { ...c, width: process.scope === 'rejected' ? 160 : statusStyle === 'text' ? 136 : tight ? 46 : 52 };
    if (c.key === 'act') return { ...c, width: siteChecking ? 150 : c.width };
    return { ...c, width: pwColumnWidth((tight && PW_TIGHT_WIDTHS[c.key]) || c.width, colWidths[c.key]) };
  }),
  [shownCols, colOrder, colWidths, rows, view, statusStyle, supplier, process.scope, supplierStock, siteChecking,
    cover.byKey, transfers.byKey, aiView, aiOn, tight]);
  // The grid column is only as wide as its columns need: Product is sized to
  // the longest name in the list (190-320px), so on a wide screen the spare
  // width goes to the panels instead of an empty Product column. Narrow
  // screens shrink the grid first (it scrolls sideways past PW_PRODUCT_MIN).
  const gridWidth = useMemo(() => {
    let longest = 0;
    for (const r of rows) longest = Math.max(longest, String(r.name || '').length);
    const nameWidth = Math.min(320, Math.max(190, Math.round(longest * 7.4) + 30));
    return columns.reduce((t, c) => t + (c.width || 0), 0) + nameWidth + 18;
  }, [rows, columns]);
  const moveCol = (key, dir) => setColOrder((cur) => {
    const i = cur.indexOf(key);
    const j = i + dir;
    if (i < 0 || j < 0 || j >= cur.length) return cur;
    const next = [...cur];
    [next[i], next[j]] = [next[j], next[i]];
    return next;
  });
  const resetColumns = () => { setShownCols(PW_DEFAULT_COLUMNS); setColOrder(pwColumnOrder(null, PW_MOVABLE_KEYS)); setColWidths({}); };

  // Keep a valid selection: first visible row once the grid lands.
  useEffect(() => {
    if (loading) return;
    if (!visible.some((r) => r.key === selectedKey)) setSelectedKey(visible[0]?.key ?? null);
  }, [visible, loading, selectedKey]);
  const selectedIndex = visible.findIndex((r) => r.key === selectedKey);
  const selected = selectedIndex >= 0 ? visible[selectedIndex] : (rows.find((r) => r.key === selectedKey) || null);

  // ---- supplier stock compare (card under the current row) ----
  const compareLines = selected && supplierView && compareOn && compareCardOn ? compare.byCode[selected.key] : null;
  const selectedSup = selected ? supplierStock(selected) : null;
  // Any live-stock line at all: a lone current-supplier line still gets the
  // slim "no other supplier has stock -- place here" card.
  const cardKey = compareLines?.length && selectedIndex >= 0 ? selected.key : null;

  // ---- virtualized grid ----
  // Sizes are cached per product, and the carded row under its own key: when
  // the card moves on, the row falls back to its plain measured height. Keyed
  // by index, a row kept its row+card size after the card left (its <tr> never
  // resized, so it was never re-measured) -- every product walked past grew to
  // ~170px in the model and the grid stopped rendering rows mid-screen.
  const getItemKey = useCallback((i) => {
    const key = visible[i]?.key ?? i;
    return key === cardKey ? `${key}|card` : key;
  }, [visible, cardKey]);
  const virt = useVirtualizer({
    count: visible.length,
    getScrollElement: () => gridRef.current,
    estimateSize: () => PW_ROW_HEIGHT[layout.rowSize] || 32,
    getItemKey,
    overscan: 14,
  });
  // The card is a second <tr> under the row: the row's virtual size becomes
  // row + card (the row skips measureElement while it carries the card), so
  // the rows below keep their real offsets.
  const cardIndexRef = useRef(-1);
  cardIndexRef.current = cardKey ? selectedIndex : -1;
  const cardObserver = useRef(null);
  const cardRowRef = useCallback((el) => {
    cardObserver.current?.disconnect();
    cardObserver.current = null;
    if (!el) return;
    const measure = () => {
      const tr = el.previousElementSibling;
      const i = cardIndexRef.current;
      if (i >= 0 && tr && el.isConnected) virt.resizeItem(i, tr.offsetHeight + el.offsetHeight);
    };
    cardObserver.current = new ResizeObserver(measure);
    cardObserver.current.observe(el);
    measure();
  }, [virt]);

  // The abnormal-sales note above the grid shrinks the grid's viewport when
  // it appears/changes; re-scroll so the current row never ends up hidden
  // below it. Retried once after the virtualizer has re-measured the box.
  const abnStripKey = selected && abnInfo(selected.key) ? `${selected.key}|${abnormalView}` : '';
  useEffect(() => {
    if (!abnStripKey || selectedIndex < 0) return undefined;
    const timers = [0, 150].map((ms) => setTimeout(() => revealRow(selectedIndex), ms));
    return () => timers.forEach(clearTimeout);
  }, [abnStripKey]); // eslint-disable-line react-hooks/exhaustive-deps

  // Keep row i on screen, VB.NET style (dgvMain_RowEnter sets
  // FirstDisplayedScrollingRowIndex every 20 rows): when the current row
  // runs past the bottom of the grid, it becomes the TOP row (page jump);
  // moving above the top brings it back to the top. Done by hand on the
  // real row -- the virtualizer's scrollToIndex ignores the sticky header
  // and the horizontal scrollbar, and its delayed re-scroll used to override
  // our correction and leave the current row hidden below the grid.
  // Returns false when the row isn't rendered yet.
  function revealRow(i) {
    const box = gridRef.current;
    const tr = rowRefs.current[i]?.parentElement;
    if (!box || !tr) return false;
    const head = box.querySelector('thead')?.offsetHeight || 0;
    const top = tr.offsetTop;
    // The compare card under the row counts as part of it.
    const card = tr.nextElementSibling?.classList.contains('pw-cmp-tr') ? tr.nextElementSibling.offsetHeight : 0;
    const bottom = top + tr.offsetHeight + card;
    if (bottom > box.scrollTop + box.clientHeight || top < box.scrollTop + head) {
      box.scrollTop = Math.max(0, top - head);
    }
    return true;
  }

  function focusRow(index) {
    if (!visible.length) return;
    const i = Math.min(Math.max(index, 0), visible.length - 1);
    setSelectedKey(visible[i].key);
    // A far jump (row not rendered yet): let the virtualizer bring it in,
    // then the attempt below pins it with revealRow.
    if (!rowRefs.current[i]?.isConnected) virt.scrollToIndex(i, { align: 'start' });
    const attempt = (left) => requestAnimationFrame(() => {
      const input = qtyRefs.current[i];
      const el = input && !input.disabled ? input : rowRefs.current[i];
      if (el && el.isConnected) {
        el.focus({ preventScroll: true });
        revealRow(i);
      } else if (left > 0) attempt(left - 1);
    });
    attempt(6);
  }

  // The pending-orders card / abnormal-sales strip open above the grid after the
  // row is picked and shrink it, which pushed the current row out of sight
  // (owner 2026-12-14): bring it back whenever the grid's height changes.
  const selectedIndexRef = useRef(-1);
  selectedIndexRef.current = visible.findIndex((r) => r.key === selectedKey);
  useEffect(() => {
    const box = gridRef.current;
    if (!box || typeof ResizeObserver === 'undefined') return undefined;
    let height = box.clientHeight;
    const ro = new ResizeObserver(() => {
      if (box.clientHeight === height) return;
      height = box.clientHeight;
      if (selectedIndexRef.current >= 0) revealRow(selectedIndexRef.current);
    });
    ro.observe(box);
    return () => ro.disconnect();
  }, [loading, hidden]); // eslint-disable-line react-hooks/exhaustive-deps

  // Land on row 0 once a grid finishes loading (VB FocusOrderQtyCell), unless
  // the operator is already somewhere else on the page.
  useEffect(() => {
    if (loading || hidden || !visible.length) return undefined;
    const frame = requestAnimationFrame(() => {
      const active = document.activeElement;
      if (!active || active === document.body) focusRow(0);
    });
    return () => cancelAnimationFrame(frame);
  }, [loading, view]); // eslint-disable-line react-hooks/exhaustive-deps

  // ---- row mutations ----
  const patchRow = (key, patch) => {
    const patches = localPatchesRef.current;
    patches.set(key, { ...(patches.get(key) || {}), ...patch });
    setRows((cur) => cur.map((r) => (r.key === key ? { ...r, ...patch } : r)));
  };
  const dropEdit = (key) => setEdits((cur) => { const n = { ...cur }; delete n[key]; return n; });
  const addTo = (setter, key) => setter((cur) => new Set(cur).add(key));
  const valueOf = (row) => pwWholeQty(edits[row.key] ?? baseQty(row));

  // ---- Website check (By Supplier -> Website) ----
  // The supplier's site in the Sites panel; its HO portal list comes up from
  // the panel so the bar can name the linked site.
  const webRef = useRef(null);
  // The selected supplier's own web-order portal (fed by the WebPanel, which
  // reads it from the supplier's OrderSuppliers row). null = no site set.
  const [sitePortal, setSitePortal] = useState(null);
  // ProductCode -> this supplier's own product code, from SupplierProductMatch
  // (owner 2026-11-07): search the site by code when it's already known.
  const [siteCodes, setSiteCodes] = useState({});
  useEffect(() => {
    let cancelled = false;
    if (!store || !supplier?.supplier_code) { setSiteCodes({}); return undefined; }
    (async () => {
      try {
        const r = await legacySupplierMatchCodes(store, supplier.supplier_code);
        if (!cancelled) setSiteCodes(r?.codes || {});
      } catch { if (!cancelled) setSiteCodes({}); }
    })();
    return () => { cancelled = true; };
  }, [store, supplier?.supplier_code]);
  const site = useSiteCheck({
    webRef, rows: siteChecking ? visible : [], siteUrl: sitePortal?.url || '', supplierName: supplier ? pwCleanName(supplier.supplier_name) : '', qtyOf: valueOf, nameOf: (r) => pwCleanName(r.name),
    codeOf: (r) => siteCodes[r.product_code || r.code] || '',
    resetKey: `${store}|${supplier?.supplier_code || ''}|${siteChecking}|${orderHeader?.order_id ?? ''}`,
    // The product being checked is the current row (no focus taken).
    onStep: (row) => {
      const i = visible.findIndex((r) => r.key === row.key);
      if (i < 0) return;
      setSelectedKey(row.key);
      if (rowRefs.current[i]?.isConnected) revealRow(i); else virt.scrollToIndex(i, { align: 'center' });
    },
  });
  useEffect(() => { if (siteChecking) setWebOn(true); }, [siteChecking]);
  // Checking on the site always shows the supplier's own portal, not
  // whichever tab the panel was last on.
  useEffect(() => {
    if (!siteChecking || !sitePortal?.url) return undefined;
    const t = setTimeout(() => {
      const web = webRef.current;
      if (!web) return;
      const host = (u) => { try { return new URL(u).host; } catch { return ''; } };
      if (host(web.url()) !== host(sitePortal.url)) web.openUrl(sitePortal.url);
    }, 300);
    return () => clearTimeout(t);
  }, [siteChecking, sitePortal?.url]);
  // Harvest the supplier's catalog -> SupplierStock (then Live Stock shows it).
  // orderAt = today's order's generation time (order_id is YYYYMMDDHHMMSS), so
  // the hook auto-harvests a supplier whose stock is older than this order.
  const orderAt = useMemo(() => {
    const id = String(orderHeader?.order_id ?? '');
    const m = id.match(/^(\d{4})(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})$/);
    return m ? `${m[1]}-${m[2]}-${m[3]}T${m[4]}:${m[5]}:${m[6]}` : null;
  }, [orderHeader]);
  const harvestHook = useHarvest({ webRef, store, supplierCode: supplier?.supplier_code || '', supplierName: supplier ? pwCleanName(supplier.supplier_name) : '', orderAt });
  // The separate "Map supplier products" review (fuzzy-confirm / manual map).
  const matchReview = useMatchReview({ store, supplierCode: supplier?.supplier_code || '' });
  const [showMapReview, setShowMapReview] = useState(false);
  const [siteAssigning, setSiteAssigning] = useState(false);
  // Confirm: assign every In-cart / Available product to the supplier, one by one (the
  // same assign as Enter); stops at the first failure.
  async function confirmSiteOrder() {
    const picks = visible.filter((r) => ['cart', 'available'].includes(site.marks[r.key]?.state) && r.status === 0);
    if (!supplier || !picks.length) return false;
    setSiteAssigning(true);
    let done = 0;
    try {
      for (const row of picks) {
        const res = await toggleAssign(row);
        if (res?.status !== 1) break;
        done += 1;
      }
    } finally {
      setSiteAssigning(false);
    }
    setBanner(`Website order: assigned ${done} of ${picks.length} product(s) to ${supplier.supplier_name}.`);
    return done === picks.length;
  }

  // ⚡ Auto Assign with the live-stock gate (owner 2026-11-05): history picks
  // each product's supplier (the proposals); then, for any supplier that has
  // a web order portal, the product is confirmed IN STOCK on that supplier's
  // own site before it is assigned. Suppliers with no portal are assigned by
  // history as-is (no site to check). Read-only on the sites -- it searches
  // and reads stock, never adds to a cart or places an order.
  async function assignWithStockCheck(pickedRows) {
    const sleep = (ms) => new Promise((r) => { setTimeout(r, ms); });
    const groups = new Map();           // supplier_code -> { portal, name, items, codes }
    const historyOnly = [];             // supplier has no portal site
    // Each supplier's web-order site comes from its own OrderSuppliers row.
    const portalCache = new Map();
    // Known SupplierProductCode per product, from SupplierProductMatch (owner
    // 2026-11-07): search the supplier's site by ITS code when we already know
    // it, instead of typing the product name -- see siteCheckOne.
    const codesCache = new Map();
    for (const r of pickedRows) {
      let portal = portalCache.get(r.supplier_code);
      if (portal === undefined) {
        try { portal = (await legacySupplierPortal(store, r.supplier_code))?.portal || null; }
        catch { portal = null; }
        portalCache.set(r.supplier_code, portal);
      }
      if (!portal || !portal.url) { historyOnly.push(r); continue; }
      let codes = codesCache.get(r.supplier_code);
      if (codes === undefined) {
        try { codes = (await legacySupplierMatchCodes(store, r.supplier_code))?.codes || {}; }
        catch { codes = {}; }
        codesCache.set(r.supplier_code, codes);
      }
      const g = groups.get(r.supplier_code) || { portal, name: pwCleanName(r.supplier_name), items: [], codes };
      g.items.push(r);
      groups.set(r.supplier_code, g);
    }
    const toAssign = historyOnly.map((r) => r.product_code);
    const report = { history: historyOnly.length, confirmed: 0, out: 0, unchecked: 0 };
    if (groups.size) {
      setWebOn(true);                   // the site runs in the web panel
      for (let t = 0; t < 40 && !webRef.current?.ready(); t += 1) await sleep(250);
    }
    for (const [, g] of groups) {
      const web = webRef.current;
      if (!web?.ready()) { report.unchecked += g.items.length; continue; }
      setBanner(`Auto Assign · opening ${g.name}…`);
      web.openUrl(g.portal.url);
      // Wait for a searchable page: RetailOrders lands on its distributor
      // list after login, so enter the distributor; other sites are ready
      // once loaded (auto sign-in runs in the main process).
      let ready = false;
      for (let t = 0; t < 60; t += 1) {
        await sleep(400);
        if (web.loading()) continue;
        const u = web.url();
        if (siteKind(u) === 'retailorders') {
          if (/prodadd/.test(u)) { ready = true; break; }
          if (/nav\/distributors/.test(u)) await web.exec(siteScript(roEnter, g.name)).catch(() => {});
        } else { ready = true; break; }
      }
      if (!ready) { report.unchecked += g.items.length; continue; }
      let avail = 0;
      for (let i = 0; i < g.items.length; i += 1) {
        const r = g.items[i];
        setBanner(`Auto Assign · ${g.name}: checking stock ${i + 1}/${g.items.length} — ${pwCleanName(r.product_name)}…`);
        let res = null;
        try { res = await siteCheckOne(web, pwCleanName(r.product_name), Number(r.order_qty) || 0, g.codes?.[r.product_code]); } catch { res = null; }
        if (res && res.state === 'blocked') { report.unchecked += 1; continue; }
        if (res && siteAvailable(res.state)) { toAssign.push(r.product_code); avail += 1; } else { report.out += 1; }
      }
      report.confirmed += avail;
    }
    const res = toAssign.length ? await legacyAutoAssign(store, toAssign) : { assigned_count: 0 };
    const parts = [`${report.history} by history`, `${report.confirmed} confirmed in stock`];
    const tail = [report.out ? `${report.out} out of stock` : '', report.unchecked ? `${report.unchecked} not checked` : ''].filter(Boolean).join(', ');
    return {
      assigned_count: res.assigned_count ?? toAssign.length,
      message: `Auto-assigned ${res.assigned_count ?? toAssign.length} (${parts.join(', ')})${tail ? ` — ${tail}, left open` : ''}.`,
    };
  }

  // ---- export remarks (owner 2026-11-04) ----
  // A short note per product that goes into the order export only -- never
  // saved to OrderNMC (its Remarks already carries the order's own notes).
  // Untyped, it shows the offer the final qty matches (9+1 -> 9, 18, 27...):
  // the picked supplier's live offer, else (no supplier picked) an in-stock
  // supplier's, else the last purchase-history offer. Typed notes ("12%",
  // "9+1") win, and are kept on this PC for the current order only; '' =
  // cleared on purpose (no auto offer either).
  const notesKey = store && orderHeader?.order_id != null ? `${PW_NOTES_PREFIX}${store}::${orderHeader.order_id}` : '';
  const [notesState, setNotesState] = useState({ key: '', map: {} });
  useEffect(() => {
    if (!notesKey) return;
    try {
      // Notes of this store's earlier orders are done with.
      Object.keys(localStorage)
        .filter((k) => k.startsWith(`${PW_NOTES_PREFIX}${store}::`) && k !== notesKey)
        .forEach((k) => localStorage.removeItem(k));
    } catch { /* storage unavailable: notes just live for this session */ }
    const saved = pwLoad(notesKey, {});
    setNotesState({ key: notesKey, map: saved && typeof saved === 'object' && !Array.isArray(saved) ? saved : {} });
  }, [notesKey, store]);
  useEffect(() => { if (notesState.key) pwSave(notesState.key, notesState.map); }, [notesState]);
  const typedNotes = notesState.key === notesKey ? notesState.map : {};
  const isTyped = (key) => Object.prototype.hasOwnProperty.call(typedNotes, key);
  const setNote = (key, text) => setNotesState((cur) => (cur.key === notesKey
    ? { ...cur, map: { ...cur.map, [key]: String(text).slice(0, PW_NOTE_MAX) } } : cur));
  const resetNote = (key) => setNotesState((cur) => {
    if (cur.key !== notesKey || !Object.prototype.hasOwnProperty.call(cur.map, key)) return cur;
    const map = { ...cur.map };
    delete map[key];
    return { ...cur, map };
  });
  function liveOffers(row) {
    const sup = supplierStock(row);
    if (sup) return [sup];
    return supplier ? [] : pwCompareSuppliers(compare.byCode[row.key], []).ranked.filter((l) => l.inStock);
  }
  const offerNote = (row) => pwOfferRemark(valueOf(row), [
    ...liveOffers(row),
    { sch: row.raw?.LastOfferBaseQty, free: row.raw?.LastOfferFreeQty, reduce: true },
  ]);
  const noteOf = (row) => (isTyped(row.key) ? typedNotes[row.key] : offerNote(row));
  // {product_code: remark} sent with an export: every typed note plus each
  // loaded row's note; the server keeps only the exported products.
  function exportRemarks() {
    const out = Object.fromEntries(Object.entries(typedNotes).map(([k, t]) => [k, String(t).trim()]).filter(([, t]) => t));
    rows.forEach((r) => { const t = String(noteOf(r) || '').trim(); if (t) out[r.key] = t; });
    return out;
  }
  function onNoteKey(e, row, index) {
    if (e.key === 'Enter') focusRow(index);
    else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') focusRow(index + (e.key === 'ArrowDown' ? 1 : -1));
    else if (e.key === 'Escape') { resetNote(row.key); focusRow(index); }
    else return;
    e.preventDefault();
    e.stopPropagation();
  }

  // The HO answered and refused the change (404 = line no longer open, 400/
  // 403/422) -- retrying can never save it, so it must not block export.
  // Connection loss, timeouts and 5xx stay queued and retried.
  const saveRefused = (e) => e?.status >= 400 && e.status < 500 && ![401, 408, 425, 429].includes(e.status);
  function rememberUnsaved(row, entry, e) {
    if (saveRefused(e)) {
      dropEdit(row.key);
      setError(`NOT SAVED: ${pwCleanName(row.name) || row.key} - the HO refused it (${e.message}). Press ⟳ to see the line as it is on the HO.`);
      return;
    }
    setUnsaved((cur) => ({ ...cur, [row.key]: { store, orderId: orderIdRef.current, code: row.code, name: pwCleanName(row.name) || `#${row.key}`, ...entry } }));
    if (entry.kind === 'qty') setEdits((cur) => ({ ...cur, [row.key]: entry.value }));
    setError(`NOT SAVED: ${pwCleanName(row.name) || row.key} (${e.message}). Your qty is kept and retried automatically; export waits until it is saved.`);
  }
  function forgetUnsaved(key) {
    setUnsaved((cur) => { if (!(key in cur)) return cur; const n = { ...cur }; delete n[key]; return n; });
  }
  // Save every pending change again; resolves to how many are still not saved.
  const flushingRef = useRef(null);
  const unsavedReasonRef = useRef('');
  function flushUnsaved() {
    if (flushingRef.current) return flushingRef.current;
    flushingRef.current = (async () => {
      let left = 0;
      const refused = [];
      for (const [key, u] of Object.entries(unsavedRef.current)) {
        try {
          if (u.kind === 'skip') await legacySkipProduct(u.store, u.code, u.mode);
          else await legacyUpdateQtyCheck(u.store, u.code, u.value);
          if (u.store === store) {
            patchRow(key, u.kind === 'skip' ? { qty: 0, qtycheck: 1, skipReason: u.mode } : { qty: u.value, qtycheck: 1 });
            addTo(setReviewedHere, key);
            dropEdit(key);
          }
          forgetUnsaved(key);
        } catch (e) {
          if (saveRefused(e)) {
            refused.push(`${u.name} (${e.message})`);
            if (u.store === store) dropEdit(key);
            forgetUnsaved(key);
          } else {
            left += 1;
            unsavedReasonRef.current = e?.message || '';
          }
        }
      }
      if (refused.length) {
        setError(`${refused.length} change(s) dropped - the HO refused them: ${refused.slice(0, 5).join(', ')}${refused.length > 5 ? ', ...' : ''}. Grid reloaded with the HO's qty.`);
        setReloadTick((t) => t + 1);
      } else if (!left) setError((cur) => (/^NOT SAVED|not saved on the HO/.test(String(cur || '')) ? '' : cur));
      return left;
    })().finally(() => { flushingRef.current = null; });
    return flushingRef.current;
  }
  // A change belongs to the order it was typed on. When the order is
  // regenerated (NMS 2026-12-02: 12:28 then 12:56) the old order's lines are
  // gone, so its queued changes can never save -- drop them instead of
  // retrying them forever and blocking export of the new order.
  useEffect(() => {
    const id = orderHeader?.order_id;
    if (id == null) return;
    const stale = Object.entries(unsavedRef.current)
      .filter(([, u]) => u.store === store && String(u.orderId ?? '') !== String(id));
    if (!stale.length) return;
    setUnsaved((cur) => { const n = { ...cur }; stale.forEach(([k]) => { delete n[k]; }); return n; });
    setEdits((cur) => { const n = { ...cur }; stale.forEach(([k]) => { delete n[k]; }); return n; });
    setError('');
    setBanner(`Order ${id} replaced the order you were editing - ${stale.length} unsaved change(s) of the old order were discarded. Review those lines again on this order.`);
  }, [orderHeader?.order_id, store]); // eslint-disable-line react-hooks/exhaustive-deps
  const unsavedCount = Object.keys(unsaved).length;
  useEffect(() => {
    if (!unsavedCount) return undefined;
    const t = setInterval(() => { flushUnsaved(); }, 10000);
    return () => clearInterval(t);
  }, [unsavedCount]); // eslint-disable-line react-hooks/exhaustive-deps
  // Export / finalize must not run on the HO's old quantities.
  async function unsavedBlocks(action) {
    if (!Object.keys(unsavedRef.current).length) return false;
    const left = await flushUnsaved();
    if (!left) return false;
    setError(`${left} qty change(s) are not saved on the HO yet (${unsavedReasonRef.current || 'connection lost'}). ${action} stopped so the old qty is not used. Retrying every 10 s - or press "Retry now".`);
    return true;
  }

  // Qty Check commit (OrderManagement Qtycheck=1 + the qty), then optionally
  // move. Focus moves first; the save runs behind it (slow remote links).
  async function commitReviewed(row, value, nextIndex) {
    if (!store || finalized || row.status === 1) { if (nextIndex != null) focusRow(nextIndex); return false; }
    if (nextIndex != null) focusRow(nextIndex);
    setSavingKey(row.key);
    try {
      await legacyUpdateQtyCheck(store, row.code, value);
      patchRow(row.key, { qty: value, qtycheck: 1 });
      addTo(setReviewedHere, row.key);
      addTo(setStickyKeys, row.key);
      dropEdit(row.key);
      forgetUnsaved(row.key);
      return true;
    } catch (e) {
      rememberUnsaved(row, { kind: 'qty', value }, e);
      return false;
    } finally {
      setSavingKey(null);
      loadWorkflow();
    }
  }

  // Esc / the Rejected mode picker: skip with a platform skip mode (server
  // sets Or Qty 0 + reviewed and, for "Until next", carries it forward).
  async function skipRow(row, mode, nextIndex) {
    if (!store || finalized || row.status === 1) { if (nextIndex != null) focusRow(nextIndex); return false; }
    if (nextIndex != null) focusRow(nextIndex);
    setSavingKey(row.key);
    try {
      await legacySkipProduct(store, row.code, mode);
      patchRow(row.key, { qty: 0, qtycheck: 1, skipReason: mode });
      addTo(setReviewedHere, row.key);
      addTo(setStickyKeys, row.key);
      dropEdit(row.key);
      forgetUnsaved(row.key);
      return true;
    } catch (e) {
      rememberUnsaved(row, { kind: 'skip', mode, value: 0 }, e);
      return false;
    } finally {
      setSavingKey(null);
      loadWorkflow();
    }
  }

  // Assign / unassign with the toolbar supplier (status 0 <-> 1 toggle).
  async function toggleAssign(row, sup = supplier) {
    if (!store || !sup || finalized) return null;
    setAssigningKey(row.key); setBanner('');
    try {
      // The shown qty: an edit, or the AI qty in AI order mode.
      const edited = edits[row.key] ?? aiDefault(row);
      if (edited != null && Number(edited) !== Number(row.qty)) {
        await legacyUpdateOrderQty(store, row.code, Number(edited));
        patchRow(row.key, { qty: Number(edited) });
        dropEdit(row.key);
        forgetUnsaved(row.key);
      }
      const res = await legacyAssignSupplier(store, row.code, sup.supplier_code, sup.supplier_name);
      if (view === 'assigned' && res.status !== 1) { localPatchesRef.current.set(row.key, null); setRows((cur) => cur.filter((r) => r.key !== row.key)); }
      else patchRow(row.key, { status: res.status, supplier: res.status === 1 ? sup.supplier_name : null, qtycheck: 1 });
      addTo(setStickyKeys, row.key);
      setBanner(res.status === 1
        ? `Assigned ${pwCleanName(row.name)} → ${sup.supplier_name} (qty ${pwQty(res.order_qty)}).`
        : `Cleared supplier from ${pwCleanName(row.name)}.`);
      if (res.status === 1) supplierWa.onAssigned(sup.supplier_code);
      return res;
    } catch (e) {
      setError(e.message);
      return null;
    } finally {
      setAssigningKey(null);
      loadWorkflow();
    }
  }

  // Delete key / ✕: drop the row from THIS list only (no DB write) -- it stays
  // open for another supplier, like VB's dgvMain.Rows.Remove.
  function removeFromList(row, index) {
    addTo(setRemovedKeys, row.key);
    requestAnimationFrame(() => focusRow(index));
  }

  // ---- Supplier Recommendation cards ----
  const suggestions = useProductSuggestions({
    tenantId, storeId: platformStore?.store_id || '', productCode: selected ? selected.key : null,
  });
  const [zone, setZone] = useState('qty');
  const [supCursor, setSupCursor] = useState(0);
  const [cardBusy, setCardBusy] = useState(false);
  const suggestRef = useRef(null);
  useEffect(() => { setZone('qty'); setSupCursor(0); setLatestGrn(null); }, [selectedKey, store]);
  useEffect(() => { invalidateProductSuggestions(); }, [reloadTick]);
  // Deep non-moving check of the selected product across every store.
  const network = useNetworkStock({
    tenantId, storeId: platformStore?.store_id || '', productCode: selected ? selected.key : null,
  });

  // ---- Fast-mover plan switch (13/18 <-> 8/10) for one line ----
  async function toggleCover(line, rule) {
    if (!store || coverBusy) return;
    setCoverBusy(line.product_code);
    try {
      const res = await setCoverRule(store, line, rule);
      const key = pwKey(line.product_code);
      cover.patch(line.product_code, { rule: res.rule, order_qty: res.order_qty });
      const wanted = rule === 'FAST' ? `Fast Mover ${line.fast_days} Days` : line.normal_wanted;
      if (rows.some((r) => r.key === key)) { patchRow(key, { qty: res.order_qty, wanted }); dropEdit(key); }
      setBanner(`${pwCleanName(line.product_name)}: ${rule === 'FAST' ? `fast ${line.fast_days}` : `normal ${line.normal_days || ''}`} days plan → order ${res.order_qty}`
        + `${res.order_qty === 0 ? ' (stock already covers it — the line leaves the review list; switch it back in ⚡ Fast movers)' : ''}.`);
    } catch (e) {
      setError(e.message || 'Could not switch the plan.');
    } finally {
      setCoverBusy(null);
    }
  }

  // ---- Cover the line from another store's non-moving / surplus stock ----
  async function transferFromStore(s, packs) {
    if (!selected || !platformStore || xferBusy) return;
    const name = pwCleanName(selected.name) || `#${selected.key}`;
    const left = Math.max(0, valueOf(selected) - packs);
    // eslint-disable-next-line no-alert
    if (!window.confirm(`Ask ${s.store_code} for ${packs} pack(s) of ${name}?\n\n`
      + `${s.store_code}: ${s.class_label}${s.days_since_sale != null ? `, last sale ${s.days_since_sale} days ago` : ', never sold'}, ${s.free_qty} free.\n`
      + `The order line keeps ${left} for suppliers.`)) return;
    setXferBusy(true);
    try {
      const res = await legacyCreateTransfer(store, selected.key, {
        tenant_id: tenantId, store_id: platformStore.store_id, from_store_id: s.store_id, packs,
      });
      patchRow(selected.key, { qty: res.order_qty_left });
      dropEdit(selected.key);
      network.refresh();
      transfers.reload();
      cover.reload();
      setBanner(`⇄ ${res.packs} pack(s) of ${name} requested from ${res.from_store_code} (transfer #${res.transfer_id}). `
        + `${res.order_qty_left} left for suppliers.`);
    } catch (e) {
      setError(e.message || 'Could not create the transfer.');
    } finally {
      setXferBusy(false);
    }
  }

  // A card's real supplier code -> the store's legacy UnifiedSupplierCODE
  // (which can join several branch codes, "107,108,109"); same-name entry
  // first when one code sits in more than one unified group.
  const legacySupplierFor = useCallback((card) => {
    const code = String(card?.supplier_code ?? '');
    const matches = suppliers.filter((s) => String(s.supplier_code).split(',').map((x) => x.trim()).includes(code));
    if (!matches.length) return null;
    const name = pwCleanName(card.supplier_name).toUpperCase();
    return matches.find((s) => pwCleanName(s.supplier_name).toUpperCase() === name) || matches[0];
  }, [suppliers]);
  const assignedCardCode = useMemo(() => {
    if (!selected || selected.status !== 1) return null;
    const hit = suggestions.suppliers.find((c) => pwCleanName(legacySupplierFor(c)?.supplier_name).toUpperCase() === pwCleanName(selected.supplier).toUpperCase());
    return hit ? hit.supplier_code : '__other__';
  }, [selected, suggestions.suppliers, legacySupplierFor]);

  async function enterSuggest(row) {
    if (webOn || (!suggestions.suppliers.length && !suggestions.loading)) return;
    if (edits[row.key] != null && Number(edits[row.key]) !== Number(row.qty) && row.status !== 1) {
      if (!(await commitReviewed(row, valueOf(row), null))) return;
    }
    const at = assignedCardCode ? suggestions.suppliers.findIndex((c) => c.supplier_code === assignedCardCode) : -1;
    setSupCursor(at >= 0 ? at : 0);
    setZone('suggest');
    setSelectedKey(row.key);
    // The panel is always mounted: focus it now. A rAF-deferred focus never
    // ran while the window was in the background (Chromium pauses rAF).
    suggestRef.current?.focus();
  }
  function exitSuggest() {
    setZone('qty');
    focusRow(selectedIndex < 0 ? 0 : selectedIndex);
  }
  async function assignFromCard(card) {
    const row = selected;
    const uni = legacySupplierFor(card);
    const refusal = pwAssignRefusal({
      card, finalized, busy: cardBusy, status: row?.status, qty: row ? valueOf(row) : 0, legacySupplier: uni, store,
    });
    if (!refusal.ok) { if (refusal.error) setError(refusal.error); return; }
    const value = valueOf(row);
    setCardBusy(true);
    try {
      if (row.qtycheck !== 1 || value !== Number(row.qty)) {
        await legacyUpdateQtyCheck(store, row.code, value);
        patchRow(row.key, { qty: value, qtycheck: 1 });
        addTo(setReviewedHere, row.key);
        dropEdit(row.key);
        forgetUnsaved(row.key);
      }
      const res = await legacyAssignSupplier(store, row.code, uni.supplier_code, uni.supplier_name);
      patchRow(row.key, { status: res.status, supplier: res.status === 1 ? uni.supplier_name : null, qtycheck: 1 });
      addTo(setStickyKeys, row.key);
      setBanner(`Assigned ${pwCleanName(row.name)} → ${uni.supplier_name} (qty ${pwQty(res.order_qty ?? value)}).`);
      if (res.status === 1) supplierWa.onAssigned(uni.supplier_code);
      const index = visible.findIndex((r) => r.key === row.key);
      setZone('qty');
      focusRow(index + 1);
    } catch (e) {
      setError(e.message);
    } finally {
      setCardBusy(false);
      loadWorkflow();
    }
  }

  // Compare card: place the row with another supplier's line (its real code
  // -> the store's UnifiedSupplierCODE), or with the current supplier (null).
  async function assignFromCompare(row, line) {
    let sup = supplier;
    if (line) {
      sup = legacySupplierFor({ supplier_code: line.supplier_code, supplier_name: line.supplier_name });
      if (!sup) { setError(`${line.supplier_name || `Supplier ${line.supplier_code}`} is not in ${store}'s supplier list.`); return; }
    }
    const index = visible.findIndex((r) => r.key === row.key);
    const res = await toggleAssign(row, sup);
    if (res?.status === 1) focusRow(index + 1);
  }
  function compareLock(row) {
    if (finalized) return 'Order finalized';
    if (row.status === 1) return 'Unassign to move it to another supplier';
    if (row.status !== 0) return 'Closed';
    if (!(valueOf(row) > 0)) return 'Set an order qty to assign';
    return '';
  }

  // ---- keyboard (Order Workspace keys + Right Arrow to the cards) ----
  // I: bring the Previous Decisions panel into view wherever it is docked.
  function openDecisions() {
    setPanel('decisions', { hidden: false });
    if (panels.find((p) => p.key === 'decisions')?.dock === 'side') setDetailHidden(false);
  }
  function onQtyKey(e, row, index) {
    const action = pwQtyKeyAction({
      key: e.key, view, hasSupplier: Boolean(supplier), status: row.status,
      clear: pwIsClearKeypress(e), ctrl: e.ctrlKey, index, last: visible.length - 1,
    });
    if (!action) return;
    e.preventDefault();
    if (action.type === 'nudge') {
      const next = action.delta > 0 ? valueOf(row) + 1 : Math.max(0, valueOf(row) - 1);
      setEdits((cur) => ({ ...cur, [row.key]: next }));
    } else if (action.type === 'commit' && action.zero) {
      skipRow(row, skipMode, action.nextIndex);
    } else if (action.type === 'commit') {
      commitReviewed(row, valueOf(row), action.nextIndex);
    } else if (action.type === 'assign') {
      toggleAssign(row).then((res) => { if (res?.status === 1) focusRow(index + 1); });
    } else if (action.type === 'remove') removeFromList(row, index);
    else if (action.type === 'suggest') enterSuggest(row);
    else if (action.type === 'decisions') openDecisions();
  }
  function onRowKey(e, row, index) {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); focusRow(index + (e.key === 'ArrowDown' ? 1 : -1)); }
    else if (e.key === 'ArrowRight') { e.preventDefault(); enterSuggest(row); }
    else if (e.key === 'i' || e.key === 'I') { e.preventDefault(); openDecisions(); }
  }

  function gotoNextPending() {
    const isPending = (r) => pwState(r, reviewedHere.has(r.key)) === 'pending';
    let index = visible.findIndex((r, i) => i > selectedIndex && isPending(r));
    if (index < 0) index = visible.findIndex(isPending);
    if (index >= 0) focusRow(index);
  }

  // ---- previous decisions (panel) ----
  const shownPanels = panels.filter((p) => !p.hidden && !(p.dock === 'side' && detailHidden));
  const decisionsShown = shownPanels.some((p) => p.key === 'decisions');
  useEffect(() => {
    if (!store || !selected || !decisionsShown) { setDecisions({ loading: false, rows: [] }); return undefined; }
    let cancelled = false;
    setDecisions({ loading: true, rows: [] });
    const forKey = selected.key;
    legacyOrderHistory(store, selected.code)
      .then((r) => { if (!cancelled) setDecisions({ loading: false, rows: pwAsArray(r), key: forKey }); })
      .catch(() => { if (!cancelled) setDecisions({ loading: false, rows: [] }); });
    return () => { cancelled = true; };
  }, [store, selected?.key, decisionsShown]); // eslint-disable-line react-hooks/exhaustive-deps

  // ---- finalize / export / out-of-stock ----
  async function finalize(reopen) {
    if (!reopen && await unsavedBlocks('Finalize')) return;
    const plan = pwFinalizePlan({
      store,
      reopen,
      note: store ? window.prompt(reopen ? 'Why is this order being reopened?' : 'Optional finalization note:') : null,
    });
    if (plan.action !== 'finalize' && plan.action !== 'reopen') return;
    (plan.action === 'reopen' ? legacyReopenOrder(store, plan.note) : legacyFinalizeOrder(store, plan.note))
      .then((wf) => {
        setWorkflow(wf);
        // The complete order to every auto-send supplier.
        if (plan.action === 'finalize') supplierWa.sendFinalAll();
      }).catch((e) => setError(e.message));
  }
  const orderNoFor = (dateFolder) => (workflow?.order_no != null ? String(workflow.order_no)
    : workflow?.order_id != null ? String(workflow.order_id) : dateFolder);
  const exportExt = ['csv', 'xlsx'].includes(exportSettings.fileFormat) ? exportSettings.fileFormat : 'xls';

  useEffect(() => {
    setMailInfo(null);
    if (!store || !supplier || !(view === 'supplier' || view === 'assigned')) return undefined;
    let cancelled = false;
    legacySupplierMailStatus(store, supplier.supplier_code)
      .then((r) => { if (!cancelled) setMailInfo(r); })
      .catch((e) => { if (!cancelled) setMailInfo({ ready: false, to: [], reason: e.message }); });
    return () => { cancelled = true; };
  }, [store, supplier, view]);

  // mail: also send the exported file(s) to the supplier from the tenant
  // mailbox (Export & Mail -- one click, the saved default export settings).
  async function runExport({ mail = false } = {}) {
    const blocked = pwExportGuard({ needsSupplier: true, supplier });
    if (blocked) { setError(blocked); return; }
    if (await unsavedBlocks('Export')) return;
    setExporting(true); setError('');
    try {
      const allProducts = view === 'supplier' && (supplierMode === 'all' || supplierMode === 'site');
      const mode = view === 'supplier' && !allProducts ? supplierMode : 'history';
      const dateFolder = exportKit.dateFolder();
      const orderNo = orderNoFor(dateFolder);
      const columns = exportKit.columnDefs.filter((c) => c.required || exportSettings.columns[c.key]).map((c) => PW_EXPORT_KEY_MAP[c.key]).filter(Boolean);
      const productCodes = view === 'supplier'
        ? (supplierMode === 'site'
          ? visible.filter((r) => ['cart', 'available'].includes(site.marks[r.key]?.state)).map((r) => r.key)
          : visible.map((r) => r.key))
        : undefined;
      // Live Stock / All products / Website exports share the supplier's order
      // folder with the History export: a tag keeps one from replacing the other.
      const nameSuffix = view === 'supplier' ? PW_EXPORT_NAME_TAG[supplierMode] : undefined;
      const { blob, filename: backendFilename, exportedCount, billValue, mail: mailed } = await legacyExportOrder(
        store, supplier.supplier_code, supplier.supplier_name, mode, Number(splitCount) || splitDefault || (mail ? 20 : 0),
        { columns, fileFormat: exportSettings.fileFormat, orderNo, productCodes, allProducts, images: exportSettings.images, remarks: exportRemarks(), emailSupplier: mail, nameSuffix },
      );
      const filename = `${exportKit.safeFileName(`${supplier.supplier_name} ${store}   ${dateFolder}${nameSuffix ? ` ${nameSuffix}` : ''}`)}.${exportExt}`;
      const folderParts = [exportSettings.basePath, dateFolder, exportKit.safePathSegment(orderNo)];
      if (exportSettings.supplierWise) folderParts.push(exportKit.safePathSegment(supplier.supplier_name));
      const written = [];
      const savedTo = await exportKit.save(blob, backendFilename, filename, folderParts.join('\\'), written);
      setLastExport(written.length ? {
        files: written, rememberKey: `supplier:${supplier.supplier_code}`, defaultChat: supplier.supplier_name,
        targets: supplierContact?.targets || [],
        title: `Send ${supplier.supplier_name} order on WhatsApp`, source: 'Order',
      } : null);
      setBanner(savedTo ? `Exported ${exportedCount} product(s) for ${supplier.supplier_name} → ${savedTo}` : `Exported ${exportedCount} product(s) for ${supplier.supplier_name}.`);
      if (mailed?.status === 'SENT') {
        setMailSent({
          supplier: supplier.supplier_name, supplierCode: supplier.supplier_code, store, to: mailed.to,
          files: mailed.files, products: exportedCount, billValue, orderNo, at: pwDateTime(new Date().toISOString()),
        });
      } else if (mailed) {
        setError(`Exported, but the order was NOT mailed: ${mailed.message}`);
      }
      setExportOpen(false);
      setReloadTick((t) => t + 1);
    } catch (e) {
      setError(e.message || 'Export failed.');
    } finally {
      setExporting(false);
    }
  }
  async function runPendingExport() {
    if (await unsavedBlocks('Export')) return;
    setExporting(true); setError('');
    try {
      const dateFolder = exportKit.dateFolder();
      const orderNo = orderNoFor(dateFolder);
      const { blob, filename: backendFilename, exportedCount } = await legacyExportPendingOrder(
        store, Number(splitCount) || 0, { fileFormat: exportSettings.fileFormat, orderNo, images: exportSettings.images, remarks: exportRemarks() },
      );
      const filename = `Pending ${dateFolder} ${exportKit.safePathSegment(orderNo)}.${exportExt}`;
      const folderParts = [exportSettings.basePath, dateFolder, exportKit.safePathSegment(orderNo)];
      const written = [];
      const savedTo = await exportKit.save(blob, backendFilename, filename, folderParts.join('\\'), written);
      setLastExport(written.length ? { files: written, rememberKey: 'pending', defaultChat: '', title: 'Send pending order on WhatsApp', source: 'Pending order' } : null);
      setBanner(savedTo ? `Exported ${exportedCount} pending product(s) → ${savedTo}` : `Exported ${exportedCount} pending product(s).`);
      setExportOpen(false);
    } catch (e) {
      setError(e.message || 'Export failed.');
    } finally {
      setExporting(false);
    }
  }
  function removeUnavailable() {
    if (!store || !supplier) return;
    if (!window.confirm(`Check ${supplier.supplier_name}'s stock and remove any assigned products they don't have? They go back to open (qty-checked) for other suppliers.`)) return;
    setRemovingUnavailable(true); setError('');
    legacyRemoveUnavailable(store, supplier.supplier_code)
      .then(({ removed_count }) => {
        setBanner(removed_count ? `Removed ${removed_count} out-of-stock product(s) from ${supplier.supplier_name}.` : `${supplier.supplier_name} has stock for every assigned product — nothing removed.`);
        setReloadTick((t) => t + 1);
      })
      .catch((e) => setError(e.message))
      .finally(() => setRemovingUnavailable(false));
  }
  function unassignAll() {
    if (!store || !supplier || finalized) return;
    if (!window.confirm(`Unassign ALL ${rows.length} product(s) from ${supplier.supplier_name}? They go back to open (qty-checked) for any supplier.`)) return;
    setRemovingUnavailable(true); setError('');
    legacyUnassignAll(store, supplier.supplier_code)
      .then(({ removed_count }) => {
        setBanner(`Unassigned ${removed_count} product(s) from ${supplier.supplier_name}.`);
        setReloadTick((t) => t + 1);
      })
      .catch((e) => setError(e.message))
      .finally(() => setRemovingUnavailable(false));
  }

  // ---- totals ----
  const totals = useMemo(() => {
    const t = { products: visible.length, finalQty: 0, reviewed: 0, offers: 0, zero: 0 };
    visible.forEach((r) => {
      const v = Number(edits[r.key] ?? baseQty(r)) || 0;
      t.finalQty += v;
      if (v <= 0) t.zero += 1;
      if (r.offer) t.offers += 1;
      if (pwState(r, reviewedHere.has(r.key)) !== 'pending') t.reviewed += 1;
    });
    t.pending = t.products - t.reviewed;
    return t;
  }, [visible, edits, reviewedHere]);

  // ---- cells ----
  function renderState(row, index, state) {
    // Qty check status: a tick only (owner ruling) -- the assigned supplier
    // is shown in the last column, not here. ⚙ "Text" gives word labels.
    const title = state === 'assigned' && row.supplier ? `Assigned — ${pwCleanName(row.supplier)}` : PW_STATE_LABEL[state];
    const badge = statusStyle === 'text' || state === 'closed'
      ? <span className={`pw-pill pw-pill--${state}`} title={title}>{PW_STATE_LABEL[state]}</span>
      : state === 'pending'
        ? <span className="pw-check pw-check--pending" title={title}>–</span>
        : <span className={`pw-check pw-check--${state === 'checked' ? 'finalized' : state}`} title={title}>{state === 'rejected' ? '0' : '✓'}</span>;
    const supplierView = view === 'supplier' || view === 'assigned';
    const skipPicker = state === 'rejected' && row.status === 0 && !supplierView && (
      // Narrow State column (every list but Rejected): caret-only picker, the
      // mode is in the tooltip -- the full select drew over the Or Qty box.
      <select className={`pw-skip-mode${process.scope === 'rejected' && statusStyle !== 'text' ? '' : ' pw-skip-mode--mini'}${(row.skipReason || 'current_refresh') !== 'current_refresh' ? ' pw-skip-mode--carry' : ''}`}
        value={row.skipReason || 'current_refresh'} disabled={finalized || savingKey === row.key}
        aria-label="Skip mode" title={`Skip: ${(PW_SKIP_MODES.find(([code]) => code === (row.skipReason || 'current_refresh')) || PW_SKIP_MODES[0])[1]} (change)`}
        onClick={(e) => e.stopPropagation()}
        onChange={(e) => skipRow(row, e.target.value, null)}>
        {PW_SKIP_MODES.map(([code, label]) => <option key={code} value={code}>{label}</option>)}
      </select>
    );
    return (
      <span className="pw-state-wrap">
        {badge}
        {skipPicker}
      </span>
    );
  }

  // Row actions -- the grid's LAST column (owner 2026-11-29): Assign /
  // Unassign, then Remove ×, or the site-check mark while checking a site.
  function renderActions(row, index) {
    return (
      <span className="pw-act-wrap">
        {siteChecking && supplier && row.status === 0 ? <SiteMark site={site} row={row} disabled={finalized} /> : supplierView && supplier && !finalized && (row.status === 1 ? (
          <button type="button" className="pw-mini-btn pw-mini-btn--danger" disabled={assigningKey === row.key}
            title="Unassign — back to open for any supplier"
            onClick={(e) => { e.stopPropagation(); toggleAssign(row); }}>
            {assigningKey === row.key ? '…' : 'Unassign'}
          </button>
        ) : row.status === 0 && (
          <>
            <button type="button" className="pw-mini-btn pw-mini-btn--ok" disabled={assigningKey === row.key || !(valueOf(row) > 0)}
              title={`Assign to ${supplier.supplier_name} (Enter)`}
              onClick={(e) => { e.stopPropagation(); toggleAssign(row); }}>
              {assigningKey === row.key ? '…' : 'Assign'}
            </button>
            {view === 'supplier' && (
              <button type="button" className="pw-icon-act" title="Remove from this list (Delete) — stays open for another supplier" aria-label="Remove from this list"
                onClick={(e) => { e.stopPropagation(); removeFromList(row, index); }}>✕</button>
            )}
          </>
        ))}
      </span>
    );
  }

  function renderCell(col, row, index, state) {
    switch (col.key) {
      case 'sno': return index + 1;
      case 'cover': return (
        <CoverCell line={cover.byKey.get(row.key)} busy={coverBusy === cover.byKey.get(row.key)?.product_code}
          disabled={finalized || row.status !== 0} onToggle={toggleCover} />
      );
      case 'xfer': return <TransferCell transfers={transfers.byKey.get(row.key)} />;
      case 'name': return (
        <span className="pw-name-wrap">
          {cover.byKey.get(row.key)?.rule === 'FAST' && <span className="pw-fast-mark" title="Fast mover (8/10-day plan)">⚡</span>}
          <span className="ow-cellname pw-prod-name" title={`${pwCleanName(row.name)} (#${row.key})`}>{pwCleanName(row.name) || `#${row.key}`}</span>
          <AbnormalMark info={abnInfo(row.key)} />
          {supplierView && <PriceMark info={priceCheck.byCode[row.key]} onWhy={() => setPriceWhyKey(row.key)} />}
          {supplierView && compareOn && row.status === 0 && (
            <SupplierCompareBadge lines={compare.byCode[row.key]} currentCodes={currentCodes} orderQty={valueOf(row)} />
          )}
        </span>
      );
      case 'offer': return row.offer ? <span title="Has had a free-qty offer in purchase history">🎁</span> : null;
      case 'pack': return pwQty(row.pack);
      case 'unit': return <span className="ow-cellname">{row.unit || '—'}</span>;
      // Store stock: green when in stock, red at zero (owner 2026-11-29).
      case 'stock': return <span className={row.stock == null ? undefined : Number(row.stock) <= 0 ? 'ow-stock-zero' : 'pw-stock-pos'}>{pwQty(row.stock)}</span>;
      case 'sls': return pwQty(row.sls);
      case 'lsd': return pwDaysAgo(row.lsd);
      case 'lrd': return pwDaysAgo(row.lrd);
      case 'mrp': return pwMoney(row.mrp);
      case 'maxqty': return pwQty(row.maxqty);
      case 'sstock': {
        const sup = supplierStock(row);
        return <span className="ow-sstock-val">{sup ? pwQty(sup.stock) : '—'}</span>;
      }
      case 'soffer': {
        const offer = supplierStock(row)?.offer;
        return offer ? <span className="pw-soffer" title={`Supplier offer: buy ${offer.split('+')[0]}, get ${offer.split('+')[1]} free`}>{offer}</span> : '—';
      }
      case 'disc': return pwQty(row.disc);
      case 'minqty': return pwQty(row.minqty);
      case 'rack': return row.rack || '—';
      case 'wanted': return <span className="ow-cellname" title={row.wanted || undefined}>{row.wanted ?? '—'}</span>;
      case 'supplier': return <span className="ow-cellname">{row.supplier ? pwCleanName(row.supplier) : '—'}</span>;
      case 'remarks': return <span className="ow-cellname" title={row.remarks || ''}>{row.remarks || '—'}</span>;
      case 'xremark': {
        const typed = isTyped(row.key);
        const text = typed ? typedNotes[row.key] : offerNote(row);
        return (
          <input
            className={`pw-note${!typed && text ? ' pw-note--auto' : ''}`}
            type="text" maxLength={PW_NOTE_MAX} spellCheck={false} autoComplete="off"
            aria-label={`${pwCleanName(row.name) || `#${row.key}`} export remark`}
            title={!typed && text ? `Offer ${text}: the order qty matches it (auto). Type to change; Esc goes back to auto.`
              : 'Export remark, up to 10 characters (12%, 9+1). Goes into the export only. Esc goes back to auto.'}
            value={text}
            onClick={(e) => e.stopPropagation()}
            onFocus={(e) => { setSelectedKey(row.key); e.target.select(); }}
            onChange={(e) => setNote(row.key, e.target.value)}
            onKeyDown={(e) => onNoteKey(e, row, index)}
          />
        );
      }
      case 'code': return row.key;
      case 'ai': {
        const s = aiView[row.key];
        if (!s) return '—';
        const tip = `AI forecast: ~${pwQty(s.demand)} units sold in the next ${s.cover_days} days`
          + ` (last 28 days: ${pwQty(s.sales_28)}). Stock ${pwQty(s.stock)}`
          + `${Number(s.pending) > 0 ? `, pending ${pwQty(s.pending)} (sent, not received)` : ''}`
          + ` → order ${pwQty(s.qty)} pack(s).`;
        return <span className="pw-ai" title={tip}>{pwQty(s.qty)}</span>;
      }
      case 'aidiff': {
        const g = aiGap(aiView[row.key], row.org);
        if (g == null) return '—';
        return g === 0 ? <span className="pw-aiwhy-same">0</span>
          : <span className={g > 0 ? 'pw-diff-up' : 'pw-diff-down'} title={`AI ${pwQty(aiView[row.key].qty)} − Org ${pwQty(row.org)}`}>{g > 0 ? `+${pwQty(g)}` : pwQty(g)}</span>;
      }
      case 'aiwhy': {
        const w = aiWhy(aiView[row.key], row.org);
        if (!w) return '—';
        return <span className={`ow-cellname pw-aiwhy-cell pw-aiwhy-cell--${w.tone}`} title={w.reasons.join('\n') || w.short}>{w.short}</span>;
      }
      case 'org': return pwQty(row.org);
      case 'diff': {
        const d = Number(edits[row.key] ?? baseQty(row) ?? 0) - Number(row.org ?? 0);
        return Number.isFinite(d) && d !== 0 ? <span className={d > 0 ? 'pw-diff-up' : 'pw-diff-down'}>{d > 0 ? `+${pwQty(d)}` : pwQty(d)}</span> : '—';
      }
      case 'type': return <span className="ow-cellname">{row.type || '—'}</span>;
      case 'offerpat': return Number(row.raw?.LastOfferFreeQty) > 0 ? `${pwQty(row.raw.LastOfferBaseQty)}+${pwQty(row.raw.LastOfferFreeQty)}` : '—';
      case 'lrddate': return pwDate(row.lrd);
      case 'lsddate': return pwDate(row.lsd);
      case 'qty': {
        const value = edits[row.key] ?? baseQty(row) ?? 0;
        const locked = finalized || view === 'assigned' || row.status !== 0;
        const aiValue = edits[row.key] == null && aiDefault(row) != null && Number(aiDefault(row)) !== Number(row.qty);
        return (
          <span className="ow-qty-cell">
            <span className="ow-qty-diff-slot"><PwQtyDiff from={row.org ?? 0} to={value} /></span>
            <input
              ref={(el) => { qtyRefs.current[index] = el; }}
              className={`ow-qty pw-qty${edits[row.key] != null && Number(edits[row.key]) !== Number(row.qty) ? ' pw-qty--dirty' : ''}${unsaved[row.key] ? ' pw-qty--unsaved' : ''}${aiValue ? ' pw-qty--ai' : ''}`}
              title={unsaved[row.key] ? 'NOT saved on the HO yet (connection lost) - retrying automatically'
                : aiValue ? `AI qty (order had ${pwQty(row.qty)}). ${view === 'supplier' ? 'Assign' : 'Enter'} saves it.` : undefined}
              type="number" min={0} step={1} inputMode="numeric"
              aria-label={`${pwCleanName(row.name) || `#${row.key}`} order quantity`}
              value={value}
              // readOnly, not disabled, while its own save runs: disabling the
              // focused box throws focus to <body> and the next key is lost.
              disabled={locked}
              readOnly={savingKey === row.key}
              onClick={(e) => e.stopPropagation()}
              onFocus={(e) => { setSelectedKey(row.key); e.target.select(); }}
              onChange={(e) => setEdits((cur) => ({ ...cur, [row.key]: pwWholeQty(e.target.value) }))}
              onKeyDown={(e) => onQtyKey(e, row, index)}
            />
          </span>
        );
      }
      case 'state': return renderState(row, index, state);
      case 'act': return renderActions(row, index);
      default: return null;
    }
  }

  // ---- detail header facts ----
  // Why this product is in the order (Product Summary) + its 90-day popup.
  const whyLoader = useCallback((st, code, priority = 'now') => detailFetch(`why|${st}|${code}`, () => legacyProductWhy(st, code, DETAIL_GET), priority), []);
  const why = useOrderWhy(store, selected?.code ?? null, whyLoader);
  const [whyOpen, setWhyOpen] = useState(false);
  // Price-check "Why" popup: the product key whose two bills are compared.
  const [priceWhyKey, setPriceWhyKey] = useState(null);
  const closePriceWhy = useCallback(() => setPriceWhyKey(null), []);
  const priceWhyRow = priceWhyKey == null ? null : visible.find((r) => r.key === priceWhyKey) || null;
  useEffect(() => { setWhyOpen(false); }, [selected?.key]);
  useEffect(() => { invalidateOrderWhy(); }, [reloadTick, store]);
  const otherStores = suggestions.otherStores;
  const holding = otherStores.filter((s) => Number(s.stock) > 0).length + (Number(selected?.stock) > 0 ? 1 : 0);
  const latestCard = suggestions.suppliers.find((s) => s.tags?.includes('latest'));
  const latestPurchase = pwGrnForSelection(latestGrn, selected?.key);
  const cardsAvailable = Boolean(platformStore && tenantId);

  // Every panel of the rows ahead of the cursor is preloaded in batches
  // (detailPreload.js), behind the selected row's own calls (detailQueue.js),
  // so arrow-down lands on filled cards. Batches not started yet are dropped
  // when the cursor moves and re-planned from the new row.
  useEffect(() => { dropPrefetch(); }, [selectedKey, store]);
  useEffect(() => { forgetPreloaded(store); }, [store, reloadTick]);
  const detailEpoch = useDetailChanges({
    enabled: Boolean(store) && !hidden,
    store,
    storeId: cardsAvailable ? platformStore?.store_id || '' : '',
  });
  useDetailPreload({
    epoch: detailEpoch,
    enabled: Boolean(store) && !hidden,
    store,
    tenantId: cardsAvailable ? tenantId : '',
    storeId: cardsAvailable ? platformStore?.store_id || '' : '',
    months: PW_TREND_FIT.fetch,
    rows: visible,
    index: selectedIndex,
  });
  const assignQty = selected ? valueOf(selected) : 0;

  let orderContext = 'Loading order…';
  if (!store) orderContext = 'No store';
  else if (orderHeader?.error) orderContext = 'Order info unavailable';
  else if (orderHeader && orderHeader.order_id == null) orderContext = 'No active order';
  // order_no restarts at 1 every day, so also show the full OrderId and the
  // order's Wanted date/time -- otherwise yesterday's #1 and today's #1 look
  // identical and a stale grid can't be told apart from a fresh one.
  else if (orderHeader) {
    const no = orderHeader.order_no != null ? `Order #${orderHeader.order_no} · ${orderHeader.order_id}` : `Order #${orderHeader.order_id}`;
    const wanted = pwDateTime(orderHeader.order_datetime);
    orderContext = wanted ? `${no} · Wanted ${wanted}` : no;
  }
  const orderUpdated = orderHeader?.updated_at ? pwDateTime(orderHeader.updated_at) : '';
  const showExport = view === 'supplier' || view === 'assigned' || process.key === 'pending';
  const needsSupplier = (view === 'supplier' && supplierMode !== 'all') || view === 'assigned';

  const items = virt.getVirtualItems();
  const padTop = items.length ? items[0].start : 0;
  const padBottom = items.length ? virt.getTotalSize() - items[items.length - 1].end : 0;

  // ---- All Stores click: show another store's Trend / Purchase / Sales ----
  // peek = { store, code } (OrderNMC StoreName = store_code, that store's own
  // product code). Returns to this store as soon as focus moves on: another
  // product or store, or a click anywhere outside All Stores and the panels
  // showing the peek (an open invoice/bill card does not count).
  const [peek, setPeek] = useState(null);
  const recordOpenRef = useRef(false);
  recordOpenRef.current = Boolean(record);
  useEffect(() => { setPeek(null); }, [selected?.key, store]);
  useEffect(() => {
    if (!peek) return undefined;
    const onDown = (e) => {
      if (recordOpenRef.current || e.target.closest?.('[data-peek-zone]')) return;
      setPeek(null);
    };
    document.addEventListener('mousedown', onDown, true);
    return () => document.removeEventListener('mousedown', onDown, true);
  }, [peek]);
  const pickStore = useCallback((row) => {
    setPeek((cur) => (row.current || (cur && cur.store === row.store_code) ? null : { store: row.store_code, code: row.product_code }));
  }, []);
  const detailStore = peek ? peek.store : store;
  const detailCode = peek ? peek.code : (selected?.code ?? null);

  // ---- detail panels, placed by the layout settings ----
  const midPanels = shownPanels.filter((p) => p.dock === 'middle');
  const sidePanels = shownPanels.filter((p) => p.dock === 'side');
  const bottomPanels = shownPanels.filter((p) => p.dock === 'bottom');
  const renderPanel = (p) => {
    if (p.key === 'suggest') {
      return (
        <Fragment key="suggest">
          {cardsAvailable ? (
            <SuggestionPanel
              panelRef={suggestRef}
              suggestions={suggestions}
              hasProduct={Boolean(selected)}
              productMrp={selected?.mrp ?? null}
              active={zone === 'suggest'}
              cursor={supCursor}
              onCursor={setSupCursor}
              onAssign={assignFromCard}
              onExit={exitSuggest}
              assignQty={assignQty}
              assignedSupplier={assignedCardCode}
              canAssign={Boolean(selected) && !finalized && selected.status === 0 && assignQty > 0}
              busy={cardBusy}
              network={network}
              pack={selected?.pack ?? 1}
              canTransfer={Boolean(selected) && !finalized && selected.status === 0 && assignQty > 0}
              transferBusy={xferBusy}
              onTransfer={transferFromStore}
            />
          ) : (
            <section className="sg-panel">
              <div className="sg-head"><span className="sg-title">Supplier Recommendation</span></div>
              <div className="sg-body"><div className="sg-none">{store ? `${store} is not set up as a Nexora store, so there are no recommendations for it.` : 'Pick a store.'}</div></div>
            </section>
          )}
        </Fragment>
      );
    }
    if (p.key === 'stores') {
      return (
        <StoreTrendsPanel key="stores" layout={p.dock === 'bottom' ? 'cards' : 'rows'}
          tenantId={tenantId} storeId={platformStore?.store_id || ''}
          productCode={selected ? selected.key : null}
          peekStore={peek?.store ?? null} onPick={pickStore} />
      );
    }
    if (p.key === 'facts') {
      return (
        <section className="ow-panel pw-facts-panel" key="facts">
              {selected ? (
                <>
                  <div className="pw-dhead-main">
                    <div className="pw-dhead-title">
                      <strong title={pwCleanName(selected.name)}>{pwCleanName(selected.name) || `#${selected.key}`}</strong>
                      <span className="pw-dhead-meta">
                        {[
                          selected.key,
                          selected.unit,
                          selected.pack != null ? `Pack ${pwQty(selected.pack)}` : null,
                          suggestions.data ? `${holding}/${otherStores.length + 1} Stores` : null,
                        ].filter(Boolean).join(' • ')}
                      </span>
                    </div>
                    <OrderWhyCard why={why} finalQty={valueOf(selected)} onOpen={() => setWhyOpen(true)} />
                    {aiOn && aiView[selected.key] && <AiWhyCard s={aiView[selected.key]} org={selected.org} />}
                  </div>
                </>
              ) : <span className="ow-side-hint">Select a product to see its trend, purchase &amp; sales.</span>}
        </section>
      );
    }
    if (p.key === 'decisions') {
      return (
        <Fragment key="decisions">
                <section className="ow-panel pw-decisions">
                  <div className="ow-panel-title">Previous Decisions{decisions.rows.length > 0 && <span className="ow-panel-count">Last {Math.min(decisions.rows.length, 25)}</span>}</div>
                  <div className="ow-panel-scroll">
                    <table className="ow-intel-table">
                      <thead><tr><th className="ow-num">Or Qty</th>{aiOn && <th className="ow-num" title="Packs sent to the supplier and not received yet (receipts matched to the orders oldest first)">Pending</th>}<th className="ow-num">Org</th><th className="ow-num">Pack</th><th className="ow-num">MRP</th><th>Remarks</th><th>Wanted date</th><th>Wanted</th><th>Supplier</th></tr></thead>
                      <tbody>
                        {decisions.rows.map((h, i) => (
                          <tr key={i} className={aiOn && Number(h.PendingQty) > 0 ? 'pw-dec-pending' : undefined}><td className="ow-num">{pwQty(h.Orqty)}</td>
                            {aiOn && <td className="ow-num">{Number(h.PendingQty) > 0 ? <b title={`Received ${pwQty(h.ReceivedQty)} of ${pwQty(h.Orqty)} since ${pwDate(h.OrderDate)}`}>{pwQty(h.PendingQty)}</b> : h.PendingQty != null ? <span title="Received">✓</span> : ''}</td>}<td className="ow-num">{pwQty(h.OrgOrderQty)}</td><td className="ow-num">{pwQty(h.saleunit)}</td><td className="ow-num">{pwMoney(h.MRP)}</td><td>{h.remarks ?? '—'}</td><td>{pwDate(h.Wanteddate)}</td><td>{h.WantedType ?? '—'}</td><td>{h.Orsupplier ?? '—'}</td></tr>
                        ))}
                        {!decisions.rows.length && <tr><td colSpan={aiOn ? 9 : 8} className="ow-empty">{!selected ? 'Select a product.' : decisions.loading ? 'Loading…' : 'No previous-order history for this product.'}</td></tr>}
                      </tbody>
                    </table>
                  </div>
                </section>
        </Fragment>
      );
    }
    // Trend / Purchase / Sales: this store, or the store picked in All Stores
    // (title tagged with it). display:contents keeps the dock's flex layout.
    // Always mounted (layout-stability requirement) -- IntelPanel itself
    // already renders its full panel shell with "Select a product."/"Loading…"
    // placeholders when store/productCode aren't ready yet, so there is no
    // reason to unmount the whole dock slot while `store` resolves.
    return (
      <div key={p.key} className={`pw-peek-zone${peek ? ' is-peek' : ''}`} data-peek-zone=""
        style={peek ? { '--pw-peek-label': JSON.stringify(` · ${peek.store} #${peek.code}`) } : undefined}>
        <IntelPanel exactRow
          sections={[p.key]}
          trendFit={PW_TREND_FIT}
          store={detailStore}
          productCode={detailCode}
          liveStock={peek ? null : selected?.stock}
          visibleCodes={[]}
          mode="local"
          onError={setError}
          onPurchaseSelect={(row) => setRecord({ kind: 'purchase', row, productCode: detailCode, store: detailStore })}
          onSalesSelect={(row) => setRecord({ kind: 'sales', row, productCode: detailCode, store: detailStore })}
        />
      </div>
    );
  };

  return (
    <section className={`screen-panel ow-screen pw-screen ow-rows-${layout.rowSize} ow-weight-${layout.rowWeight}${hidden ? ' ow-screen-hidden' : ''}`}>
      <div className="pw-topbar">
        <h2 className="pw-title"><PageTitleIcon fallback="workspace" size={28} /><span>Procurement</span></h2>
        <select className="pw-select pw-store-select" value={store} onChange={(e) => setStore(e.target.value)} aria-label="Store" title="Store">
          {!stores.length && <option value="">No stores</option>}
          {stores.map((s) => <option key={s.store_name} value={s.store_name}>{s.store_name}</option>)}
        </select>
        <span className="pw-seg pw-seg--process" role="tablist" aria-label="Process">
          {PW_PROCESSES.map((p) => (
            <button key={p.key} type="button" role="tab" aria-selected={processKey === p.key}
              className={`${processKey === p.key ? 'active' : ''}${p.abnormal ? ' pw-tab--abn' : ''}`.trim() || undefined}
              title={p.abnormal ? 'Products with a bill above 5× their usual bill sale — mark “don\'t consider in order”' : undefined}
              onClick={() => pickProcess(p.key)}>
              {p.abnormal ? '⚠ Abnormal' : p.label}
              {processKey === p.key
                ? <span className="pw-seg-count">{loading ? '…' : visible.length}</span>
                : p.abnormal && (abnormal.loading || abnormal.abnormalCount > 0) && <span className="pw-seg-count">{abnormal.loading ? '…' : abnormal.abnormalCount}</span>}
            </button>
          ))}
        </span>
        {/* Search fills the middle of the title row (it used to sit in the
            filter row, leaving a wide empty gap here and pushing the action
            buttons onto a third row). */}
        {/* Price check summary sits in the title row (spare width there). */}
        {supplierView && supplier && <PriceSummaryChip check={priceCheck} summary={priceSummary} />}
        <span className="pw-search pw-search--top">
          <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="10.5" cy="10.5" r="6.5" /><path d="m15.5 15.5 5 5" /></svg>
          <input type="search" placeholder="Search product or code…" value={search} onChange={(e) => setSearch(e.target.value)} />
        </span>
        {/* Order chip + reload + settings stay together at the right edge,
            so the settings card opens on-screen. */}
        <span className="pw-topbar-end">
        {unsavedCount > 0 && (
          <button type="button" className="pw-unsaved-chip" title={Object.values(unsaved).map((u) => `${u.name}: ${u.kind === 'skip' ? 'skip' : `qty ${u.value}`}`).join('\n')}
            onClick={() => { flushUnsaved().then((left) => { if (left) setError(`${left} change(s) still not saved - ${unsavedReasonRef.current || 'HO not reachable'}.`); }); }}>
            ⚠ {unsavedCount} not saved · Retry now
          </button>
        )}
        <span className="pw-order-chip" title={[orderContext, orderUpdated ? `Updated ${orderUpdated}` : ''].filter(Boolean).join(' · ')}>
          {orderContext}{orderUpdated ? ` · ${orderUpdated}` : ''}
        </span>
        <button type="button" className="pw-round-btn" disabled={!store || loading} title="Reload from the server" aria-label="Reload"
          onClick={() => { setReloadTick((t) => t + 1); setAbnTick((t) => t + 1); loadWorkflow(); }}>⟳</button>
        <div className="pw-settings-wrap" ref={settingsRef}>
          <button type="button" className="pw-round-btn" title="Procurement settings" aria-label="Procurement settings" aria-expanded={settingsOpen} onClick={() => setSettingsOpen((v) => !v)}>
            <PwIcon path={PW_GEAR_PATH} />
          </button>
          {settingsOpen && (
            <div className="pw-settings pw-settings--panes" role="dialog" aria-label="Procurement settings">
              <div className="pw-settings-pane">
              <span className="pw-section-label">Qty check status</span>
              <div className="ow-tabs" role="radiogroup" aria-label="Qty check status">
                {PW_STATUS_STYLES.map(([key, label]) => (
                  <button key={key} type="button" role="radio" aria-checked={statusStyle === key} className={statusStyle === key ? 'active' : ''} onClick={() => setStatusStyle(key)}>{label}</button>
                ))}
              </div>
              <span className="pw-settings-hint">{statusStyle === 'tick' ? '✓ reviewed · – not reviewed · 0 rejected' : 'Not Reviewed / Reviewed / Rejected / Assigned'}</span>
              <span className="pw-section-label">Column spacing</span>
              <div className="ow-tabs" role="radiogroup" aria-label="Column spacing">
                {PW_SPACINGS.map(([key, label]) => (
                  <button key={key} type="button" role="radio" aria-checked={colSpacing === key} className={colSpacing === key ? 'active' : ''} onClick={() => setColSpacing(key)}>{label}</button>
                ))}
              </div>
              <span className="pw-settings-hint">{tight ? 'Less space between columns, more room for the product name' : 'Wider columns and cell padding'}</span>
              <span className="pw-section-label">Columns <small>(show, move, width · empty columns hide themselves)</small></span>
              <ul className="pw-col-list">
                {colOrder.map((key, i) => {
                  const c = PW_COLUMNS.find((x) => x.key === key);
                  if (!c || (PW_AI_KEYS.has(key) && !superAdmin)) return null;
                  const on = c.fixed || shownCols.includes(key);
                  return (
                    <li key={key} className={`pw-col-list__row${on ? '' : ' is-off'}`} title={c.title}>
                      <label className="pw-col-list__name">
                        <input type="checkbox" checked={on} disabled={c.fixed}
                          onChange={(e) => setShownCols((cur) => (e.target.checked ? [...cur, key] : cur.filter((k) => k !== key)))} />
                        <span>{c.menu || (c.key === 'offer' ? 'Offer 🎁' : c.key === 'state' ? 'State (QCheck)' : c.label)}</span>
                      </label>
                      <button type="button" className="pw-col-list__mv" disabled={i === 0} aria-label={`Move ${c.label} left`} onClick={() => moveCol(key, -1)}>▲</button>
                      <button type="button" className="pw-col-list__mv" disabled={i === colOrder.length - 1} aria-label={`Move ${c.label} right`} onClick={() => moveCol(key, 1)}>▼</button>
                      {key === 'state'
                        ? <span className="pw-col-list__auto">auto</span>
                        : <input type="number" min={24} max={400} className="pw-col-list__w" aria-label={`${c.label} width`}
                            placeholder={String(c.width || '')} value={colWidths[key] ?? ''}
                            onChange={(e) => setColWidths((cur) => {
                              const next = { ...cur };
                              if (e.target.value === '') delete next[key]; else next[key] = Number(e.target.value);
                              return next;
                            })} />}
                    </li>
                  );
                })}
              </ul>
              <button type="button" className="ow-btn ow-btn-sm" onClick={resetColumns}>Default columns</button>
              </div>
              <div className="pw-settings-pane">
                <span className="pw-section-label">Panels <small>(show, dock &amp; order)</small></span>
                <ul className="pw-col-list pw-panel-list">
                  {panels.map((p, i) => {
                    const def = PW_PANEL_DEFS.find((d) => d.key === p.key);
                    return (
                      <li key={p.key} className={`pw-panel-row${p.hidden ? ' is-off' : ''}`}>
                        <label className="pw-col-list__name">
                          <input type="checkbox" checked={!p.hidden} onChange={() => setPanel(p.key, { hidden: !p.hidden })} />
                          <span>{def?.label}</span>
                        </label>
                        <span className="pw-dock-seg" role="group" aria-label={`${def?.label} position`}>
                          {PW_DOCKS.map(([dock, label]) => (
                            <button key={dock} type="button" className={p.dock === dock ? 'active' : undefined} onClick={() => setPanel(p.key, { dock })}>{label}</button>
                          ))}
                        </span>
                        <button type="button" className="pw-col-list__mv" disabled={i === 0} aria-label={`Move ${def?.label} up`} onClick={() => movePanel(i, -1)}>▲</button>
                        <button type="button" className="pw-col-list__mv" disabled={i === panels.length - 1} aria-label={`Move ${def?.label} down`} onClick={() => movePanel(i, 1)}>▼</button>
                      </li>
                    );
                  })}
                </ul>
                <span className="pw-settings-hint">Middle = beside the grid · Side = right column · Bottom = under the grid</span>
                <button type="button" className="ow-btn ow-btn-sm" onClick={() => setPanels(pwNormalizePanels(null))}>Default panels</button>
                <label className="pw-col-toggle">
                  <input type="checkbox" checked={!detailHidden} onChange={(e) => setDetailHidden(!e.target.checked)} /> Show side column
                </label>
                <label className="pw-col-toggle" title="By Supplier / Supplier Orders: other suppliers' stock, offer and Disc% under the current row">
                  <input type="checkbox" checked={compareOn} onChange={(e) => setCompareOn(e.target.checked)} /> Compare suppliers under row
                </label>
                <label className="pw-col-toggle" title="Open the other suppliers' stock card under the current row; off keeps it hidden">
                  <input type="checkbox" checked={compareOn && compareCardOn} disabled={!compareOn} onChange={(e) => setCompareCardOn(e.target.checked)} /> Show other-supplier stock card
                </label>
              </div>
              {canEditExportLock && (
                <div className="pw-settings-pane">
                  <span className="pw-section-label">Export lock <small>(applies to every non-super-admin login in this tenant)</small></span>
                  <label className="ow-export-field">
                    <span>File type</span>
                    <select value={exportSettings.fileFormat} onChange={(e) => updateExportSettings({ fileFormat: e.target.value })} aria-label="Locked export file format">
                      <option value="xls">Excel 97-2003 (.xls)</option>
                      <option value="xlsx">Excel (.xlsx)</option>
                      <option value="csv">CSV (.csv)</option>
                    </select>
                  </label>
                  <div className="ow-export-columns">
                    <div className="ow-export-columns-grid">
                      {exportKit.columnDefs.map((col) => (
                        <label key={col.key} className="ow-export-check ow-export-col-check">
                          <input
                            type="checkbox"
                            checked={col.required || exportSettings.columns[col.key]}
                            disabled={col.required}
                            onChange={(e) => updateExportSettings({ columns: { ...exportSettings.columns, [col.key]: e.target.checked } })}
                          />
                          <span>{col.label}{col.required && ' *'}</span>
                        </label>
                      ))}
                    </div>
                  </div>
                  <button
                    type="button"
                    className="ow-btn ow-btn-sm"
                    onClick={() => {
                      const columns = exportKit.columnDefs.filter((c) => c.required || exportSettings.columns[c.key]).map((c) => c.key);
                      procurementSaveExportDefaults(tenantId, { file_format: exportSettings.fileFormat, columns })
                        .then(() => setExportDefaults({ file_format: exportSettings.fileFormat, columns, locked: true }))
                        .catch(() => { /* best-effort — the local export settings are already saved */ });
                    }}
                  >
                    Save as tenant default
                  </button>
                  {exportDefaults && (
                    <span className="pw-settings-hint">Locked for other logins: {exportDefaults.file_format.toUpperCase()}, {exportDefaults.columns.length} optional column(s).</span>
                  )}
                </div>
              )}
            </div>
          )}
        </div>
        </span>
      </div>

      {/* Toolbar (owner 2026-12-14): two fixed rows, each a left group and a
          right-anchored group, never wrapping (the window scales instead).
          Row 1 left = what this tab works on (supplier, list mode); row 1
          right = filters every tab shares. Row 2 left = keyboard; row 2
          right = actions: the tab's own buttons in one slot, then the order
          tools and the view buttons, always in the same place. */}
      <div className="pw-filterbar pw-bar pw-bar--context">
        <span className="pw-bar-left">
          {(view === 'supplier' || view === 'assigned') && (
            <span className="pw-supplier-pick" title="Supplier">
              <SupplierPicker suppliers={suppliers} value={supplier} onChange={setSupplier}
                loadError={suppliersError} loaded={suppliersLoaded} onReload={() => setSuppliersTick((t) => t + 1)} />
            </span>
          )}
          {view === 'supplier' && (
            <span className="pw-seg-stack">
            <span className="pw-seg pw-seg--small" role="tablist" aria-label="Supplier list">
              {PW_SUPPLIER_MODES.map(([key, label]) => (
                <button key={key} type="button" role="tab" aria-selected={supplierMode === key} className={supplierMode === key ? 'active' : undefined}
                  title={key === 'all' ? 'Every open orderable product, not just this supplier’s match'
                    : key === 'site' ? 'Check every open, unassigned product on this supplier’s website' : undefined}
                  onClick={() => setSupplierMode(key)}>{label}</button>
              ))}
              <button type="button" className={siteCheckOn ? 'active' : undefined} aria-pressed={siteCheckOn}
                disabled={!supplier || supplierMode === 'site'}
                title={supplier ? "Check these products on the supplier's website (opens the site on the right)" : 'Pick a supplier first'}
                onClick={() => setSiteCheckOn((v) => !v)}>🌐 Check in site</button>
            </span>
            {supplierMode === 'stock' && supplier && (
              <span className="pw-stock-updated" title="When this supplier's stock was last imported (mail, Excel or website)">
                Last Stock Update: {stockUpdatedAt ? pwDateTime(stockUpdatedAt) : compare.loading ? '…' : '—'}
              </span>
            )}
            </span>
          )}
        </span>
        <span className="pw-bar-right">
          {view === 'supplier' && <OrderCacheChip cache={orderCache} store={store} onChange={() => setReloadTick((t) => t + 1)} />}
          {view !== 'supplier' && <GridCacheChip info={gridInfo} refreshing={refreshing} loading={loading} onReload={() => setReloadTick((t) => t + 1)} />}
          <select className="pw-select" value={productType} onChange={(e) => setProductType(e.target.value)} aria-label="Product type"
            title={productScope ? `Your default is ${productScope}` : undefined}>
            {PW_PRODUCT_TYPES.map((t) => <option key={t} value={t}>{t === 'All' ? 'All types' : t}</option>)}
          </select>
          <select className="pw-select pw-wanted-select" value={wantedFilter} onChange={(e) => setWantedFilter(e.target.value)} aria-label="Wanted" title={wantedFilter}>
            <option value="All">Wanted: all</option>
            {wantedOptions.map((w) => <option key={w} value={w}>Wanted: {w}</option>)}
          </select>
          {superAdmin && (
            <div className="ow-tabs pw-mode-tabs" role="radiogroup" aria-label="Order mode">
              <button type="button" role="radio" aria-checked={!aiOn} className={!aiOn ? 'active' : ''} onClick={() => setOrderMode('normal')}
                title="The order as the order process made it">Normal order</button>
              <button type="button" role="radio" aria-checked={aiOn} className={aiOn ? 'active' : ''} onClick={() => setOrderMode('ai')}
                disabled={!aiSummary.lines && !aiOn}
                title="AI columns and working; Or Qty starts at the AI qty for lines not reviewed yet">✨ AI order</button>
            </div>
          )}
        </span>
      </div>
      <div className="pw-filterbar pw-bar pw-bar--actions">
        <span className="pw-bar-left">
          <label className={`pw-esc-skip${view === 'assigned' ? ' is-off' : ''}`} title="What Esc does: skip this order only, or keep skipping in later orders until the product sells again">
            <kbd>Esc</kbd> Skip
            <select className="pw-skip-mode" value={skipMode} disabled={view === 'assigned'} onChange={(e) => setSkipMode(e.target.value)} aria-label="Esc skip mode">
              {PW_SKIP_MODES.map(([code, label]) => <option key={code} value={code}>{label}</option>)}
            </select>
          </label>
          {superAdmin && aiOn && (
            <span className="pw-ai-slot">
              <select className="pw-select" value={aiFilter} onChange={(e) => setAiFilter(e.target.value)} aria-label="AI review"
                disabled={!aiSummary.lines}
                title="Compare AI Qty with Org Qty; a filter lists the biggest gap first">
                <option value="all">AI: all lines</option>
                <option value="lower">AI lower than Org ({aiSummary.lower})</option>
                <option value="higher">AI higher than Org ({aiSummary.higher})</option>
                <option value="same">AI same as Org ({aiSummary.same})</option>
                <option value="zero">AI 0, Org orders</option>
              </select>
              <span className="pw-aiwhy-sum" title={`${aiSummary.lines} lines with an AI qty`}>
                Org <b>{aiSummary.lines ? pwQty(aiSummary.org) : '—'}</b> · AI <b>{aiSummary.lines ? pwQty(aiSummary.ai) : '—'}</b> packs
              </span>
            </span>
          )}
          <span className="pw-keys">
            {view === 'assigned' ? <><kbd>↕</kbd> Move <kbd>→</kbd> Suppliers</>
              : <><kbd>↕</kbd> Review &amp; move <kbd>Enter</kbd> {view === 'supplier' && supplier ? 'Assign' : 'Save'}{view === 'supplier' ? <> <kbd>Del</kbd> Remove</> : null} <kbd>→</kbd> Suppliers</>}
          </span>
        </span>
        <span className="pw-bar-right pw-filter-actions">
          <span className="pw-btn-group pw-btn-group--tab" aria-label="This tab">
            {view === 'assigned' && (
              <button type="button" className="ow-btn ow-btn-sm" disabled={!supplier || removingUnavailable}
                title={supplier ? "Check this supplier's stock and unassign anything they don't have" : 'Pick a supplier first'}
                onClick={removeUnavailable}>{removingUnavailable ? 'Checking…' : 'Remove out-of-stock'}</button>
            )}
            {view === 'assigned' && (
              <button type="button" className="ow-btn ow-btn-sm" disabled={!supplier || finalized || removingUnavailable || !rows.length}
                title={supplier ? 'Unassign every product from this supplier — back to open for any supplier' : 'Pick a supplier first'}
                onClick={unassignAll}>Unassign all</button>
            )}
            {(showExport || supplier) && (
              <button type="button" className={`ow-btn ow-btn-sm${supplierContact ? ' pw-wa-on' : ''}`} disabled={!supplier}
                title={!supplier ? 'Pick a supplier first' : supplierContact ? `WhatsApp: ${supplierContact.targets.map((t) => t.name).join(', ')}${supplierContact.auto_send ? ` · auto every ${supplierContact.batch_size}` : ''}` : 'Set this supplier’s WhatsApp group / contacts'}
                onClick={() => setWaContactOpen(true)}>💬 WhatsApp{supplierContact?.auto_send ? ' · Auto' : ''}</button>
            )}
            {/* A supplier with a mail id gets ONE button, Export & Mail -- a second plain Export beside it confused users. */}
            {showExport && !(process.key !== 'pending' && supplier && mailInfo?.ready) && (
              <button type="button" ref={exportBtnRef} className="ow-btn ow-btn-sm pw-export-slot" disabled={process.key !== 'pending' && !supplier}
                title={process.key === 'pending' ? 'Export pending (reviewed, not assigned) products' : supplier ? 'Export this supplier’s order' : 'Pick a supplier first'}
                aria-expanded={exportOpen} onClick={() => setExportOpen((v) => !v)}>⬇ Export</button>
            )}
            {showExport && process.key !== 'pending' && supplier && (
              <button type="button" className={`ow-btn ow-btn-sm pw-export-slot${mailInfo?.ready ? ' pw-mail-on' : ''}`} disabled={exporting || !mailInfo?.ready}
                title={mailInfo?.ready ? `Export with the default settings and mail it to ${mailInfo.to.join(', ')}` : (mailInfo?.reason || 'Checking the supplier mail id…')}
                onClick={() => runExport({ mail: true })}>{exporting ? 'Sending…' : '✉ Export & Mail'}</button>
            )}
          </span>
          <span className="pw-btn-group" aria-label="Order tools">
            <button type="button" className={`ow-btn ow-btn-sm${bulkOpen ? ' ow-btn-primary' : ''}`} disabled={finalized || view === 'assigned'} aria-pressed={bulkOpen}
              title="Assign every reviewed product to the best supplier by purchase history — one click, no website, no screen switching"
              onClick={() => setBulkOpen((v) => !v)}>⚡ Auto Assign</button>
            <button type="button" className={`ow-btn ow-btn-sm pw-fast-slot${fastOpen ? ' ow-btn-primary' : ''}`} aria-pressed={fastOpen}
              disabled={!cover.lines.length}
              title={cover.lines.length ? 'Fast-mover lines of this order: switch 13/18 ↔ 8/10 days, pin products' : 'No fast-mover lines in this order'}
              onClick={() => { setFastOpen((v) => !v); setXferOpen(false); }}>
              ⚡ Fast movers {cover.lines.filter((l) => l.rule === 'FAST').length}/{cover.lines.length}
            </button>
            <button type="button" className={`ow-btn ow-btn-sm${xferOpen ? ' ow-btn-primary' : ''}`} aria-pressed={xferOpen}
              disabled={!transfers.list.length}
              title={transfers.list.length ? 'Store transfer requests into this store' : 'No store transfer requests into this store'}
              onClick={() => { setXferOpen((v) => !v); setFastOpen(false); }}>
              ⇄ Transfers{transfers.openCount ? ` ${transfers.openCount}` : ''}
            </button>
          </span>
          <span className="pw-btn-group" aria-label="View">
            <button type="button" className="ow-btn ow-btn-sm" aria-pressed={webOn} onClick={() => setWebOn((v) => !v)}
              title={webOn ? 'Back to supplier cards and product details' : 'Supplier websites beside the grid'}>🌐 Sites</button>
            <button type="button" className="ow-btn ow-btn-sm pw-details-slot" aria-pressed={!detailHidden} disabled={webOn}
              title={webOn ? 'Supplier websites are open on the right' : undefined} onClick={() => setDetailHidden((v) => !v)}>
              {detailHidden ? 'Show details' : 'Hide details'}
            </button>
          </span>
        </span>
      </div>
      {siteChecking && supplier && (
        <>
          <SiteCheckBar site={site} total={visible.length} siteName={sitePortal?.url ? pwCleanName(supplier.supplier_name) : ''} supplierName={pwCleanName(supplier.supplier_name)}
            busy={siteAssigning || finalized} onConfirm={confirmSiteOrder}
            extra={(
              <>
                <button type="button" className="ow-btn ow-btn-sm" disabled={harvestHook.busy || !sitePortal?.url}
                  title={harvestHook.busy
                    ? 'Reading the whole stock in the background — you can still Check products one by one below'
                    : `Read the supplier's whole stock once into Live Stock${harvestHook.avgMs ? ` — usually about ${fmtDur(harvestHook.avgMs)}` : ''}`}
                  onClick={harvestHook.harvest}>
                  {harvestHook.busy ? 'Reading stock…' : `↻ Harvest stock${harvestHook.avgMs ? ` (~${fmtDur(harvestHook.avgMs)})` : ''}`}
                </button>
                <button type="button" className="ow-btn ow-btn-sm"
                  title="Map this supplier's products to the store's products"
                  onClick={() => { setShowMapReview((v) => !v); if (!matchReview.review) matchReview.load(); }}>
                  Map products…
                </button>
              </>
            )} />
          {harvestHook.progress && (
            <div className="ow-banner ow-banner--pulse" role="status">
              {harvestHook.busy && <PulseMonitor moveKey={harvestHook.progress} label="Supplier stock harvest" />}
              {harvestHook.progress}
              {harvestHook.busy && <span className="pw-sitebar-left"> — no need to wait: use “Check” on any product to order it now.</span>}
            </div>
          )}
          {harvestHook.error && <div className="ow-banner" role="alert">{harvestHook.error}</div>}
          {matchReview.error && <div className="ow-banner" role="alert">{matchReview.error}</div>}
          {showMapReview && (
            <MatchReview review={matchReview.review} busy={matchReview.busy}
              storeProducts={visible.map((r) => ({ product_code: r.product_code || r.key, product_name: pwCleanName(r.name) }))}
              onConfirm={matchReview.confirm} />
          )}
        </>
      )}

      {exportOpen && process.key === 'pending' && (
        <ExportCard
          anchorRef={exportBtnRef} splitCount={splitCount} setSplitCount={setSplitCount} exporting={exporting}
          scopeLabel={`Pending (${visible.length} product${visible.length === 1 ? '' : 's'})`}
          onExport={runPendingExport} onClose={() => setExportOpen(false)}
          exportSettings={exportSettings} onUpdateExportSettings={updateExportSettings}
          headline="Read-only — no supplier assignment. Downloads every pending (reviewed, not yet assigned) product."
          showColumns={false} showSupplierWise={false}
          locked={exportLocked} lockedHint="File type and columns are set by your super admin."
        />
      )}
      {exportOpen && process.key !== 'pending' && (
        <ExportCard
          anchorRef={exportBtnRef} splitCount={splitCount} setSplitCount={setSplitCount} splitDefault={splitDefault} exporting={exporting}
          scopeLabel={view === 'assigned' ? `${supplier?.supplier_name || 'selected supplier'} (assigned)` : `${supplier?.supplier_name || 'selected supplier'}`}
          onExport={() => runExport()} onClose={() => setExportOpen(false)}
          exportSettings={exportSettings} onUpdateExportSettings={updateExportSettings}
          locked={exportLocked} lockedHint="File type and columns are set by your super admin."
        />
      )}
      <OrderMailSentCard sent={mailSent} onClose={closeMailSent} />
      {priceWhyKey != null && priceCheck.byCode[priceWhyKey] && (
        <PriceWhyDialog
          info={priceCheck.byCode[priceWhyKey]}
          productName={pwCleanName(priceWhyRow?.name)}
          productCode={priceWhyKey}
          orderQty={priceWhyRow ? valueOf(priceWhyRow) : null}
          onClose={closePriceWhy}
        />
      )}
      {whyOpen && <OrderWhyDialog why={why} finalQty={selected ? valueOf(selected) : null} onClose={() => setWhyOpen(false)} />}
      {fastOpen && (
        <FastMoversCard store={store} cover={cover} finalized={finalized} onToggle={toggleCover} busyCode={coverBusy}
          onClose={() => setFastOpen(false)} onError={setError}
          onPinned={(line, pin) => setBanner(pin
            ? `${pwCleanName(line.product_name)} is pinned ${pin === 'FAST' ? 'always fast' : 'never fast'} from the next order.`
            : `${pwCleanName(line.product_name)}: pin removed (top-products rule decides again).`)} />
      )}
      {xferOpen && (
        <TransfersCard store={store} transfers={transfers} onClose={() => setXferOpen(false)} onError={setError}
          onChanged={(t, res) => {
            transfers.reload();
            if (res?.restored_to_order) { setReloadTick((n) => n + 1); }
            setBanner(res?.status === 'CANCELLED'
              ? `Transfer #${t.transfer_id} cancelled${res.restored_to_order ? ` — ${t.packs} pack(s) back on the order for suppliers` : ''}.`
              : `Transfer #${t.transfer_id} marked as sent by ${t.from_store_code}.`);
          }} />
      )}
      {bulkOpen && (
        <div className="pw-bulkcard">
          <div className="pw-bulkcard-head">
            <b>Auto Assign · by purchase history</b>
            <span>Best margin of the last supplies, else the most-frequent supplier. One click — no website.</span>
            <button type="button" className="wp-btn" aria-label="Close" onClick={() => setBulkOpen(false)}>✕</button>
          </div>
          <OwBulkAssign store={store} finalized={finalized} reloadKey={reloadTick}
            selectedCode={bulkSel} onSelect={setBulkSel}
            onAssign={assignCheckStock ? assignWithStockCheck : undefined}
            confirmText={assignCheckStock
              ? 'For suppliers with a web order site, check each product’s live stock there, then assign the ones in stock? (nothing is ordered)'
              : undefined}
            extraControls={(
              <label className="pw-bulk-opt" title="Suppliers with a web order portal: confirm live stock on their own site before assigning. Suppliers without a portal are assigned by history.">
                <input type="checkbox" checked={assignCheckStock} onChange={(e) => setAssignCheckStock(e.target.checked)} /> Check stock on supplier sites
              </label>
            )}
            onAssigned={(res) => {
              setBanner(res?.message || (res?.assigned_count != null
                ? `Auto-assigned ${res.assigned_count} product(s) by purchase history. See Supplier Orders.`
                : 'Auto-assigned by purchase history. See Supplier Orders.'));
              setReloadTick((t) => t + 1);
              setBulkOpen(false);
            }}
            onError={setError} />
        </div>
      )}
      {banner && (() => {
        const savedPath = window.nexoraDesktop?.openExportPath ? (banner.split(' → ')[1] || '').trim() : '';
        const isFile = /\.(xls|xlsx|csv)$/i.test(savedPath);
        const openSaved = async () => {
          const err = await window.nexoraDesktop.openExportPath(savedPath);
          if (err) setError(`Could not open ${savedPath}: ${err}`);
        };
        return (
          <div className="ow-banner">
            <span>{banner}</span>
            {savedPath && <button type="button" className="ow-banner-open" onClick={openSaved}>{isFile ? 'Open in Excel' : 'Open folder'}</button>}
            {savedPath && lastExport && storeWhatsAppAvailable() && (
              <button type="button" className="ow-banner-open" onClick={() => setWaSendOpen(true)}>Send on WhatsApp</button>
            )}
            <button type="button" className="ow-banner-x" onClick={() => setBanner('')} aria-label="Dismiss">×</button>
          </div>
        );
      })()}
      {supplierWa.busy && <div className="ow-banner" role="status"><span>{supplierWa.busy}</span></div>}
      {waContactOpen && supplier && (
        <SupplierWhatsAppDialog store={store} supplier={supplier} contact={supplierContact}
          onClose={() => setWaContactOpen(false)} onSaved={() => supplierWa.reload()} />
      )}
      {waSendOpen && lastExport && (
        <WhatsAppSendDialog {...lastExport} onClose={() => setWaSendOpen(false)} onSent={(chat) => setBanner(`Sent on WhatsApp to ${chat}.`)} />
      )}
      {error && (
        <div className="ow-error" role="alert">
          {error}
          <button type="button" onClick={() => setError('')} aria-label="Dismiss">×</button>
        </div>
      )}

      <div className={webOn ? 'pw-body pw-body--web' : `pw-body${midPanels.length ? '' : ' pw-body--nomid'}${sidePanels.length ? '' : ' pw-body--nodetail'}`}
        style={{ '--pw-grid-w': `${gridWidth}px` }}>
        <div className="pw-gridcol">
          {aiOn && selected && <PendingOrdersCard rows={decisions.key === selected.key ? decisions.rows : []} name={pwCleanName(selected.name)} />}
          {selected && abnInfo(selected.key) && (
            <AbnormalSalesStrip
              info={abnInfo(selected.key)}
              productName={pwCleanName(selected.name)}
              multipliers={{ abnormal: abnormal.abnormal, warning: abnormal.warning }}
              busy={abnormal.busy}
              readOnly={finalized}
              onToggle={toggleAbnormal}
              infoOnly={!abnormalView}
            />
          )}
          <div className="ow-grid pw-gridbox" ref={gridRef}>
            <table className={`ow-fixed pw-grid pw-space--${colSpacing}`} style={{ minWidth: `${columns.reduce((t, c) => t + (c.width || 0), 0) + PW_PRODUCT_MIN}px` }}>
              <colgroup>{columns.map((c) => <col key={c.key} style={c.width ? { width: `${c.width}px` } : undefined} />)}</colgroup>
              <thead>
                <tr>
                    {columns.map((c) => (
                    <th key={c.key} title={c.title} className={[c.key === 'qty' ? 'ow-num ow-orqty-col' : c.align === 'right' ? 'ow-num' : c.align === 'center' ? 'pw-center' : '', c.key === 'sno' ? 'pw-sno' : '', c.key === 'name' ? 'pw-name-col' : '', c.key === 'xremark' ? 'pw-note-col' : ''].filter(Boolean).join(' ') || undefined}>
                      {c.key === 'qty'
                        ? <span className="ow-qty-header-cell"><span className="ow-qty-diff-slot" aria-hidden="true" /><span className="ow-qty-header-label">{c.label}</span></span>
                        : c.label}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {padTop > 0 && <tr aria-hidden="true" className="pw-pad"><td colSpan={columns.length} style={{ '--pw-pad-h': `${padTop}px` }} /></tr>}
                {items.map((item) => {
                  const index = item.index;
                  const row = visible[index];
                  if (!row) return null;
                  const state = pwState(row, reviewedHere.has(row.key));
                  const withCard = cardKey === row.key;
                  // Red-flag the whole row when another supplier has a better
                  // rate in stock for this product (same "switch" verdict the
                  // ▲X% badge already uses) -- not just a small badge, so a
                  // bad-rate pick is obvious at a glance in the grid.
                  const priceVerdict = supplierView ? priceCheck.byCode[row.key]?.verdict : null;
                  const cheaperElsewhere = supplierView && compareOn && row.status === 0
                    && pwCompareSuppliers(compare.byCode[row.key], currentCodes, valueOf(row)).verdict.kind === 'switch';
                  return (
                    <Fragment key={row.key}>
                    <tr data-index={index} ref={withCard ? undefined : virt.measureElement}
                      className={`pw-row pw-row--${state}${selectedKey === row.key ? ' ow-row-sel' : ''}${withCard ? ' pw-row--carded' : ''}${cover.byKey.get(row.key)?.rule === 'FAST' ? ' pw-row--fast' : ''}${cheaperElsewhere ? ' pw-row--cheaper-elsewhere' : ''}${priceVerdict === 'loss' ? ' pw-row--price-loss' : priceVerdict === 'best' ? ' pw-row--price-best' : ''}`}
                      onClick={() => focusRow(index)}>
                      {columns.map((c, ci) => (
                        <td key={c.key}
                          className={[c.key === 'qty' ? 'ow-num ow-orqty-col' : c.align === 'right' ? 'ow-num' : c.align === 'center' ? 'pw-center' : c.key === 'state' ? 'pw-state-cell' : '', c.key === 'sno' ? 'pw-sno' : '', c.key === 'name' ? 'pw-name-col' : '', c.key === 'xremark' ? 'pw-note-col' : ''].filter(Boolean).join(' ') || undefined}
                          {...(ci === 0 ? {
                            tabIndex: -1,
                            ref: (el) => { rowRefs.current[index] = el; },
                            onKeyDown: (e) => onRowKey(e, row, index),
                          } : {})}>
                          {renderCell(c, row, index, state)}
                        </td>
                      ))}
                    </tr>
                    {withCard && (
                      <tr key={`cmp-${row.key}`} ref={cardRowRef} className="pw-cmp-tr">
                        <td colSpan={columns.length}>
                          <SupplierCompareCard
                            lines={compareLines} currentCodes={currentCodes}
                            currentName={supplier?.supplier_name} orderQty={valueOf(row)}
                            assignedName={row.status === 1 ? row.supplier : null}
                            canAssign={view === 'supplier' && !compareLock(row)} lockedReason={compareLock(row)}
                            busy={assigningKey === row.key}
                            onAssign={(line) => assignFromCompare(row, line)}
                          />
                        </td>
                      </tr>
                    )}
                    </Fragment>
                  );
                })}
                {padBottom > 0 && <tr aria-hidden="true" className="pw-pad"><td colSpan={columns.length} style={{ '--pw-pad-h': `${padBottom}px` }} /></tr>}
                {!visible.length && (
                  <tr><td colSpan={columns.length} className="ow-empty">
                    {loading ? <LoadingState label={`Loading ${process.label}…`} />
                      : error ? 'Could not load — see the error above.'
                        : !store ? 'Pick a store.'
                          : needsSupplier && !supplier ? 'Pick a supplier to load its products.'
                            : abnormalView ? 'No abnormal sales left to review — continue in Qty Check.'
                              : rows.length ? 'No products match.' : `No products in ${process.label}.`}
                  </td></tr>
                )}
              </tbody>
            </table>
          </div>
          {bottomPanels.length > 0 && <div className="pw-bottom-dock">{bottomPanels.map((p) => renderPanel(p))}</div>}
        </div>

        {webOn && <div className="pw-webcol"><WebPanel key={store} ref={webRef} store={store} suppliers={suppliers} supplierCode={supplier?.supplier_code || ''} onPortal={setSitePortal} /></div>}
        {!webOn && midPanels.length > 0 && <div className="pw-supcol">{midPanels.map((p) => renderPanel(p))}</div>}
        {!webOn && sidePanels.length > 0 && (
          <aside className="pw-detail">
            <div className="ow-side-panels pw-detail-panels">{sidePanels.map((p) => renderPanel(p))}</div>
          </aside>
        )}
        {store && (
          // Publishes the latest GRN to Product Summary even when the
          // Purchase panel is hidden (no section of its own; shared cache).
          <IntelPanel key="latest-grn" sections={[]} trendFit={PW_TREND_FIT} store={store} productCode={selected?.code ?? null}
            visibleCodes={[]} mode="local" onError={setError} onLatest={onLatestPurchase} />
        )}
      </div>

      <div className="pw-footbar" role="status">
        <span className="pw-stat"><span>Products</span><b>{pwQty(totals.products)}</b></span>
        <span className="pw-stat"><span>Current row</span><b>{selectedIndex >= 0 ? `${selectedIndex + 1} / ${visible.length}` : '—'}</b></span>
        <span className="pw-stat"><span>Qty check</span><b className={totals.pending > 0 ? 'pw-warn' : undefined}>{pwQty(totals.reviewed)}/{pwQty(totals.products)}</b></span>
        <span className="pw-stat"><span>Final qty</span><b>{pwQty(totals.finalQty)}</b></span>
        <span className="pw-stat"><span>Qty 0</span><b>{pwQty(totals.zero)}</b></span>
        <span className="pw-stat"><span>Offers</span><b>{pwQty(totals.offers)}</b></span>
        {workflow && (
          <span className="pw-stat pw-stat--soft" title="Whole order, from the order workflow">
            <span>Order</span>
            <b>{pwQty(workflow.total_lines)} lines · {pwQty(workflow.assigned_lines)} assigned · {pwQty(workflow.unassigned_lines)} open</b>
          </span>
        )}
        <span className="pw-spacer" />
        {workflow && <span className="pw-stat pw-stat--value" title="Value of the lines assigned to suppliers"><span>Assigned value</span><b>{pwRupees(workflow.assigned_value)}</b></span>}
        {workflow?.status && <span className={`pw-pill ${finalized || workflow.ready ? 'pw-pill--assigned' : 'pw-pill--pending'}`}>{String(workflow.status).replace(/_/g, ' ')}</span>}
        {view === 'qty' && totals.pending > 0 && (
          <button type="button" className="ow-btn ow-btn-sm" onClick={gotoNextPending} title="Jump to the next product not reviewed yet">Next pending →</button>
        )}
        {finalized
          ? <button type="button" className="pw-primary-btn pw-primary-btn--ghost" onClick={() => finalize(true)}>Reopen order</button>
          : <button type="button" className="pw-primary-btn" disabled={!workflow?.ready} title={workflow?.ready ? 'Lock this order' : 'Complete the review first'} onClick={() => finalize(false)}>Finalize order →</button>}
      </div>

      {record && store && (
        <DocumentCard kind={record.kind} store={record.store || store} row={record.row} productCode={record.productCode} onClose={() => setRecord(null)} />
      )}
    </section>
  );
}
