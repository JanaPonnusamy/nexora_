import { PageHeader } from '../../components/common/PageHeader'
import { SyncDashboard } from '../../components/sync/SyncDashboard'
import { WorkspaceShell } from '../../design-system/components/WorkspaceShell'
import '../../components/sync/sync-ui.css'

export default function SyncLivePage() {
  return (
    <WorkspaceShell
      fullWidth
      className="sx sx--compact sx-shell sx-shell--wide"
      header={
        <PageHeader
          title="Sync Dashboard"
          breadcrumb={['Operations', 'Sync', 'Live']}
          description="Tenants, stores, live sync progress and today's results — all in one place."
        />
      }
    >
      <SyncDashboard />
    </WorkspaceShell>
  )
}
