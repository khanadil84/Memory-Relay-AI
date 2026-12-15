import { Link } from 'react-router-dom'
import {
  Activity,
  ArrowRight,
  CheckCircle2,
  Clock3,
  Cpu,
  ListChecks,
  RefreshCw,
  ShieldAlert,
  Sparkles,
  Workflow,
} from 'lucide-react'
import { runApi, systemApi } from '../api'
import type { AiHealth, AutonomyRun, GeniffyConfig, HealthInfo } from '../api/types'
import { useAsync } from '../hooks/useAsync'
import { PageHeader } from '../components/ui/PageHeader'
import { Panel, PanelBody, PanelHeader } from '../components/ui/Panel'
import { StatCard } from '../components/ui/StatCard'
import { Badge, RunStatusBadge } from '../components/ui/Badge'
import { Button } from '../components/ui/Button'
import {
  EmptyState,
  ErrorState,
  SkeletonList,
} from '../components/ui/States'

interface DashboardData {
  health: HealthInfo
  ai: AiHealth
  geniffy: GeniffyConfig
  runs: AutonomyRun[]
}

const ACTIVE_STATUSES = new Set([
  'running',
  'planned',
  'awaiting_approval',
  'recovery_required',
  'verification_required',
])

function isActive(run: AutonomyRun): boolean {
  return ACTIVE_STATUSES.has(run.status)
}

function stepProgress(run: AutonomyRun): { done: number; total: number } {
  const total = run.plan.length
  const done = run.plan.filter((step) => step.status === 'completed').length
  return { done, total }
}

function timeAgo(iso: string): string {
  const then = Date.parse(iso)
  if (Number.isNaN(then)) return iso
  const seconds = Math.round((Date.now() - then) / 1000)
  if (seconds < 60) return `${seconds}s ago`
  const minutes = Math.round(seconds / 60)
  if (minutes < 60) return `${minutes}m ago`
  const hours = Math.round(minutes / 60)
  if (hours < 24) return `${hours}h ago`
  return `${Math.round(hours / 24)}d ago`
}

function HealthChip({
  ok,
  label,
  detail,
}: {
  ok: boolean
  label: string
  detail: string
}) {
  return (
    <div className="flex items-center gap-3 rounded-xl border border-white/8 bg-black/20 px-3.5 py-3">
      <span
        className={`h-2.5 w-2.5 shrink-0 rounded-full ${ok ? 'bg-emerald-400 pulse-dot' : 'bg-red-400 pulse-dot'}`}
      />
      <div className="min-w-0">
        <p className="truncate text-xs font-medium text-white/80">{label}</p>
        <p className="truncate text-[11px] text-white/40">{detail}</p>
      </div>
      <Badge tone={ok ? 'green' : 'red'} className="ml-auto shrink-0">
        {ok ? 'OK' : 'Down'}
      </Badge>
    </div>
  )
}

function RunRow({ run }: { run: AutonomyRun }) {
  const { done, total } = stepProgress(run)
  return (
    <Link
      to={`/runs?run=${encodeURIComponent(run.run_id)}`}
      className="group flex items-center gap-4 rounded-xl border border-white/8 bg-black/20 px-4 py-3 transition-colors duration-150 hover:border-violet/40 hover:bg-violet/[0.06]"
    >
      <div className="min-w-0 flex-1">
        <p className="truncate text-sm text-white/85 group-hover:text-white">{run.task}</p>
        <p className="mt-0.5 truncate text-[11px] text-white/35">
          {run.agent} · {timeAgo(run.created_at)}
        </p>
      </div>
      <div className="hidden w-28 shrink-0 sm:block">
        <div className="h-1.5 overflow-hidden rounded-full bg-white/10">
          <div
            className="h-full rounded-full bg-gradient-to-r from-violet to-cyan transition-all duration-500"
            style={{ width: `${total ? (done / total) * 100 : 0}%` }}
          />
        </div>
        <p className="mt-1 text-right text-[10px] text-white/35">
          {done}/{total} steps
        </p>
      </div>
      <RunStatusBadge status={run.status} />
    </Link>
  )
}

export function MissionControl() {
  const { data, loading, error, reload } = useAsync<DashboardData>(async () => {
    const [health, ai, geniffy, runsResponse] = await Promise.all([
      systemApi.health(),
      systemApi.aiHealth(),
      systemApi.geniffyConfig(),
      runApi.list(),
    ])
    return { health, ai, geniffy, runs: runsResponse.runs }
  })

  const runs = data?.runs ?? []
  const recent = [...runs]
    .sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at))
    .slice(0, 5)
  const active = runs.filter(isActive)
  const awaiting = runs.filter((run) => run.status === 'awaiting_approval')
  const completed = runs.filter(
    (run) => run.status === 'completed' || run.status === 'handed_off',
  )

  return (
    <div className="space-y-6">
      <PageHeader
        title="Mission Control"
        description="Live overview of the relay: system health, active autonomy runs and mission statistics — all read from the FastAPI backend."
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

      {error ? <ErrorState message={error} onRetry={reload} /> : null}

      {!error ? (
        <>
          <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
            <StatCard
              label="Total missions"
              value={loading ? '—' : runs.length}
              detail="autonomy runs recorded"
              icon={<ListChecks size={18} />}
              accent="violet"
            />
            <StatCard
              label="Active runs"
              value={loading ? '—' : active.length}
              detail="in progress or gated"
              icon={<Workflow size={18} />}
              accent="cyan"
            />
            <StatCard
              label="Awaiting approval"
              value={loading ? '—' : awaiting.length}
              detail="backend approval gate"
              icon={<ShieldAlert size={18} />}
              accent="amber"
            />
            <StatCard
              label="Completed"
              value={loading ? '—' : completed.length}
              detail="verified or handed off"
              icon={<CheckCircle2 size={18} />}
              accent="green"
            />
          </div>

          <div className="grid gap-6 lg:grid-cols-3">
            <Panel className="lg:col-span-1">
              <PanelHeader
                title="System health"
                subtitle="Live probes against the backend"
                icon={<Activity size={16} />}
                action={
                  <Link
                    to="/health"
                    className="flex items-center gap-1 text-[11px] text-violet-soft hover:text-cyan-soft"
                  >
                    Details <ArrowRight size={12} />
                  </Link>
                }
              />
              <PanelBody className="space-y-3">
                {loading ? (
                  <SkeletonList rows={3} />
                ) : (
                  <>
                    <HealthChip
                      ok={data?.health.status === 'healthy'}
                      label="FastAPI backend"
                      detail={data?.health.service ?? 'unknown'}
                    />
                    <HealthChip
                      ok={data?.ai.connected === true}
                      label={`AI · ${data?.ai.provider ?? 'Ollama'}`}
                      detail={
                        data?.ai.connected
                          ? data?.ai.model_available
                            ? `${data.ai.model} available`
                            : `${data.ai.model} missing`
                          : 'not connected'
                      }
                    />
                    <HealthChip
                      ok={data?.geniffy.authenticated === true}
                      label={`Memory · ${data?.geniffy.provider ?? 'Geniffy'}`}
                      detail={
                        data?.geniffy.authenticated
                          ? `space: ${data.geniffy.space}`
                          : 'API key not configured'
                      }
                    />
                  </>
                )}
              </PanelBody>
            </Panel>

            <Panel className="lg:col-span-2">
              <PanelHeader
                title="Recent missions"
                subtitle="Latest autonomy runs, newest first"
                icon={<Clock3 size={16} />}
                action={
                  <Link
                    to="/runs"
                    className="flex items-center gap-1 text-[11px] text-violet-soft hover:text-cyan-soft"
                  >
                    All runs <ArrowRight size={12} />
                  </Link>
                }
              />
              <PanelBody>
                {loading ? (
                  <SkeletonList rows={4} />
                ) : recent.length === 0 ? (
                  <EmptyState
                    title="No missions yet"
                    description="Create an autonomy run to start the mission lifecycle."
                    icon={<Sparkles size={18} />}
                    action={
                      <Link to="/runs">
                        <Button size="sm" variant="primary">
                          Create a run
                        </Button>
                      </Link>
                    }
                  />
                ) : (
                  <div className="space-y-2.5">
                    {recent.map((run) => (
                      <RunRow key={run.run_id} run={run} />
                    ))}
                  </div>
                )}
              </PanelBody>
            </Panel>
          </div>

          <Panel>
            <PanelHeader
              title="Active autonomy runs"
              subtitle="Runs that still need operator or agent attention"
              icon={<Cpu size={16} />}
            />
            <PanelBody>
              {loading ? (
                <SkeletonList rows={3} />
              ) : active.length === 0 ? (
                <EmptyState
                  title="No active runs"
                  description="Every recorded run has reached a terminal state (completed or handed off)."
                  icon={<CheckCircle2 size={18} />}
                />
              ) : (
                <div className="space-y-2.5">
                  {active.map((run) => (
                    <RunRow key={run.run_id} run={run} />
                  ))}
                </div>
              )}
            </PanelBody>
          </Panel>
        </>
      ) : null}
    </div>
  )
}
