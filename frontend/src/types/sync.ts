export interface SyncKpis {
  stores_online: number
  stores_offline: number
  sync_running: number
  queued: number
  completed_today: number
  failed_today: number
}

export interface ControlCenterStore {
  store_id: string
  store_code: string
  store_name: string
  connection_type: string
  agent_status: string
  last_sync: string | null
  current_activity: string
  is_syncing: boolean
  status: string
  last_sale_bill_at: string | null
  last_sale_bill_minutes_ago: number | null
  sale_bill_stale: boolean
  // Latest synced sale bill number (time = last_sale_bill_at) and supplier GRN.
  last_bill_no?: string | null
  last_grn_no?: number | null
  last_grn_at?: string | null
}

export interface ControlCenter {
  kpis: SyncKpis
  stores: ControlCenterStore[]
}

export interface SyncSchedule {
  schedule_id: number
  tenant_id: string | null
  store_id: string | null
  store_code: string | null
  store_name: string | null
  schedule_name: string
  schedule_type: string | null
  start_time: string | null
  interval_minutes: number | null
  sync_mode: string | null
  is_enabled: boolean
  suspended_until: string | null
  last_run_at: string | null
  next_run_at: string | null
  created_at: string | null
  status: string
}

export interface ScheduleInput {
  schedule_name: string
  schedule_type: string
  store_id: string | null
  start_time: string | null
  interval_minutes: number | null
  sync_mode: string
  is_enabled: boolean
}

/** Per-store projection: what the Schedule Plan screen actually needs to
 * show, since an all-stores schedule doesn't map 1:1 onto a single store. */
export interface ScheduleBoardRow {
  store_id: string
  store_code: string | null
  store_name: string | null
  schedule_id: number | null
  schedule_name: string | null
  schedule_type: string | null
  interval_minutes: number | null
  next_run_at: string | null
  last_run_at: string | null
  last_status: string | null
  last_execution_id: string | null
  is_running: boolean
  running_execution_id: string | null
  last_duration_seconds: number | null
}

export interface SchedulerStatus {
  max_concurrent_syncs: number
  tick_seconds: number
  worker_id: string
  last_tick_at: string | null
  last_tick_summary: Record<string, unknown> | null
  last_tick_error: string | null
}

export interface StoreHealthRow {
  store_id: string
  store_code: string
  store_name: string
  connection_type: string
  last_heartbeat: string | null
  agent_status: string
  last_sync: string | null
  pending_queue: number
  last_sale_bill_at: string | null
  last_sale_bill_minutes_ago: number | null
  sale_bill_stale: boolean
}

export interface SyncHistoryRow {
  execution_id: string
  sync_id: string
  store_id: string | null
  store_code: string | null
  store_name: string | null
  execution_type: string | null
  scope: string | null
  sync_mode: string | null
  status: string | null
  started_at: string | null
  completed_at: string | null
  duration_seconds: number | null
  triggered_by: string | null
  agent_version: string | null
  table_count: number
  rows: number
  rows_read: number
  rows_uploaded: number
  rows_inserted: number
  rows_updated: number
  rows_deleted: number
  error_count: number
  warning_count: number
  retry_count: number
  trigger_type: string | null
  scheduled_time: string | null
  schedule_name: string | null
  skip_reason: string | null
}

export interface SyncHistoryFilters {
  store_id?: string
  status?: string
  execution_type?: string
  sync_mode?: string
  search?: string
  [key: string]: string | undefined
}

export interface TimelineStage {
  stage: string
  at: string | null
}

export interface ExecutionSummary {
  execution_id: string
  tenant_id: string | null
  store_id: string | null
  execution_type: string | null
  sync_mode: string | null
  status: string | null
  started_at: string | null
  completed_at: string | null
  duration_seconds: number | null
  total_tables: number
  completed_tables: number
  failed_tables: number
  triggered_by: string | null
  store_code: string | null
  store_name: string | null
  agent_version: string | null
  tenant_name: string | null
  table_count: number
  rows_read: number
  rows_uploaded: number
  rows_inserted: number
  rows_updated: number
  rows_skipped: number
  error_count: number
  retry_count: number
  timeline: TimelineStage[]
}

export interface ExecutionTableRow {
  order: number
  table_name: string
  direction: string
  sync_type: string | null
  started_at: string | null
  completed_at: string | null
  duration_seconds: number | null
  rows_read: number
  rows_uploaded: number
  rows_inserted: number
  rows_updated: number
  rows_skipped: number
  status: string
  rows_failed: number
  chunk_count: number
}

export interface ExecutionChunkRow {
  chunk_execution_id: number
  table_name: string
  chunk_no: number
  status: string
  rows: number
  retry_count: number
  started_at: string | null
  completed_at: string | null
  duration_ms: number | null
  error_message: string | null
}

export interface ExecutionErrorRow {
  table_name: string
  chunk_no: number
  retry_count: number
  started_at: string | null
  completed_at: string | null
  error_message: string | null
}

export interface SyncStatistics {
  total_executions: number
  successful: number
  failed: number
  running: number
  success_rate: number
  avg_duration_seconds: number | null
  rows_uploaded_today: number
  largest_sync_rows: number
  largest_sync_id: string | null
  slowest_table: string | null
  slowest_table_seconds: number | null
}

export interface CatalogTable {
  schema_name: string
  table_name: string
}

/** A discovered catalog table joined to its configured state (if any). */
export interface AvailableTable {
  schema_name: string
  table_name: string
  sync_table_id: string | null
  is_configured: boolean
  is_active: boolean
  sync_mode: string | null
}

export interface SyncTable {
  sync_table_id: string
  table_name: string
  is_active: boolean
  sync_mode: string
  watermark_column: string | null
  window_days: number | null
  custom_where: string | null
  sync_order: number
}

export interface SyncTableInput {
  table_name: string
  sync_mode: string
  watermark_column: string | null
  window_days: number | null
  custom_where: string | null
  sync_order: number
  is_active: boolean
}

export interface TableColumn {
  column_name: string
  data_type: string
  column_order: number
  catalog_is_pk: boolean
  is_selected: boolean
  is_pk: boolean
  is_hash: boolean
  is_watermark: boolean
}

export interface TableColumns {
  table_name: string
  columns: TableColumn[]
}

export interface SyncTaskResult {
  task_id: string
  status: string
  created?: boolean
}

export interface PendingTask {
  execution_id: string
  tenant_id: string
  store_id: string
  execution_type: string
  sync_mode: string
  execution_status: string
  started_at: string | null
  total_tables: number
}

export interface LiveStore {
  store_id: string
  store_code: string | null
  store_name: string | null
  execution_id: string
  status: string
  sync_type: string | null
  current_table: string | null
  chunk_no: number | null
  total_chunks: number | null
  chunk_size: number | null
  rows_processed: number
  total_rows: number | null
  rows_remaining: number | null
  execution_rows_processed: number
  execution_total_rows: number | null
  rows_changed: number
  rows_uploaded: number
  rows_inserted: number
  rows_updated: number
  speed_rows_sec: number
  eta_seconds: number | null
  progress_pct: number
  started_at: string | null
  updated_at: string | null
}

export interface TableStat {
  table_name: string
  sync_mode: string
  source_rows: number | null
  ho_rows: number
  changed_today: number
  examined_today: number
  uploaded_today: number
  inserted_today: number
  updated_today: number
  skipped_today: number
  last_sync: string | null
  watermark_column: string | null
  last_business_value: string | null
}

export interface ChunkStatusRow {
  chunk_execution_id: number
  table_name: string
  chunk_no: number
  chunk_status: string
  rows_processed: number
  started_at: string | null
  completed_at: string | null
  error_message: string | null
}

export interface RegistryPopulateResult {
  status: string
  tables_discovered: number
  new_tables: number
  existing_tables: number
  total_registry_tables: number
}

export interface TablePromoteResult {
  status: string
  registry_tables: number
  promoted_tables: number
  existing_tables: number
  total_master_tables: number
}

export interface AgentOpsRow {
  store_id: string
  store_name: string
  store_code: string
  agent_version: string | null
  connection_status: string | null
  last_heartbeat: string | null
  desired_state: 'RUNNING' | 'STOPPED'
  desired_version: string | null
  watchdog_version: string | null
  installed_agent_version: string | null
  service_state: string | null
  last_action: string | null
  watchdog_last_heartbeat: string | null
}

export interface AgentRelease {
  version: string
  file_name: string
  sha256: string
  file_size: number
  is_current: boolean
  notes: string | null
  released_at: string | null
}

export interface AgentOpsLogRow {
  audit_id: number
  store_id: string
  store_code: string | null
  store_name: string | null
  event_type: string
  detail: string | null
  target_version: string | null
  created_at: string | null
}

/* ---- Sync Overview (GET /api/sync/overview) — one-call Sync Live dashboard ---- */

export interface SyncOverviewStore {
  store_id: string
  store_code: string
  store_name: string
  tenant_id: string | null
  tenant_name: string | null
  is_active: boolean
  connection_type: string | null
  last_heartbeat: string | null
  agent_version: string | null
  agent_status: 'Online' | 'Offline'
  last_execution_status: string | null
  last_execution_started_at: string | null
  last_execution_completed_at: string | null
  last_execution_mode: string | null
  last_sync: string | null
  is_syncing: boolean
  last_sale_bill_at: string | null
  last_sale_bill_minutes_ago: number | null
  sale_bill_stale: boolean
  last_bill_no: string | null
  last_grn_no: number | null
  last_grn_at: string | null
  /** Set when the store lives on another HO than the one serving this page. */
  ho_id?: string
}

export interface SyncOverviewActivity {
  execution_id: string
  store_id: string | null
  store_code: string | null
  store_name: string | null
  tenant_name: string | null
  execution_type: string | null
  sync_mode: string | null
  status: string | null
  trigger_type: string | null
  started_at: string | null
  completed_at: string | null
  duration_seconds: number | null
  skip_reason: string | null
}

export interface SyncOverviewDay {
  completed: number
  failed: number
  success_rate: number | null
  avg_duration_seconds: number | null
  rows_synced: number
}

export interface SyncOverview {
  generated_at: string
  tenant_id: string | null
  tenants: { tenant_id: string; tenant_name: string; is_active: boolean }[]
  summary: {
    tenants_total: number
    tenants_active: number
    stores_total: number
    stores_active: number
    stores_inactive: number
    stores_online: number
    stores_offline: number
    stores_syncing: number
  }
  today: SyncOverviewDay & {
    skipped: number
    running: number
    paused: number
    pending: number
  }
  yesterday: SyncOverviewDay
  stores: SyncOverviewStore[]
  recent: SyncOverviewActivity[]
  live: LiveStore[]
}
