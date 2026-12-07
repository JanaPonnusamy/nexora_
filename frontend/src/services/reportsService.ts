import { api } from './apiClient'
import type {
  EyrusStore, ReportDef, ReportParams, ReportResult, RgSalesMeasure, RgSalesSettings, RgSalesView, SupplierOption,
} from '../types/reports'

function qs(params: Record<string, string | number | undefined>): string {
  const parts = Object.entries(params)
    .filter(([, v]) => v !== undefined && v !== '' && v !== null)
    .map(([k, v]) => `${k}=${encodeURIComponent(String(v))}`)
  return parts.length ? `?${parts.join('&')}` : ''
}

export const reportsService = {
  catalog: () =>
    api.get<{ reports: ReportDef[] }>('/api/reports').then((r) => r.reports),

  suppliers: (tenantId: string, storeId: string, q: string, limit = 30) =>
    api
      .get<{ suppliers: SupplierOption[] }>(
        `/api/reports/suppliers${qs({ tenant_id: tenantId, store_id: storeId, q, limit })}`,
      )
      .then((r) => r.suppliers),

  run: (reportKey: string, tenantId: string, storeId: string, params: ReportParams) =>
    api.get<ReportResult>(
      `/api/reports/${reportKey}${qs({
        tenant_id: tenantId,
        store_id: storeId,
        from: params.from,
        to: params.to,
        dwell_days: params.dwell_days,
        supplier_code: params.supplier_code,
        division_code: params.division_code,
      })}`,
    ),

  /** RG LIFESCIENCES sales with margin; storeId '' = every retail store. */
  rgSales: (tenantId: string, storeId: string, from: string, to: string, view: RgSalesView, measure: RgSalesMeasure) =>
    api.get<ReportResult>(
      `/api/reports/rg-sales${qs({ tenant_id: tenantId, store_id: storeId, from, to, view, measure })}`,
    ),

  /** The RG Life Sales view as a PNG (same parameters as rgSales). */
  rgSalesImage: (tenantId: string, storeId: string, from: string, to: string, view: RgSalesView, measure: RgSalesMeasure) =>
    api.blob(`/api/reports/rg-sales/image.png${qs({ tenant_id: tenantId, store_id: storeId, from, to, view, measure })}`),

  rgSalesSettings: () => api.get<RgSalesSettings>('/api/reports/rg-sales/settings'),

  saveRgSalesSettings: (settings: RgSalesSettings) => api.put<RgSalesSettings>('/api/reports/rg-sales/settings', settings),

  /** Sends the view's image to the saved MD mobile from HO's WhatsApp. */
  rgSalesSendMd: (tenantId: string, storeId: string, from: string, to: string, view: RgSalesView, measure: RgSalesMeasure) =>
    api.post<{ sent_to: string; phone: string }>(
      `/api/reports/rg-sales/send-md${qs({ tenant_id: tenantId, store_id: storeId, from, to, view, measure })}`, {},
    ),

  eyrusStores: (tenantId: string) =>
    api
      .get<{ stores: EyrusStore[] }>(`/api/reports/eyrus-7day/stores${qs({ tenant_id: tenantId })}`)
      .then((r) => r.stores),

  /** One store's EYRUS 7-day sheet as a coloured PNG. */
  eyrusImage: (tenantId: string, storeId: string) =>
    api.blob(`/api/reports/eyrus-7day/image.png${qs({ tenant_id: tenantId, store_id: storeId })}`),
}
