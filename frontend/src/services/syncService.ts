import { api } from './apiClient'
import type {
  AvailableTable,
  CatalogTable,
  ChunkStatusRow,
  ControlCenter,
  ExecutionChunkRow,
  ExecutionErrorRow,
  ExecutionSummary,
  ExecutionTableRow,
  LiveStore,
  PendingTask,
  TableStat,
  RegistryPopulateResult,
  ScheduleBoardRow,
  ScheduleInput,
  SchedulerStatus,
  StoreHealthRow,
  SyncHistoryFilters,
  SyncHistoryRow,
  SyncOverview,
  SyncSchedule,
  SyncStatistics,
  SyncTable,
  SyncTableInput,
  SyncTaskResult,
  TableColumns,
  TablePromoteResult,
} from '../types/sync'

function buildQuery(params: Record<string, string | undefined>): string {
  const qs = Object.entries(params)
    .filter(([, v]) => v != null && v !== '')
    .map(([k, v]) => `${k}=${encodeURIComponent(v as string)}`)
    .join('&')
  return qs ? `?${qs}` : ''
}

const HO_HEADER = 'X-Nexora-HO'
const hoHeaders = (hoId?: string) => (hoId ? { [HO_HEADER]: hoId } : undefined)

export interface HoNodeRef { ho_id: string; label: string; is_self: boolean; is_active: boolean }

type Day = SyncOverview['today']

// Sum / merge per-HO overviews so one Sync Live page covers every HO.
function mergeOverviews(allParts: { ho: string; data: SyncOverview }[]): SyncOverview {
  // A tenant can be registered on several HOs (.80 mirrors Nathan, .73 serves it).
  // The HO holding most of its stores owns it; the others are dropped so nothing is double counted.
  const owner = new Map<string, { ho: string; n: number }>()
  for (const p of allParts) {
    const per = new Map<string, number>()
    for (const st of p.data.stores) if (st.tenant_id) per.set(st.tenant_id, (per.get(st.tenant_id) ?? 0) + 1)
    for (const [tid, n] of per) if (!owner.has(tid) || n > (owner.get(tid) as { n: number }).n) owner.set(tid, { ho: p.ho, n })
  }
  const owns = (ho: string, tid: string | null) => !tid || owner.get(tid)?.ho === ho
  const parts = allParts
    .filter((p) => allParts.length === 1 || [...owner.values()].some((o) => o.ho === p.ho))
    .map((p) => ({
      ho: p.ho,
      data: { ...p.data, tenants: p.data.tenants.filter((t) => owns(p.ho, t.tenant_id) || !owner.has(t.tenant_id)), stores: p.data.stores.filter((st) => owns(p.ho, st.tenant_id)) },
    }))
  const liveIds = new Set(parts.flatMap((p) => p.data.live.map((l) => l.store_id)))
  const kept = parts.flatMap((p) => p.data.stores)
  const active = kept.filter((st) => st.is_active)
  const day = (rows: Day[]) => {
    const completed = rows.reduce((a, r) => a + r.completed, 0)
    const failed = rows.reduce((a, r) => a + r.failed, 0)
    const timed = rows.filter((r) => r.avg_duration_seconds != null && r.completed > 0)
    const w = timed.reduce((a, r) => a + r.completed, 0)
    return {
      completed, failed,
      success_rate: completed + failed ? Math.round((completed / (completed + failed)) * 1000) / 10 : null,
      avg_duration_seconds: w ? timed.reduce((a, r) => a + (r.avg_duration_seconds as number) * r.completed, 0) / w : null,
      rows_synced: rows.reduce((a, r) => a + r.rows_synced, 0),
      skipped: rows.reduce((a, r) => a + (r.skipped ?? 0), 0),
      running: rows.reduce((a, r) => a + (r.running ?? 0), 0),
      paused: rows.reduce((a, r) => a + (r.paused ?? 0), 0),
      pending: rows.reduce((a, r) => a + (r.pending ?? 0), 0),
    }
  }
  const tenants = new Map<string, SyncOverview['tenants'][number]>()
  for (const p of parts) for (const t of p.data.tenants) if (!tenants.has(t.tenant_id)) tenants.set(t.tenant_id, t)
  const y = day(parts.map((p) => ({ ...p.data.yesterday, skipped: 0, running: 0, paused: 0, pending: 0 })))
  const when = (iso: string | null) => (iso ? Date.parse(iso) || 0 : 0)
  return {
    generated_at: parts[0].data.generated_at,
    tenant_id: parts[0].data.tenant_id,
    tenants: [...tenants.values()],
    summary: {
      tenants_total: tenants.size, tenants_active: [...tenants.values()].filter((t) => t.is_active).length,
      stores_total: kept.length, stores_active: active.length, stores_inactive: kept.length - active.length,
      stores_online: active.filter((st) => st.agent_status === 'Online').length,
      stores_offline: active.filter((st) => st.agent_status !== 'Online').length,
      stores_syncing: active.filter((st) => st.is_syncing || liveIds.has(st.store_id)).length,
    },
    today: day(parts.map((p) => p.data.today)),
    yesterday: { completed: y.completed, failed: y.failed, success_rate: y.success_rate, avg_duration_seconds: y.avg_duration_seconds, rows_synced: y.rows_synced },
    stores: parts.flatMap((p) => p.data.stores.map((s) => ({ ...s, ho_id: p.ho }))),
    recent: parts.flatMap((p) => p.data.recent).sort((a, b) => when(b.started_at) - when(a.started_at)).slice(0, 20),
    live: parts.flatMap((p) => p.data.live),
  }
}

let hoNodesCache: Promise<HoNodeRef[]> | null = null
const tenantHo = new Map<string, string>()

export const syncService = {
  /** Active HO nodes known to the platform; [] when this is not a platform HO / not a super admin. */
  hoNodes: (): Promise<HoNodeRef[]> => {
    hoNodesCache ??= api.get<{ nodes: HoNodeRef[]; platform_mode: boolean }>('/api/platform-hub/ho-nodes')
      .then((r) => (r.platform_mode ? r.nodes.filter((n) => n.is_active) : []))
      .catch(() => [])
    return hoNodesCache
  },
  /** Sync Live across every HO (merged); falls back to this HO alone. */
  overviewAll: async (tenantId?: string, signal?: AbortSignal): Promise<SyncOverview & { unreachable: string[] }> => {
    const nodes = await syncService.hoNodes()
    if (nodes.length < 2) return { ...(await syncService.overview(tenantId, signal)), unreachable: [] }
    const known = tenantId ? tenantHo.get(tenantId) : undefined
    const targets = known ? nodes.filter((n) => n.ho_id === known) : nodes
    const settled = await Promise.allSettled(targets.map((n) =>
      syncService.overview(tenantId, signal, n.is_self ? undefined : n.ho_id).then((data) => ({ ho: n.ho_id, data }))))
    const parts = settled.flatMap((r) => (r.status === 'fulfilled' ? [r.value] : []))
    const unreachable = targets.filter((_, i) => settled[i].status === 'rejected').map((n) => n.label)
    if (!parts.length) throw (settled[0] as PromiseRejectedResult).reason
    for (const p of parts) for (const t of p.data.tenants) tenantHo.set(t.tenant_id, p.ho)
    const merged = mergeOverviews(parts)
    const selfId = nodes.find((n) => n.is_self)?.ho_id
    // Stores on this HO need no routing header.
    return { ...merged, stores: merged.stores.map((s) => (s.ho_id === selfId ? { ...s, ho_id: undefined } : s)), unreachable }
  },
  controlCenter: () => api.get<ControlCenter>('/api/sync/control-center'),
  /** One-call Sync Live dashboard payload (optionally tenant-scoped). */
  overview: (tenantId?: string, signal?: AbortSignal, hoId?: string) =>
    api.get<SyncOverview>(`/api/sync/overview${buildQuery({ tenant_id: tenantId })}`, { signal, headers: hoHeaders(hoId) }),
  schedules: () => api.get<SyncSchedule[]>('/api/sync/schedules'),
  createSchedule: (body: ScheduleInput) =>
    api.post<SyncSchedule>('/api/sync/schedules', body),
  updateSchedule: (scheduleId: number, body: ScheduleInput) =>
    api.put<SyncSchedule>(`/api/sync/schedules/${scheduleId}`, body),
  setScheduleStatus: (scheduleId: number, isEnabled: boolean) =>
    api.patch<SyncSchedule>(`/api/sync/schedules/${scheduleId}/status`, { is_enabled: isEnabled }),
  suspendSchedule: (scheduleId: number, suspendedUntil: string | null) =>
    api.patch<SyncSchedule>(`/api/sync/schedules/${scheduleId}/suspend`, { suspended_until: suspendedUntil }),
  deleteSchedule: (scheduleId: number) =>
    api.delete<void>(`/api/sync/schedules/${scheduleId}`),
  seedSchedules: () =>
    api.post<{ created: number; stores: number }>('/api/sync/schedules/seed', {}),
  scheduleBoard: () => api.get<ScheduleBoardRow[]>('/api/sync/schedules/board'),
  schedulerStatus: () => api.get<SchedulerStatus>('/api/sync/scheduler/status'),
  storeHealth: () => api.get<StoreHealthRow[]>('/api/sync/store-health'),
  history: (filters: SyncHistoryFilters = {}) =>
    api.get<SyncHistoryRow[]>(`/api/sync/history${buildQuery(filters)}`),
  historyStatistics: () => api.get<SyncStatistics>('/api/sync/history/statistics'),
  executionSummary: (executionId: string) =>
    api.get<ExecutionSummary>(`/api/sync/history/${executionId}`),
  executionTables: (executionId: string) =>
    api.get<ExecutionTableRow[]>(`/api/sync/history/${executionId}/tables`),
  executionChunks: (executionId: string, tableName?: string) =>
    api.get<ExecutionChunkRow[]>(
      `/api/sync/history/${executionId}/chunks${tableName ? `?table_name=${encodeURIComponent(tableName)}` : ''}`,
    ),
  executionErrors: (executionId: string) =>
    api.get<ExecutionErrorRow[]>(`/api/sync/history/${executionId}/errors`),
  catalogTables: (search: string) =>
    api.get<CatalogTable[]>(
      `/api/sync/catalog/tables${search ? `?search=${encodeURIComponent(search)}` : ''}`,
    ),
  tables: () => api.get<SyncTable[]>('/api/sync/tables'),
  availableTables: (search: string) =>
    api.get<AvailableTable[]>(
      `/api/sync/tables/available${search ? `?search=${encodeURIComponent(search)}` : ''}`,
    ),
  populateRegistry: () =>
    api.post<RegistryPopulateResult>('/api/sync/table-registry/populate', {}),
  promoteTables: () => api.post<TablePromoteResult>('/api/sync/table-master/promote', {}),
  createTable: (input: SyncTableInput) => api.post<SyncTable>('/api/sync/tables', input),
  updateTable: (syncTableId: string, input: SyncTableInput) =>
    api.put<SyncTable>(`/api/sync/tables/${syncTableId}`, input),
  setTableStatus: (syncTableId: string, isActive: boolean) =>
    api.patch<SyncTable>(`/api/sync/tables/${syncTableId}/status`, { is_active: isActive }),
  tableColumns: (syncTableId: string) =>
    api.get<TableColumns>(`/api/sync/tables/${syncTableId}/columns`),
  saveMapping: (body: {
    sync_table_id: string
    table_name: string
    column_name: string
    data_type: string
    is_selected: boolean
    is_pk: boolean
    is_hash: boolean
    is_watermark: boolean
    column_order: number
  }) => api.put('/api/sync/mappings', body),
  createTask: (body: {
    tenant_id: string
    store_id: string
    execution_type?: string
    sync_mode?: string
    total_tables?: number
  }, hoId?: string) => api.post<SyncTaskResult>('/api/sync/tasks/create', body, { headers: hoHeaders(hoId) }),
  pendingTasks: (storeId: string) =>
    api.get<PendingTask[]>(`/api/sync/tasks/pending/${storeId}`),
  startTask: (taskId: string) =>
    api.post<SyncTaskResult>(`/api/sync/tasks/${taskId}/start`, {}),
  completeTask: (taskId: string) =>
    api.post<SyncTaskResult>(`/api/sync/tasks/${taskId}/complete`, {}),
  failTask: (taskId: string, message: string) =>
    api.post<SyncTaskResult>(`/api/sync/tasks/${taskId}/fail`, { message }),
  chunkStatus: (executionId: string) =>
    api.get<ChunkStatusRow[]>(`/api/sync/chunks/status/${executionId}`),
  live: () => api.get<LiveStore[]>('/api/sync/live'),
  tableStats: () => api.get<TableStat[]>('/api/sync/table-stats'),
  control: (storeIds: string[], action: 'PAUSE' | 'STOP') =>
    api.post<{ affected: number; action: string }>('/api/sync/control', {
      store_ids: storeIds,
      action,
    }),
}
