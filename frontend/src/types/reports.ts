// Reports module types (ported from the legacy WinForms Reports).

export interface ReportColumn {
  key: string
  label: string
  align: 'left' | 'right' | 'center'
  format: 'money' | 'int' | 'date' | null
}

export interface ReportDef {
  key: string
  label: string
  group: string
  needs_date_range?: boolean
  needs_dwell_days?: boolean
  needs_supplier?: boolean
  needs_division?: boolean
  /** The report also renders as a coloured PNG (download / WhatsApp). */
  has_image?: boolean
  /** The store can be left empty = every retail store (store-wise columns). */
  all_stores?: boolean
}

/** RG Life Sales layout and the per-store column measure. */
export type RgSalesView = 'summary' | 'daily' | 'products'
export type RgSalesMeasure = 'value' | 'qty' | 'margin'

export interface ReportResult {
  report: string
  title: string
  columns: ReportColumn[]
  rows: Record<string, unknown>[]
  summary: Record<string, unknown> | null
  meta?: Record<string, unknown> | null
}

export interface SupplierOption {
  supplier_code: string
  supplier_name: string | null
}

/** Parameters that drive a report run (all optional beyond tenant/store). */
export interface ReportParams {
  from?: string
  to?: string
  dwell_days?: number
  supplier_code?: string
  division_code?: string
}

/** A store the EYRUS (RG LIFESCIENCES) 7-day sheet goes to. */
export interface EyrusStore {
  store_id: string
  store_code: string
  store_name: string
  /** The store's WhatsApp group (Order Automation > ORDER_GENERATED). */
  group_name: string | null
}

/** The MD the RG Life Sales image goes to from HO's WhatsApp. */
export interface RgSalesSettings {
  md_name: string
  /** Digits with country code (91...), '' = not set. */
  md_phone: string
}
