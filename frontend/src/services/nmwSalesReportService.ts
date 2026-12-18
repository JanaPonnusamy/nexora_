import { api } from './apiClient'
import type {
  BillKey,
  NmwBillNotice,
  NmwCheckBill,
  NmwPurchaseEntry,
  NmwSalesBillItem,
  NmwSalesBillList,
  NmwSalesBillSummary,
  NmwStoreCustCode,
  PurchaseStatusFilter,
} from '../types/nmwSalesReport'

const base = '/api/nmw-sales-report'

export const nmwSalesReportService = {
  listBills: (
    tenantId: string,
    opts: {
      storeId?: string
      status?: string
      dateFrom?: string
      dateTo?: string
      purchaseStatus?: PurchaseStatusFilter
    } = {},
  ) => {
    const q = new URLSearchParams({ tenant_id: tenantId })
    if (opts.storeId) q.set('store_id', opts.storeId)
    if (opts.status) q.set('status', opts.status)
    if (opts.dateFrom) q.set('date_from', opts.dateFrom)
    if (opts.dateTo) q.set('date_to', opts.dateTo)
    if (opts.purchaseStatus) q.set('purchase_status', opts.purchaseStatus)
    return api.get<NmwSalesBillList>(`${base}/bills?${q.toString()}`)
  },

  billItems: (tenantId: string, billNo: string, billDate: string) =>
    api.get<{ items: NmwSalesBillItem[]; summary: NmwSalesBillSummary | null; syncing?: boolean }>(
      `${base}/bills/${encodeURIComponent(billNo)}/items?tenant_id=${encodeURIComponent(tenantId)}&bill_date=${encodeURIComponent(billDate)}`,
    ),

  purchaseEntry: (tenantId: string, billNo: string, billDate: string) =>
    api.get<NmwPurchaseEntry>(
      `${base}/bills/${encodeURIComponent(billNo)}/purchase-entry?tenant_id=${encodeURIComponent(tenantId)}&bill_date=${encodeURIComponent(billDate)}`,
    ),

  approve: (tenantId: string, bills: BillKey[], status: 'approved' | 'pending' = 'approved') =>
    api.post<{ approved: number; status: string }>(`${base}/bills/approve`, {
      tenant_id: tenantId,
      bills,
      status,
    }),

  // Godown Update: clean bills dispatched (+ the store's WhatsApp group told), marked ones held.
  checkBills: (tenantId: string, bills: NmwCheckBill[]) =>
    api.post<{ approved: number; mistakes: number; notices: NmwBillNotice[] }>(`${base}/bills/check`, {
      tenant_id: tenantId,
      bills,
    }),

  // Store PM's answer to a dispatch notice.
  storeReply: (tenantId: string, noticeId: number, bills: { bill_date: string; bill_no: string; kind: 'ok' | 'shortage'; note: string }[]) =>
    api.post<{ message_text: string }>(`${base}/bills/reply`, { tenant_id: tenantId, notice_id: noticeId, bills }),

  markCorrected: (tenantId: string, billNo: string, billDate: string) =>
    api.post<{ updated: number }>(
      `${base}/bills/${encodeURIComponent(billNo)}/corrected?tenant_id=${encodeURIComponent(tenantId)}&bill_date=${encodeURIComponent(billDate)}`,
      {},
    ),

  resendNotice: (noticeId: number) =>
    api.post<{ status: string; last_error: string | null }>(`${base}/notices/${noticeId}/resend`, {}),

  approveBefore: (tenantId: string, cutoff: string) =>
    api.post<{ approved: number; cutoff: string }>(
      `${base}/bills/approve-before?tenant_id=${encodeURIComponent(tenantId)}&cutoff=${encodeURIComponent(cutoff)}`,
      {},
    ),

  listStoreCustCodes: (tenantId: string) =>
    api.get<{ stores: NmwStoreCustCode[] }>(
      `${base}/store-cust-codes?tenant_id=${encodeURIComponent(tenantId)}`,
    ),

  setStoreCustCode: (tenantId: string, storeId: string, custCode: string, codeType: 'cust' | 'transfer' = 'cust') =>
    api.put<{ updated: number }>(
      `${base}/store-cust-codes/${encodeURIComponent(storeId)}?tenant_id=${encodeURIComponent(tenantId)}&cust_code=${encodeURIComponent(custCode)}&code_type=${codeType}`,
      {},
    ),

  importLegacyCustCodes: (tenantId: string) =>
    api.post<{ imported: number; skipped: string[]; reason?: string }>(
      `${base}/store-cust-codes/import-legacy?tenant_id=${encodeURIComponent(tenantId)}`,
      {},
    ),

  reconcile: (tenantId: string, apply = false) =>
    api.post<{
      store_code: string
      affected_bills: number
      orphan_rows: number
      deleted: number
      skipped_lag_bills: string[]
      applied: boolean
    }>(`${base}/bills/reconcile?tenant_id=${encodeURIComponent(tenantId)}&apply=${apply}`, {}),

  autoMatchCustCodes: (tenantId: string, apply = true) =>
    api.post<{
      matched: number
      unmatched?: string[]
      applied?: boolean
      reason?: string
      assignments: { store_code: string; store_name: string; customer_code: string; customer_name: string; score: number }[]
    }>(`${base}/store-cust-codes/auto-match?tenant_id=${encodeURIComponent(tenantId)}&apply=${apply}`, {}),
}
