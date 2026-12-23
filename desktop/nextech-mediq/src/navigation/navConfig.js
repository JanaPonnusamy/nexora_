// Explicit navigation/route identity registry. Per Phase 8 §8: "Only
// display modules that have a working implementation or a clearly
// identified development status" — every entry's `status` must be honest.
// Do not flip a module to 'ready' until its vertical slice actually works.

export const MODULE_STATUS = Object.freeze({
  READY: 'ready',
  IN_PROGRESS: 'in_progress',
  PLANNED: 'planned',
});

export const NAV_GROUPS = [
  {
    id: 'dashboard',
    label: 'Dashboard',
    icon: 'dashboard',
    items: [
      {
        id: 'dashboard',
        label: 'Dashboard',
        path: '/dashboard',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'dashboard',
        description: 'Workspace overview and module status.',
      },
    ],
  },
  {
    id: 'inventory',
    label: 'Inventory',
    icon: 'inventory',
    items: [
      {
        id: 'quick-stock',
        label: 'Quick Stock',
        path: '/quick-stock',
        status: MODULE_STATUS.READY,
        icon: 'bolt',
        description: 'Fast cross-store product lookup from the existing Quick Stock page. Search, chart, batches, purchases and sales stay on that screen.',
      },
      {
        id: 'stock-enquiry',
        label: 'Stock Enquiry',
        path: '/stock-enquiry',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'stockEnquiry',
        description: 'Search product stock across branches.',
      },
      {
        id: 'customer-enquiry',
        label: 'Customer Enquiry',
        path: '/customer-enquiry',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'customerEnquiry',
        description: 'Customer product requests: loose qty, stock and supplier check, order assignment, WhatsApp when received.',
      },
      {
        id: 'non-moving-stock',
        label: 'Non-Moving Stock',
        path: '/inventory/non-moving',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'pause',
        description: 'Dwell-days non-moving stock for the selected store.',
      },
      {
        id: 'stock-check',
        label: 'Stock Check',
        path: '/inventory/stock-check',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'stockCheck',
        description: 'Sublocation physical-count sheet.',
      },
      {
        id: 'stock-integrity',
        label: 'Stock Integrity',
        path: '/inventory/stock-integrity',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'integrity',
        description: 'Batch stock compared with product totals.',
      },
      {
        id: 'product-mapping',
        label: 'Product Mapping',
        path: '/inventory/product-mapping',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'mapping',
        description: 'Store product search for mapping.',
      },
      {
        id: 'label-export',
        label: 'Label Export',
        path: '/inventory/label-export',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'tags',
        description: 'Review products for labelling, assign box locations, and export/print label sheets.',
      },
      {
        id: 'store-health',
        label: 'Store Health',
        path: '/sync/store-health',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'health',
        description: 'Per-store agent reachability and staleness.',
      },
    ],
  },
  {
    id: 'procurement',
    label: 'Procurement & Suppliers',
    icon: 'procurement',
    items: [
      // First under Procurement (owner 2026-11-29): the group header opens it.
      {
        id: 'procurement-workspace',
        label: 'Procurement Workspace',
        path: '/procurement',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'workspace',
        description: 'Read-only procurement cycle list.',
      },
      {
        id: 'supplier-stock',
        label: 'Supplier Stock',
        path: '/supplier-stock',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'boxes',
        description: 'Supplier list, product search, warehouse-stock filter, and detail (offer, mapping, stock, near expiry, purchase history). Excel import and mapping/assignment writes are not sent.',
      },
      {
        id: 'supplier-stock-list',
        label: 'Supplier Stock List',
        path: '/supplier-stock-list',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'supplierList',
        description: 'Current supplier stock rows by tenant and supplier, every store or one.',
      },
      {
        id: 'supplier-offers',
        label: 'Supplier Offer List',
        path: '/supplier-offers',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'supplierList',
        description: 'Free-goods offers from our purchases, supplier web portals and supplier offer files; central offer list (lot sells in 45 days) and offers a store missed.',
      },
      {
        id: 'stock-analysis',
        label: 'Stock Analysis',
        path: '/procurement/stock-analysis',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'stockEnquiry',
        description: 'Product list loaded from Excel; pick a product to see its stock, trend, batches, purchases and bills in every store. Instant Order Qty per row, exported with the list.',
      },
      {
        id: 'rate-analysis',
        label: 'Rate Analysis',
        path: '/supplier-intelligence/rate-analysis',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'rate',
        description: 'Supplier purchase-value list. Quote runs stay off this screen.',
      },
      {
        id: 'order-entry',
        label: 'Order Review (Qty Check)',
        path: '/procurement/order-entry',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'qtyCheck',
        description: 'Admin qty-review queue. Reads order-entry readiness. Does not start an order.',
      },
      {
        id: 'pm-order-entry',
        label: 'Purchase Entry Complete',
        path: '/procurement/order-entry-submit',
        status: MODULE_STATUS.READY,
        icon: 'purchaseDone',
        description: 'Purchase Manager: last bill + last GRN submit for your store, with automated-queue status, Automation settings (queue delay, production mode, message-type targets), and Received/Not-Ordered.',
      },
      {
        id: 'order-gap-review',
        label: 'Pending Supply Review',
        path: '/procurement/order-gap-review',
        status: MODULE_STATUS.READY,
        icon: 'pending',
        description: 'Purchase Manager: reconciliation since the store\'s last placed order -- ordered-but-not-received, received-but-not-ordered, and a persisted pending-reminder list.',
      },
      {
        id: 'supply-watch',
        label: 'Not-Supplied Watch',
        path: '/procurement/supply-watch',
        status: MODULE_STATUS.READY,
        icon: 'pending',
        description: 'Products a supplier did not supply, checked every day against the supplier stock lists (web portals); order them when a supplier has stock, or remove them with a reason.',
      },
      {
        id: 'legacy-order',
        label: 'Legacy Order',
        path: '/procurement/legacy-order',
        status: MODULE_STATUS.READY,
        icon: 'archive',
        description: 'Generate OrderNMC orders for stores in every tenant. Super admin only.',
      },
      {
        id: 'previous-order-comparison',
        label: 'Previous Order Comparison',
        path: '/procurement/previous-order-comparison',
        status: MODULE_STATUS.READY,
        icon: 'compare',
        description: 'Compare a store’s current order against a previous backup order, review supplier-by-supplier, and restore. Purchase Manager and super admin.',
      },
      {
        id: 'export-settings',
        label: 'Export Settings',
        path: '/procurement/export-settings',
        status: MODULE_STATUS.READY,
        icon: 'exportSettings',
        description: 'Per store + supplier order export: rows per file, file format, columns and header names. Super admin only.',
      },
      {
        id: 'procurement-rules',
        label: 'Procurement Rules',
        path: '/procurement/rules',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'rules',
        description: 'Rules catalog. Overrides are not saved.',
      },
      {
        id: 'received-not-ordered',
        label: 'Received, Not Ordered',
        path: '/procurement/received-not-ordered',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'inbox',
        description: 'Supplier GRN lines received for products the app put on none of its orders. Read-only, as of the last sync.',
      },
    ],
  },
  {
    id: 'sales-reports',
    label: 'Sales & Reports',
    icon: 'reports',
    items: [
      {
        id: 'warehouse-bill-export',
        label: 'Warehouse Bill Export',
        path: '/inventory/warehouse-bill-export',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'warehouse',
        description: 'Warehouse dispatch bills.',
      },
      {
        id: 'sales-reports',
        label: 'Sales & Reports',
        path: '/sales-reports',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'reports',
        description: 'Report catalog. Sample-row report runs are not shown.',
      },
      {
        id: 'sale-analysis',
        label: 'Sale Analysis',
        path: '/sales-reports/sale-analysis',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'trend',
        description: 'Product lookup for sale analysis.',
      },
      {
        id: 'expiry-report',
        label: 'Expiry Report',
        path: '/sales-reports/expiry',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'expiry',
        description: 'Store summary of supplier expiry.',
      },
      {
        id: 'expiry-stock',
        label: 'Expiry Stock',
        path: '/sales-reports/expiry-stock',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'expired',
        description: 'Cutting-expiry report for the selected store. A different report from Expiry Report.',
      },
      {
        id: 'time-report',
        label: 'Time Report',
        path: '/tools/time-report',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'clock',
        description: 'Attendance source metadata.',
      },
    ],
  },
  {
    id: 'admin-reports',
    label: 'Admin Reports',
    icon: 'reports',
    items: [
      {
        id: 'supplier-overview',
        label: 'Supplier Overview',
        path: '/admin-reports/supplier-overview',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'supplier',
        description: 'Key report: supplier-wise stock, sales, margin on sale, outstanding, non-moving, expiring-in-90-days and expired stock. Super admin only.',
      },
      {
        id: 'supplier-stock-sales',
        label: 'Supplier Stock & Sales',
        path: '/admin-reports/supplier-stock-sales',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'pie',
        description: 'Supplier-wise stock value, sales, margin and share of sales. Top 30 suppliers, the rest under Others. Whole tenant, store-wise or both; abstract or details. Super admin only.',
      },
      {
        id: 'store-reports',
        label: 'Store Reports',
        path: '/admin-reports/store-reports',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'store',
        description: 'All legacy Reports-screen reports for one store: Stock Adjustment (stock correction), Sales, Margin, Daily Margin, Non Moving, Purchased Not Sold, Purchase Contribution, EYRUS and expiry. Super admin only.',
      },
      {
        id: 'monthly-sales',
        label: 'Monthly Sales Analysis',
        path: '/admin-reports/monthly-sales',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'monthly',
        description: 'All stores, last 6-12 months: sales, margin, stock and pending by month, with trend, growers/decliners and a two-month compare. Super admin only.',
      },
      {
        id: 'daily-sales-summary',
        label: 'Daily Sales Summary',
        path: '/admin-reports/daily-summary',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'daily',
        description: 'Previous-day sales per store, split series-wise, with stock-correction values. Final after 9:30 AM. Super admin only.',
      },
      {
        id: 'tenant-analysis',
        label: 'Tenant Analysis',
        path: '/admin-reports/tenant-analysis',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'reports',
        description: 'One run for a whole tenant: nil stock, dead & non-moving stock, rate difference and margin for every store, as one PDF + Excel. Run now or after the next sync of every store; daily auto-run optional. Super admin only.',
      },
      {
        id: 'offer-purchase-report',
        label: 'Offer Purchase Report',
        path: '/admin-reports/offer-purchase',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'reports',
        description: 'Purchases made without an offer available from any supplier, offers one store got and another missed, and items the warehouse bought with an offer and sent to the stores. Loss per line, store, supplier and month; Excel. Super admin only.',
      },
      {
        id: 'review-reports',
        label: 'Review Reports',
        path: '/admin-reports/review-reports',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'reports',
        description: 'Review pack and its reports rebuilt from fresh store data: store comparison, non-moving and expiry, excess and interest, stock-in-hand buying, suppliers, buying findings, expiry, deep analysis, salesman, RG Life. PDF + Excel, about 30-40 minutes a run. Super admin only.',
      },
      {
        id: 'sister-stock-control',
        label: 'Sister Stock Control',
        path: '/admin-reports/sister-stock',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'reports',
        description: 'Order lines another store holds unsold become store transfers instead of supplier orders; supplier orders placed anyway carry the PM reason. Transfers made, still open and overrides per store. Super admin only.',
      },
    ],
  },
  {
    id: 'ai-intelligence',
    label: 'AI Intelligence',
    icon: 'spark',
    items: [
      {
        id: 'ai-intelligence',
        label: 'AI Intelligence',
        path: '/ai-intelligence',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'spark',
        description: 'Assisted pharmaceutical intelligence.',
      },
    ],
  },
  {
    id: 'system-administration',
    label: 'System & Administration',
    icon: 'admin',
    items: [
      {
        id: 'live-queries',
        label: 'Live Queries',
        path: '/sync/live-queries',
        status: MODULE_STATUS.READY,
        icon: 'query',
        description: 'Currently-executing requests on central OrderNMC, longest-running first, with a Kill action to release stuck locks. Super admin only.',
        sectionLabel: 'Synchronization',
      },
      {
        id: 'order-automation',
        label: 'Order Automation',
        path: '/administration/order-automation',
        status: MODULE_STATUS.READY,
        icon: 'workflow',
        description: 'Automated Order Entry settings (queue delay, production mode) and per-message-type WhatsApp targets, per store. Moved off the PM-facing Order Entry screen -- super admin only.',
        sectionLabel: 'Administration',
      },
      {
        id: 'sync-live',
        label: 'Sync Live',
        path: '/sync/live',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'sync',
        description: 'Live per-store sync status and control-center snapshot.',
        sectionLabel: 'Synchronization',
      },
      {
        id: 'sync-history',
        label: 'Sync History',
        path: '/sync/history',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'history',
        description: 'Completed sync runs and their statistics.',
      },
      {
        id: 'order-cache-monitor',
        label: 'Order Cache Monitor',
        path: '/sync/order-cache',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'cache',
        description: 'Per-store local SQLite order cache: file age, last write-back, unsynced rows, force pull/push/import.',
        sectionLabel: 'Synchronization',
      },
      {
        id: 'device-control',
        label: 'Device Control',
        path: '/sync/device-control',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'device',
        description: 'Start, stop, pause, restart and update Nexora apps on enrolled PCs. Commands are the ones Device Control already sends.',
      },
      {
        id: 'remote-terminal',
        label: 'Remote Terminal',
        path: '/sync/terminal',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'terminal',
        description: 'Terminal session for an enrolled device.',
      },
      {
        id: 'ho-federation',
        label: 'All HOs',
        path: '/sync/all-hos',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'building',
        description: 'Every store, product rate and sync/backend health across every registered HO (.32/.73/.80) in one screen. Super admin only.',
        sectionLabel: 'Synchronization',
      },
      {
        id: 'platform-hos',
        label: 'Platform HOs',
        path: '/sync/platform-hos',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'building',
        description: 'The platform HO and every HO linked below it: add an HO, test its LAN/public link, and see its stores and devices. Super admin only.',
      },
      {
        id: 'platform-users',
        label: 'Platform Users',
        path: '/sync/platform-users',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'admin',
        description: 'Create store users once and push them to the HO that owns the tenant; change passwords, edit stores/roles, disable. Super admin only.',
      },
      {
        id: 'whatsapp-profiles',
        label: 'WhatsApp Profiles',
        path: '/sync/whatsapp-profiles',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'admin',
        description: 'Every store PC and user WhatsApp in the desktop apps: link state, number, messages sent / failed, order images, and automatic sending on/off. Super admin only.',
      },
      {
        id: 'administration',
        label: 'Administration',
        path: '/administration',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'admin',
        description: 'User directory for this login. No user is created here.',
        sectionLabel: 'Administration',
      },
      {
        id: 'platform-admin',
        label: 'Platform',
        path: '/administration/platform',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'identity',
        description: 'Roles and stores visible to this login. No role, store, user, or tenant is created, edited, or deactivated here.',
      },
      {
        id: 'document-extraction',
        label: 'Document Extraction',
        path: '/tools/document-extraction',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'scan',
        description: 'Invoice import history. Upload, OCR, review edits, and save/export are not sent from here.',
        sectionLabel: 'Tools',
      },
      {
        id: 'pass-gen',
        label: 'Pass Gen',
        path: '/tools/pass-gen',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'key',
        description: 'Generates a real store ordering passcode. This is a real generate call, not a dry run.',
      },
      {
        id: 'nmw-hsn',
        label: 'NMW HSN Check',
        path: '/tools/nmw-hsn',
        status: MODULE_STATUS.READY,
        icon: 'scan',
        description: 'Connects to the NMW database, lists bill lines whose HSN the e-invoice portal rejects (error 2311), and fixes the HSN when you press Update. Super admin only.',
      },
      {
        id: 'my-whatsapp',
        label: 'My WhatsApp',
        path: '/tools/my-whatsapp',
        status: MODULE_STATUS.READY,
        icon: 'phone',
        description: 'Link your own WhatsApp and send messages / files to any chat or group from your number. Live only while you are signed in.',
      },
      {
        id: 'whatsapp',
        label: 'WhatsApp',
        path: '/tools/whatsapp',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'chat',
        description: 'Read-only WhatsApp bridge status (profiles, targets, send log). No message is composed or sent here.',
      },
      {
        id: 'settings',
        label: 'Settings',
        path: '/settings',
        status: MODULE_STATUS.IN_PROGRESS,
        icon: 'settings',
        description: 'Session and application details.',
      },
    ],
  },
];

/** Flat list kept for tests and callers that previously used NAV_SECTIONS. */
export const NAV_SECTIONS = NAV_GROUPS.flatMap((group) =>
  group.items.map((item) => ({ ...item, groupId: group.id, groupLabel: group.label }))
);

export function isNavItemEnabled(item) {
  return item.status !== MODULE_STATUS.PLANNED;
}

export function findNavItemByPath(pathname) {
  const normalized = pathname.replace(/\/$/, '') || '/';
  return NAV_SECTIONS.find((item) => item.path === normalized) ?? null;
}

export function breadcrumbsForPath(pathname) {
  const item = findNavItemByPath(pathname);
  if (pathname === '/help') return [{ label: 'Help & Guide', path: null }];
  if (!item) {
    return [{ label: 'Workspace', path: '/dashboard' }];
  }
  const crumbs = [{ label: item.groupLabel, path: item.groupId === 'dashboard' ? item.path : null }];
  if (item.label !== item.groupLabel) {
    crumbs.push({ label: item.label, path: item.path });
  }
  return crumbs;
}

export function searchNavItems(query) {
  const q = query.trim().toLowerCase();
  if (!q) return NAV_SECTIONS;
  return NAV_SECTIONS.filter(
    (item) =>
      item.label.toLowerCase().includes(q) ||
      item.groupLabel.toLowerCase().includes(q) ||
      (item.description || '').toLowerCase().includes(q)
  );
}

export function statusLabel(status) {
  if (status === MODULE_STATUS.READY) return 'Ready';
  if (status === MODULE_STATUS.IN_PROGRESS) return 'In progress';
  return 'Planned';
}
