import { useState } from 'react'
import { Link } from 'react-router-dom'
import { CheckCircle2, RefreshCw, ShieldAlert, ShieldCheck, Workflow } from 'lucide-react'
import { runApi } from '../api'
import type { AutonomyRun } from '../api/types'
import { useAsync } from '../hooks/useAsync'
import { PageHeader } from '../components/ui/PageHeader'
import { Panel, PanelBody, PanelHeader } from '../components/ui/Panel'
import { Button } from '../components/ui/Button'
import { Badge, RunStatusBadge } from '../components/ui/Badge'
import {
  EmptyState,
  ErrorState,
  InlineError,
  SkeletonList,
  SuccessNote,
} from '../components/ui/States'

function timeAgo(iso: string): string {
  const then = Date.parse(iso)
  if (Number.isNaN(then)) return iso
  const minutes = Math.round((Date.now() - then) / 60000)
  if (minutes < 1) return 'just now'
  if (minutes < 60) return `${minutes}m ago`
  const hours = Math.round(minutes / 60)
  if (hours < 24) return `${hours}h ago`
  return `${Math.round(hours / 24)}d ago`
}

function ApprovalCard({
  run,
  onApproved,
}: {
  run: AutonomyRun
  onApproved: () => void
}) {
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const approve = async () => {
    setLoading(true)
    setError(null)
    try {
      await runApi.approve(run.run_id)
      onApproved()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Approval failed.')
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="glass rounded-2xl p-5 transition-colors duration-150 hover:border-amber-400/40">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <RunStatusBadge status={run.status} />
            <Badge tone={run.requires_approval ? 'amber' : 'slate'}>
              approval: {run.approval}
            </Badge>
            <span className="text-[11px] text-white/35">{timeAgo(run.created_at)}</span>
          </div>
          <h3 className="mt-2.5 text-sm font-medium text-white/90">{run.task}</h3>
          <p className="mt-1 text-[11px] text-white/40">
            {run.agent} · {run.plan.length} plan steps
          </p>
        </div>
        <div className="flex shrink-0 gap-2">
          <Link to={`/runs?run=${encodeURIComponent(run.run_id)}`}>
            <Button size="sm" variant="ghost">
              View run
            </Button>
          </Link>
          <Button
            size="sm"
            variant="primary"
            loading={loading}
            icon={<ShieldCheck size={13} />}
            onClick={() => void approve()}
          >
            Approve
          </Button>
        </div>
      </div>

      <ol className="mt-4 space-y-1.5 border-t border-white/8 pt-3">
        {run.plan.map((step) => (
          <li key={step.step_id} className="flex items-center gap-2.5 text-xs">
            <span className="font-mono text-white/30">{step.step_id}</span>
            <span className="text-white/60">{step.description}</span>
          </li>
        ))}
      </ol>

      {error ? (
        <div className="mt-3">
          <InlineError message={error} />
        </div>
      ) : null}
    </div>
  )
}

export function ApprovalCenter() {
  const { data, loading, error, reload } = useAsync<AutonomyRun[]>(async () => {
    const response = await runApi.list()
    return response.runs
  })

  const [note, setNote] = useState<string | null>(null)

  const runs = data ?? []
  const awaiting = runs.filter((run) => run.status === 'awaiting_approval')
  const approved = runs.filter(
    (run) => run.approval === 'approved' && run.status !== 'awaiting_approval',
  )

  const handleApproved = () => {
    setNote('Mission approved — the backend marked it Completed.')
    reload()
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Approval Center"
        description="Missions that finished executing and now wait for the final human review gate. Approval happens through the backend — the frontend never bypasses the gate."
        actions={
          <Button
            size="sm"
            variant="secondary"
            icon={<RefreshCw size={13} />}
            onClick={reload}
            disabled={loading}
          >
            Refresh
          </Button>
        }
      />

      <div className="flex items-start gap-3 rounded-2xl border border-amber-400/25 bg-amber-400/[0.06] p-4">
        <ShieldAlert size={16} className="mt-0.5 shrink-0 text-amber-300" />
        <div className="text-xs leading-relaxed text-amber-100/75">
          <p className="font-medium text-amber-200">Backend-enforced final review gate</p>
          <p className="mt-1">
            While a run is <code className="text-amber-100">awaiting_approval</code>, the API
            rejects step updates, reflections and handoffs with HTTP 422. Approving here calls{' '}
            <code className="text-amber-100">POST /api/autonomy/runs/{'{id}'}/approve</code> and
            flips the run to <code className="text-amber-100">completed</code> — the only way to
            finish an autonomously executed mission.
          </p>
        </div>
      </div>

      {note ? <SuccessNote message={note} /> : null}
      {error ? <ErrorState message={error} onRetry={reload} /> : null}

      {loading ? (
        <Panel>
          <PanelBody>
            <SkeletonList rows={3} />
          </PanelBody>
        </Panel>
      ) : null}

      {!loading && !error ? (
        awaiting.length === 0 ? (
          <Panel>
            <PanelBody>
                <EmptyState
                  title="No runs awaiting approval"
                  description="Missions that finish autonomous execution arrive here for the final human review before they are marked completed."
                  icon={<CheckCircle2 size={18} />}
                action={
                  <Link to="/runs">
                    <Button size="sm" variant="secondary">
                      Go to Autonomy Runs
                    </Button>
                  </Link>
                }
              />
            </PanelBody>
          </Panel>
        ) : (
          <div className="grid gap-5 lg:grid-cols-2">
            {awaiting.map((run) => (
              <ApprovalCard key={run.run_id} run={run} onApproved={handleApproved} />
            ))}
          </div>
        )
      ) : null}

      {!loading && approved.length > 0 ? (
        <Panel>
          <PanelHeader
            title="Recently approved"
            subtitle="Final review completed — missions are now completed"
            icon={<CheckCircle2 size={16} />}
          />
          <PanelBody>
            <div className="space-y-2.5">
              {approved.map((run) => (
                <Link
                  key={run.run_id}
                  to={`/runs?run=${encodeURIComponent(run.run_id)}`}
                  className="flex items-center gap-3 rounded-xl border border-white/8 bg-black/20 px-4 py-3 transition-colors duration-150 hover:border-emerald-400/40"
                >
                  <Workflow size={15} className="shrink-0 text-emerald-300" />
                  <span className="min-w-0 flex-1 truncate text-sm text-white/80">
                    {run.task}
                  </span>
                  <RunStatusBadge status={run.status} />
                </Link>
              ))}
            </div>
          </PanelBody>
        </Panel>
      ) : null}
    </div>
  )
}
