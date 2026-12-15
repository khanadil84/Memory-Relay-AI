import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { useSearchParams } from 'react-router-dom'
import {
  AlertTriangle,
  CheckCircle2,
  ChevronRight,
  CircleX,
  Flag,
  Handshake,
  ListChecks,
  Play,
  Plus,
  Radio,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Terminal,
  Workflow,
} from 'lucide-react'
import { runApi } from '../api'
import type { AutonomyRun, RunEvent, StepStatus } from '../api/types'
import { useAsync } from '../hooks/useAsync'
import {
  approveMission,
  canApprove,
  canStartMission,
  completionNote,
  describeFailure,
  describeStale,
  isBlockingRun,
  isExecuting,
  isStale,
  phaseLabel,
  pollMission,
  progressPercent,
  recoverMission,
  startExistingMission,
  startMission,
} from '../lib/missionRunner'
import type { PollToken } from '../lib/missionRunner'
import { PageHeader } from '../components/ui/PageHeader'
import { Panel, PanelBody, PanelHeader } from '../components/ui/Panel'
import { Button } from '../components/ui/Button'
import { Field, Input, Select, Textarea } from '../components/ui/Field'
import { Badge, RunStatusBadge, StepStatusBadge } from '../components/ui/Badge'
import {
  EmptyState,
  ErrorState,
  InlineError,
  SkeletonList,
  SuccessNote,
} from '../components/ui/States'

const STEP_STATUSES: StepStatus[] = ['pending', 'running', 'completed', 'failed', 'blocked']

const POLL_INTERVAL_MS = 700
const FEED_LIMIT = 40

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

interface RunMissionPanelProps {
  onStarted: (run: AutonomyRun) => void
  blockedReason: string | null
}

function RunMissionPanel({ onStarted, blockedReason }: RunMissionPanelProps) {
  const [task, setTask] = useState('')
  const [nextAgent, setNextAgent] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const blocked = blockedReason !== null

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault()
    if (loading || blocked) return
    setLoading(true)
    setError(null)
    try {
      const run = await startMission({
        task: task.trim(),
        next_agent: nextAgent.trim() || undefined,
      })
      setTask('')
      setNextAgent('')
      onStarted(run)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to start the mission.')
    } finally {
      setLoading(false)
    }
  }

  return (
    <Panel>
      <PanelHeader
        title="Run Mission"
        subtitle="One click: the backend plans, executes, verifies, reflects and hands off autonomously"
        icon={<Play size={16} />}
      />
      <PanelBody>
        <form onSubmit={handleSubmit} className="space-y-4">
          <Field
            label="Mission task"
            htmlFor="mission-task"
            hint="1–2,000 characters. Execution uses Geniffy memory and the local Ollama model only."
          >
            <Textarea
              id="mission-task"
              rows={3}
              value={task}
              onChange={(e) => setTask(e.target.value)}
              placeholder="Summarise the relay backlog and record what the next agent must know"
              maxLength={2000}
              required
            />
          </Field>
          <Field
            label="Next agent (optional)"
            htmlFor="mission-next-agent"
            hint="Who receives the handoff after verification."
          >
            <Input
              id="mission-next-agent"
              value={nextAgent}
              onChange={(e) => setNextAgent(e.target.value)}
              placeholder="Next Relay Agent"
              maxLength={100}
            />
          </Field>

          {blockedReason ? (
            <p className="rounded-lg border border-amber-400/25 bg-amber-400/[0.08] px-3 py-2 text-xs text-amber-200/85">
              {blockedReason}
            </p>
          ) : null}
          {error ? <InlineError message={error} /> : null}

          <Button
            type="submit"
            variant="primary"
            loading={loading}
            icon={<Play size={15} />}
            disabled={!task.trim() || blocked}
          >
            Run Mission
          </Button>
        </form>
      </PanelBody>
    </Panel>
  )
}

interface StaleRunBannerProps {
  runs: AutonomyRun[]
  onRecovered: (run: AutonomyRun) => void
}

/**
 * Shown only for runs the backend has confirmed stale. A stale run holds no
 * executor, so the operator can release it without faking a Completed state.
 */
function StaleRunBanner({ runs, onRecovered }: StaleRunBannerProps) {
  const [busyId, setBusyId] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  if (runs.length === 0) return null

  const handleRecover = async (runId: string) => {
    setBusyId(runId)
    setError(null)
    try {
      onRecovered(await recoverMission(runId))
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Recovery failed.')
    } finally {
      setBusyId(null)
    }
  }

  return (
    <div
      role="alert"
      className="rounded-xl border border-red-400/30 bg-red-500/[0.07] p-4"
    >
      <div className="flex items-start gap-3">
        <AlertTriangle size={16} className="mt-0.5 shrink-0 text-red-300" />
        <div className="min-w-0 flex-1 space-y-3">
          <div className="text-xs leading-relaxed text-red-200/90">
            <p className="font-medium">
              {runs.length === 1
                ? 'Stuck mission detected'
                : `${runs.length} stuck missions detected`}
            </p>
            <p className="mt-1 text-red-200/65">
              The backend has no executor attached to{' '}
              {runs.length === 1 ? 'this run' : 'these runs'}, so it can never
              finish on its own. Recovering releases the active-mission lock and
              keeps every record — the run is never marked Completed.
            </p>
          </div>

          <div className="space-y-2">
            {runs.map((run) => (
              <div
                key={run.run_id}
                className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-red-400/20 bg-black/20 px-3 py-2"
              >
                <div className="min-w-0 flex-1">
                  <p className="truncate text-xs font-medium text-white/85">
                    {run.task}
                  </p>
                  <p className="mt-0.5 text-[11px] text-red-200/60">
                    {describeStale(run)}
                  </p>
                </div>
                <Button
                  size="sm"
                  variant="secondary"
                  loading={busyId === run.run_id}
                  disabled={busyId !== null}
                  icon={<RefreshCw size={13} />}
                  onClick={() => void handleRecover(run.run_id)}
                >
                  Recover Stuck Mission
                </Button>
              </div>
            ))}
          </div>

          {error ? <InlineError message={error} /> : null}
        </div>
      </div>
    </div>
  )
}

function CreateRunPanel({ onCreated }: { onCreated: (run: AutonomyRun) => void }) {
  const [task, setTask] = useState('')
  const [agent, setAgent] = useState('')
  const [steps, setSteps] = useState('')
  const [requiresApproval, setRequiresApproval] = useState(false)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault()
    setLoading(true)
    setError(null)
    try {
      const stepList = steps
        .split('\n')
        .map((line) => line.trim())
        .filter(Boolean)
      const run = await runApi.create({
        task: task.trim(),
        agent: agent.trim() || undefined,
        steps: stepList.length > 0 ? stepList : null,
        requires_approval: requiresApproval,
      })
      setTask('')
      setAgent('')
      setSteps('')
      setRequiresApproval(false)
      onCreated(run)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to create run.')
    } finally {
      setLoading(false)
    }
  }

  return (
    <Panel>
      <PanelHeader
        title="Create autonomy run"
        subtitle="Creates a planned run without starting it — the backend owns the lifecycle"
        icon={<Plus size={16} />}
      />
      <PanelBody>
        <form onSubmit={handleSubmit} className="space-y-4">
          <Field label="Task" htmlFor="run-task" hint="1–2,000 characters.">
            <Textarea
              id="run-task"
              rows={3}
              value={task}
              onChange={(e) => setTask(e.target.value)}
              placeholder="Ship the approval center and verify the lifecycle"
              maxLength={2000}
              required
            />
          </Field>
          <Field label="Agent" htmlFor="run-agent" hint="Defaults to Memory Relay Orchestrator.">
            <Input
              id="run-agent"
              value={agent}
              onChange={(e) => setAgent(e.target.value)}
              placeholder="Memory Relay Orchestrator"
              maxLength={100}
            />
          </Field>
          <Field
            label="Custom plan steps (optional)"
            htmlFor="run-steps"
            hint="One step per line. Leave empty to use the default 6-step mission plan."
          >
            <Textarea
              id="run-steps"
              rows={4}
              value={steps}
              onChange={(e) => setSteps(e.target.value)}
              placeholder={'Retrieve relevant shared memory\nExecute task steps\nReflect on outcomes'}
            />
          </Field>

          <label className="flex cursor-pointer items-start gap-3 rounded-xl border border-white/10 bg-black/20 p-3.5">
            <input
              type="checkbox"
              checked={requiresApproval}
              onChange={(e) => setRequiresApproval(e.target.checked)}
              className="mt-0.5 h-4 w-4 shrink-0 accent-violet-500"
            />
            <span>
              <span className="block text-xs font-medium text-white/80">
                Require operator approval
              </span>
              <span className="mt-0.5 block text-[11px] leading-relaxed text-white/40">
                Adds a final human review gate: the run can only reach{' '}
                <code className="text-cyan-soft">completed</code> after an operator approves it.
              </span>
            </span>
          </label>

          {error ? <InlineError message={error} /> : null}

          <Button
            type="submit"
            variant="primary"
            loading={loading}
            icon={<Sparkles size={15} />}
            disabled={!task.trim()}
          >
            Create run
          </Button>
        </form>
      </PanelBody>
    </Panel>
  )
}

function RunListItem({
  run,
  selected,
  onSelect,
}: {
  run: AutonomyRun
  selected: boolean
  onSelect: () => void
}) {
  const done = run.plan.filter((step) => step.status === 'completed').length
  return (
    <button
      type="button"
      onClick={onSelect}
      className={`w-full rounded-xl border px-4 py-3 text-left transition-all duration-150 ${
        selected
          ? 'border-violet/50 bg-violet/10 shadow-[0_0_24px_-16px_rgba(139,92,246,1)]'
          : 'border-white/8 bg-black/20 hover:border-violet/30 hover:bg-violet/[0.04]'
      }`}
    >
      <div className="flex items-start justify-between gap-2">
        <p className="line-clamp-2 text-sm text-white/85">{run.task}</p>
        <ChevronRight size={14} className="mt-0.5 shrink-0 text-white/30" />
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <RunStatusBadge status={run.status} stale={isStale(run)} />
        <span className="text-[10px] text-white/35">
          {done}/{run.plan.length} steps · {timeAgo(run.created_at)}
        </span>
      </div>
    </button>
  )
}

interface ExecutionPanelProps {
  run: AutonomyRun
  starting: boolean
  approving: boolean
  pollError: string | null
  onRun: () => void
  onApprove: () => void
}

function MissionExecutionPanel({
  run,
  starting,
  approving,
  pollError,
  onRun,
  onApprove,
}: ExecutionPanelProps) {
  const percent = progressPercent(run)
  const failure = describeFailure(run)
  const completion = completionNote(run)
  const completedSteps = run.progress?.completed_steps ?? run.plan.filter((s) => s.status === 'completed').length
  const totalSteps = run.progress?.total_steps ?? run.plan.length
  const showActions = canStartMission(run) || canApprove(run)

  return (
    <div className="mt-4 space-y-4">
      <div className="rounded-xl border border-white/8 bg-black/20 p-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex min-w-0 items-center gap-3">
            <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border border-violet/30 bg-violet/10 text-violet-soft">
              {isStale(run) ? (
                <AlertTriangle size={16} />
              ) : isExecuting(run.status) ? (
                <Radio size={16} />
              ) : (
                <Terminal size={16} />
              )}
            </span>
            <div className="min-w-0">
              <p className="truncate text-sm font-semibold text-white/90">{phaseLabel(run)}</p>
              <p className="truncate text-[11px] text-white/40">
                {isStale(run)
                  ? 'Stuck — no executor is attached to this run.'
                  : isExecuting(run.status)
                    ? 'Backend is executing autonomously — step updates are locked.'
                    : 'Backend lifecycle state'}
              </p>
            </div>
          </div>
          <span className="font-mono text-sm text-white/70">{percent}%</span>
        </div>

        <div className="mt-3 h-2 overflow-hidden rounded-full bg-white/10">
          <div
            className="h-full rounded-full bg-gradient-to-r from-violet to-cyan transition-all duration-500"
            style={{ width: `${percent}%` }}
          />
        </div>

        <div className="mt-2 flex flex-wrap gap-3 text-[11px] text-white/35">
          <span>
            {completedSteps}/{totalSteps} plan steps
          </span>
          {run.started_at ? <span>started {timeAgo(run.started_at)}</span> : null}
          {run.finished_at ? <span>finished {timeAgo(run.finished_at)}</span> : null}
          {run.phase ? <span>phase: {run.phase}</span> : null}
        </div>

        {showActions ? (
          <div className="mt-4 flex flex-wrap items-center gap-3">
            {canStartMission(run) ? (
              <Button
                variant="primary"
                loading={starting}
                icon={<Play size={15} />}
                onClick={onRun}
              >
                Run Mission
              </Button>
            ) : null}
            {canApprove(run) ? (
              <>
                <Button
                  variant="primary"
                  loading={approving}
                  icon={<ShieldCheck size={15} />}
                  onClick={onApprove}
                >
                  Approve Mission
                </Button>
                <p className="text-[11px] text-white/40">
                  Final human review gate — approval marks this mission Completed.
                </p>
              </>
            ) : null}
          </div>
        ) : null}
      </div>

      {failure ? (
        <div
          role="alert"
          className="flex items-start gap-3 rounded-xl border border-red-400/30 bg-red-500/[0.07] p-4"
        >
          <CircleX size={16} className="mt-0.5 shrink-0 text-red-300" />
          <div className="text-xs leading-relaxed text-red-200/90">
            <p className="font-medium">
              {run.status === 'verification_failed' ? 'Verification failed' : 'Recovery required'}
            </p>
            <p className="mt-1 text-red-200/65">{failure}</p>
          </div>
        </div>
      ) : null}

      {completion ? (
        <div className="flex items-start gap-3 rounded-xl border border-emerald-400/30 bg-emerald-500/[0.07] p-4">
          <CheckCircle2 size={16} className="mt-0.5 shrink-0 text-emerald-300" />
          <p className="text-xs leading-relaxed text-emerald-200/90">{completion}</p>
        </div>
      ) : null}

      {pollError ? <InlineError message={`Live progress unavailable: ${pollError}`} /> : null}
    </div>
  )
}

function EventFeedPanel({ events, live }: { events: RunEvent[]; live: boolean }) {
  const visible = [...events].reverse().slice(0, FEED_LIMIT)
  return (
    <Panel>
      <PanelHeader
        title="Execution log"
        subtitle={
          live
            ? 'Streaming live from GET /api/autonomy/runs/{id}/events'
            : `${events.length} recorded event${events.length === 1 ? '' : 's'}`
        }
        icon={<ListChecks size={16} />}
        action={
          live ? (
            <Badge tone="cyan">
              <span className="h-1.5 w-1.5 rounded-full bg-cyan-300 pulse-dot" />
              live
            </Badge>
          ) : null
        }
      />
      <PanelBody>
        {visible.length === 0 ? (
          <EmptyState
            title="No execution events yet"
            description="Events appear here as soon as the backend starts executing the mission."
            icon={<Terminal size={18} />}
          />
        ) : (
          <ol className="space-y-2">
            {visible.map((event) => (
              <li
                key={event.seq}
                className="flex items-start gap-3 rounded-lg border border-white/8 bg-black/20 px-3 py-2"
              >
                <span
                  className={`mt-0.5 w-6 shrink-0 text-right font-mono text-[10px] ${
                    event.level === 'error'
                      ? 'text-red-300'
                      : event.level === 'success'
                        ? 'text-emerald-300'
                        : 'text-white/30'
                  }`}
                >
                  {event.step_id ?? '·'}
                </span>
                <span
                  className={`min-w-0 flex-1 text-xs leading-relaxed ${
                    event.level === 'error'
                      ? 'text-red-200/90'
                      : event.level === 'success'
                        ? 'text-emerald-200/85'
                        : 'text-white/65'
                  }`}
                >
                  {event.message}
                </span>
                <span className="shrink-0 text-[10px] text-white/25">{timeAgo(event.at)}</span>
              </li>
            ))}
          </ol>
        )}
      </PanelBody>
    </Panel>
  )
}

function TaskPlanPanel({ run }: { run: AutonomyRun }) {
  const steps = run.task_plan ?? []
  if (steps.length === 0) return null
  const done = steps.filter((step) => step.status === 'completed').length

  return (
    <Panel>
      <PanelHeader
        title="Agent task plan"
        subtitle={`Generated by Ollama · ${done}/${steps.length} executed`}
        icon={<Workflow size={16} />}
      />
      <PanelBody>
        <div className="space-y-3">
          {steps.map((step) => (
            <div
              key={step.task_id}
              className="rounded-xl border border-white/8 bg-black/20 px-4 py-3"
            >
              <div className="flex flex-wrap items-center gap-3">
                <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border border-white/10 bg-white/5 font-mono text-[11px] text-white/50">
                  {step.task_id}
                </span>
                <p className="min-w-0 flex-1 text-sm text-white/80">{step.action}</p>
                <StepStatusBadge status={step.status} />
              </div>
              <p className="mt-2 text-[11px] text-white/35">
                {step.agent} · tool: <code className="text-cyan-soft">{step.tool}</code>
              </p>
              {step.error ? (
                <p className="mt-2 rounded-lg border border-red-400/25 bg-red-500/[0.08] px-3 py-2 text-[11px] text-red-300">
                  {step.error}
                </p>
              ) : null}
              {step.result ? (
                <p className="mt-2 whitespace-pre-wrap break-words rounded-lg border border-white/8 bg-black/30 px-3 py-2 font-mono text-[11px] leading-relaxed text-white/55">
                  {step.result.output}
                </p>
              ) : null}
            </div>
          ))}
        </div>
      </PanelBody>
    </Panel>
  )
}

function VerificationPanel({ run }: { run: AutonomyRun }) {
  const verification = run.verification
  if (!verification) return null
  const criticalFailures = verification.checks.filter(
    (check) => check.severity === 'critical' && !check.passed,
  )

  return (
    <Panel>
      <PanelHeader
        title="Verification"
        subtitle={`Checked ${timeAgo(verification.checked_at)} · real backend checks, not assumptions`}
        icon={<ShieldCheck size={16} />}
      />
      <PanelBody>
        <div className="flex flex-wrap items-center gap-2">
          <Badge tone={verification.verified ? 'green' : 'red'}>
            {verification.verified ? 'verified' : 'not verified'}
          </Badge>
          <span className="text-[11px] text-white/35">
            {verification.checks.length - criticalFailures.length}/{verification.checks.length}{' '}
            checks passing
          </span>
        </div>

        <ul className="mt-3 space-y-2">
          {verification.checks.map((check) => (
            <li
              key={check.name}
              className="rounded-xl border border-white/8 bg-black/20 px-4 py-3"
            >
              <div className="flex flex-wrap items-center gap-2">
                {check.passed ? (
                  <CheckCircle2 size={13} className="shrink-0 text-emerald-300" />
                ) : (
                  <AlertTriangle
                    size={13}
                    className={`shrink-0 ${check.severity === 'critical' ? 'text-red-300' : 'text-amber-300'}`}
                  />
                )}
                <span className="text-xs font-medium text-white/80">{check.name}</span>
                <Badge tone={check.severity === 'critical' ? 'violet' : 'slate'}>
                  {check.severity}
                </Badge>
                <span
                  className={`ml-auto text-[11px] ${check.passed ? 'text-emerald-300' : check.severity === 'critical' ? 'text-red-300' : 'text-amber-300'}`}
                >
                  {check.passed ? 'pass' : 'fail'}
                </span>
              </div>
              <p className="mt-1.5 text-[11px] leading-relaxed text-white/45">{check.detail}</p>
            </li>
          ))}
        </ul>
      </PanelBody>
    </Panel>
  )
}

interface RunDetailProps {
  runId: string
  onUpdated: (run: AutonomyRun) => void
}

function RunDetail({ runId, onUpdated }: RunDetailProps) {
  const { data, loading, error, reload } = useAsync<AutonomyRun>(() =>
    runApi.get(runId),
  )

  const [live, setLive] = useState<AutonomyRun | null>(null)
  const [feed, setFeed] = useState<RunEvent[]>([])
  const [pollError, setPollError] = useState<string | null>(null)
  const [starting, setStarting] = useState(false)
  const [approving, setApproving] = useState(false)
  const [actionError, setActionError] = useState<string | null>(null)
  const [actionNote, setActionNote] = useState<string | null>(null)
  const [actionBusy, setActionBusy] = useState(false)

  const [stepError, setStepError] = useState<string | null>(null)
  const [stepBusy, setStepBusy] = useState<number | null>(null)

  const [reflection, setReflection] = useState('')
  const [verified, setVerified] = useState(true)
  const [nextAgent, setNextAgent] = useState('')
  const [handoffContext, setHandoffContext] = useState('')

  const run = live ?? data
  const stale = run !== null && isStale(run)
  const executing = run !== null && isExecuting(run.status)
  // Only poll while the backend really owns the mission; a confirmed-stale run
  // will never change again, so polling must stop instead of spinning.
  const shouldPoll = run !== null && isBlockingRun(run)

  useEffect(() => {
    if (!shouldPoll) return
    const token: PollToken = { aborted: false }

    void pollMission(
      runId,
      (progress) => {
        if (token.aborted) return
        setPollError(null)
        setLive(progress.run)
        setFeed(progress.events)
      },
      {
        token,
        intervalMs: POLL_INTERVAL_MS,
        onError: (err) => {
          if (token.aborted) return
          setPollError(err instanceof Error ? err.message : 'Polling failed.')
        },
      },
    ).catch((err: unknown) => {
      if (token.aborted) return
      setPollError(err instanceof Error ? err.message : 'Polling failed.')
    })

    return () => {
      token.aborted = true
    }
  }, [runId, shouldPoll])

  const applyUpdate = (updated: AutonomyRun) => {
    setLive(updated)
    setFeed(updated.events ?? [])
    onUpdated(updated)
  }

  const handleRunExisting = async () => {
    setStarting(true)
    setActionError(null)
    setActionNote(null)
    try {
      applyUpdate(await startExistingMission(runId))
      setActionNote('Autonomous execution started.')
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Failed to start the mission.')
    } finally {
      setStarting(false)
    }
  }

  const handleApprove = async () => {
    setApproving(true)
    setActionError(null)
    setActionNote(null)
    try {
      applyUpdate(await approveMission(runId))
      setActionNote('Mission approved — the backend marked it Completed.')
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Approval failed.')
    } finally {
      setApproving(false)
    }
  }

  const handleStepChange = async (stepId: number, status: StepStatus) => {
    setStepBusy(stepId)
    setStepError(null)
    try {
      applyUpdate(await runApi.updateStep(runId, stepId, status))
    } catch (err) {
      setStepError(err instanceof Error ? err.message : 'Step update failed.')
    } finally {
      setStepBusy(null)
    }
  }

  const runAction = async (action: () => Promise<AutonomyRun>, note: string) => {
    setActionBusy(true)
    setActionError(null)
    setActionNote(null)
    try {
      applyUpdate(await action())
      setActionNote(note)
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Action failed.')
    } finally {
      setActionBusy(false)
    }
  }

  const handleRefresh = () => {
    setLive(null)
    setFeed([])
    setPollError(null)
    setActionNote(null)
    setActionError(null)
    reload()
  }

  if (loading && !run) {
    return (
      <Panel>
        <PanelBody>
          <SkeletonList rows={5} />
        </PanelBody>
      </Panel>
    )
  }

  if (error && !run) {
    return <ErrorState message={error} onRetry={reload} />
  }

  if (!run) {
    return <EmptyState title="Select a run" description="Choose a run from the list." />
  }

  const awaitingApproval = run.status === 'awaiting_approval'
  const allStepsDone = run.plan.every((step) => step.status === 'completed')
  const canReflect = !awaitingApproval && !executing && allStepsDone && !run.reflection
  const canHandoff =
    run.status === 'verification_required' || run.status === 'completed'
  const manualStepsLocked =
    executing || awaitingApproval || run.status === 'completed' || run.approval === 'approved'
  const events = feed.length > 0 ? feed : (run.events ?? [])

  return (
    <div className="space-y-6">
      <Panel>
        <PanelHeader
          title={run.task}
          subtitle={`${run.agent} · created ${timeAgo(run.created_at)} · target ${run.autonomy_target}`}
          icon={<Workflow size={16} />}
          action={
            <div className="flex flex-wrap items-center gap-2">
              <RunStatusBadge status={run.status} stale={stale} />
              <Badge tone={run.approval === 'approved' ? 'green' : run.approval === 'pending' ? 'amber' : 'slate'}>
                approval: {run.approval}
              </Badge>
              <Button size="sm" variant="ghost" icon={<RefreshCw size={13} />} onClick={handleRefresh}>
                Refresh
              </Button>
            </div>
          }
        />
        <PanelBody>
          <p className="font-mono text-[10px] text-white/30">run_id: {run.run_id}</p>

          {stale ? (
            <div
              role="alert"
              className="mt-3 flex items-start gap-3 rounded-xl border border-red-400/30 bg-red-500/[0.07] p-4"
            >
              <AlertTriangle size={16} className="mt-0.5 shrink-0 text-red-300" />
              <div className="text-xs leading-relaxed text-red-200/90">
                <p className="font-medium">
                  This mission is stuck — no executor is attached.
                </p>
                <p className="mt-1 text-red-200/65">{describeStale(run)}</p>
                <p className="mt-1 text-red-200/55">
                  Use <strong>Recover Stuck Mission</strong> above to release the
                  active-mission lock. The record and approval gate stay intact.
                </p>
              </div>
            </div>
          ) : null}

          <MissionExecutionPanel
            run={run}
            starting={starting}
            approving={approving}
            pollError={pollError}
            onRun={() => void handleRunExisting()}
            onApprove={() => void handleApprove()}
          />

          {awaitingApproval ? (
            <div className="mt-4 flex items-start gap-3 rounded-xl border border-amber-400/30 bg-amber-400/[0.07] p-4">
              <ShieldCheck size={16} className="mt-0.5 shrink-0 text-amber-300" />
              <div className="text-xs leading-relaxed text-amber-200/90">
                <p className="font-medium">
                  Execution finished. This mission is waiting for operator approval.
                </p>
                <p className="mt-1 text-amber-200/60">
                  The backend rejects further step updates, reflections and handoffs with HTTP 422
                  until an operator clicks <strong>Approve Mission</strong> here or approves it in
                  the Approval Center.
                </p>
              </div>
            </div>
          ) : null}

          <div className="mt-5 space-y-3">
            <div className="flex items-center justify-between">
              <h3 className="text-xs font-semibold tracking-widest text-white/45 uppercase">
                Plan steps
              </h3>
              <span className="text-[11px] text-white/35">
                {run.plan.filter((s) => s.status === 'completed').length} / {run.plan.length}{' '}
                completed
              </span>
            </div>

            {run.plan.map((step) => (
              <div
                key={step.step_id}
                className="flex flex-wrap items-center gap-3 rounded-xl border border-white/8 bg-black/20 px-4 py-3"
              >
                <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border border-white/10 bg-white/5 font-mono text-[11px] text-white/50">
                  {step.step_id}
                </span>
                <p className="min-w-0 flex-1 text-sm text-white/80">{step.description}</p>
                <StepStatusBadge status={step.status} />
                <Select
                  aria-label={`Status for step ${step.step_id}`}
                  value={step.status}
                  disabled={manualStepsLocked || stepBusy === step.step_id}
                  onChange={(e) =>
                    void handleStepChange(step.step_id, e.target.value as StepStatus)
                  }
                  className="w-36 py-1.5 text-xs"
                >
                  {STEP_STATUSES.map((status) => (
                    <option key={status} value={status}>
                      {status}
                    </option>
                  ))}
                </Select>
              </div>
            ))}
            {manualStepsLocked ? (
              <p className="text-[11px] text-white/35">
                Manual step updates are locked by the backend while the mission executes, awaits
                approval or is completed.
              </p>
            ) : null}
          </div>

          {stepError ? (
            <div className="mt-4">
              <InlineError message={stepError} />
            </div>
          ) : null}
        </PanelBody>
      </Panel>

      <EventFeedPanel events={events} live={shouldPoll} />
      <TaskPlanPanel run={run} />
      <VerificationPanel run={run} />

      <div className="grid gap-6 xl:grid-cols-2">
        <Panel>
          <PanelHeader
            title="Reflect on mission"
            subtitle="Recorded automatically by the agent, or manually for planned runs"
            icon={<Flag size={16} />}
          />
          <PanelBody>
            {run.reflection ? (
              <div className="space-y-3">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge tone={run.reflection.verified ? 'green' : 'red'}>
                    {run.reflection.verified ? 'verified' : 'not verified'}
                  </Badge>
                  <span className="text-[11px] text-white/35">
                    recorded {timeAgo(run.reflection.recorded_at)}
                  </span>
                </div>
                <p className="rounded-xl border border-white/8 bg-black/20 p-4 text-sm leading-relaxed text-white/75">
                  {run.reflection.summary}
                </p>
                {run.reflection.memory_ref ? (
                  <p className="text-[11px] text-white/35">
                    Persisted to Geniffy persistent memory.
                  </p>
                ) : null}
              </div>
            ) : (
              <form
                className="space-y-4"
                onSubmit={(event) => {
                  event.preventDefault()
                  void runAction(
                    () => runApi.reflect(runId, reflection.trim(), verified),
                    'Reflection recorded.',
                  ).then(() => setReflection(''))
                }}
              >
                <Field label="Summary" htmlFor="reflect-summary">
                  <Textarea
                    id="reflect-summary"
                    rows={3}
                    value={reflection}
                    onChange={(e) => setReflection(e.target.value)}
                    placeholder="What was learned from this mission?"
                    maxLength={5000}
                    disabled={!canReflect}
                    required
                  />
                </Field>
                <label className="flex cursor-pointer items-center gap-2.5 text-xs text-white/70">
                  <input
                    type="checkbox"
                    checked={verified}
                    onChange={(e) => setVerified(e.target.checked)}
                    disabled={!canReflect}
                    className="h-4 w-4 accent-emerald-500"
                  />
                  Outcomes verified
                </label>
                {!canReflect ? (
                  <p className="text-[11px] text-white/35">
                    {awaitingApproval
                      ? 'Approve the mission first.'
                      : executing
                        ? 'Manual reflection is locked while the agent executes.'
                        : 'Complete every plan step before reflecting.'}
                  </p>
                ) : null}
                <Button
                  type="submit"
                  variant="primary"
                  loading={actionBusy}
                  icon={<Flag size={15} />}
                  disabled={!canReflect || !reflection.trim()}
                >
                  Record reflection
                </Button>
              </form>
            )}
          </PanelBody>
        </Panel>

        <Panel>
          <PanelHeader
            title="Hand off to next agent"
            subtitle="Prepared automatically by the agent after verification"
            icon={<Handshake size={16} />}
          />
          <PanelBody>
            {run.handoff ? (
              <div className="space-y-3">
                <Badge tone="violet">handed off to {run.handoff.next_agent}</Badge>
                <p className="rounded-xl border border-white/8 bg-black/20 p-4 font-mono text-xs leading-relaxed whitespace-pre-wrap text-white/75">
                  {run.handoff.context}
                </p>
                <p className="text-[11px] text-white/35">
                  created {timeAgo(run.handoff.created_at)}
                  {run.handoff.memory_ref ? ' · stored in Geniffy' : ''}
                </p>
              </div>
            ) : (
              <form
                className="space-y-4"
                onSubmit={(event) => {
                  event.preventDefault()
                  void runAction(
                    () => runApi.handoff(runId, nextAgent.trim(), handoffContext.trim()),
                    'Handoff created.',
                  ).then(() => {
                    setNextAgent('')
                    setHandoffContext('')
                  })
                }}
              >
                <Field label="Next agent" htmlFor="handoff-next-agent">
                  <Input
                    id="handoff-next-agent"
                    value={nextAgent}
                    onChange={(e) => setNextAgent(e.target.value)}
                    placeholder="Frontend Agent"
                    maxLength={100}
                    disabled={!canHandoff}
                    required
                  />
                </Field>
                <Field label="Context" htmlFor="handoff-context">
                  <Textarea
                    id="handoff-context"
                    rows={3}
                    value={handoffContext}
                    onChange={(e) => setHandoffContext(e.target.value)}
                    placeholder="What the next agent needs to continue."
                    maxLength={5000}
                    disabled={!canHandoff}
                    required
                  />
                </Field>
                {!canHandoff ? (
                  <p className="text-[11px] text-white/35">
                    Handoff unlocks when the run reaches verification_required or completed.
                  </p>
                ) : null}
                <Button
                  type="submit"
                  variant="primary"
                  loading={actionBusy}
                  icon={<Handshake size={15} />}
                  disabled={!canHandoff || !nextAgent.trim() || !handoffContext.trim()}
                >
                  Create handoff
                </Button>
              </form>
            )}
          </PanelBody>
        </Panel>
      </div>

      {actionError ? <InlineError message={actionError} /> : null}
      {actionNote ? <SuccessNote message={actionNote} /> : null}
    </div>
  )
}

export function AutonomyRunsPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const selectedId = searchParams.get('run')

  const { data, loading, error, reload } = useAsync<AutonomyRun[]>(async () => {
    const response = await runApi.list()
    return response.runs
  })

  const runs = [...(data ?? [])].sort(
    (a, b) => Date.parse(b.created_at) - Date.parse(a.created_at),
  )
  // Only a run the backend is really executing may lock the Run Mission
  // button. Terminal runs and confirmed-stale runs never block new missions.
  const blockingRun = runs.find(isBlockingRun) ?? null
  const staleRuns = runs.filter(isStale)
  const blockedReason = blockingRun
    ? 'A mission is already executing. Wait for it to reach a terminal state.'
    : null

  const selectRun = (runId: string) => {
    setSearchParams({ run: runId })
  }

  const handleMissionStarted = (run: AutonomyRun) => {
    reload()
    selectRun(run.run_id)
  }

  const handleMissionRecovered = () => {
    reload()
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Autonomy Runs"
        description="One click runs the whole mission: retrieve memory → plan → execute → verify → reflect → hand off → await approval."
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

      <StaleRunBanner runs={staleRuns} onRecovered={handleMissionRecovered} />

      <div className="grid gap-6 xl:grid-cols-[380px_1fr]">
        <div className="space-y-6">
          <RunMissionPanel
            onStarted={handleMissionStarted}
            blockedReason={blockedReason}
          />

          <CreateRunPanel
            onCreated={(run) => {
              reload()
              selectRun(run.run_id)
            }}
          />

          <Panel>
            <PanelHeader
              title="Runs"
              subtitle={loading ? 'Loading…' : `${runs.length} recorded`}
              icon={<Workflow size={16} />}
            />
            <PanelBody>
              {loading ? (
                <SkeletonList rows={3} />
              ) : error ? (
                <ErrorState message={error} onRetry={reload} />
              ) : runs.length === 0 ? (
                <EmptyState
                  title="No runs yet"
                  description="Run the first mission with the Run Mission button above."
                  icon={<Sparkles size={18} />}
                />
              ) : (
                <div className="max-h-[480px] space-y-2.5 overflow-y-auto pr-1">
                  {runs.map((run) => (
                    <RunListItem
                      key={run.run_id}
                      run={run}
                      selected={run.run_id === selectedId}
                      onSelect={() => selectRun(run.run_id)}
                    />
                  ))}
                </div>
              )}
            </PanelBody>
          </Panel>
        </div>

        <div>
          {selectedId ? (
            <RunDetail key={selectedId} runId={selectedId} onUpdated={() => reload()} />
          ) : (
            <Panel>
              <PanelBody>
                <EmptyState
                  title="No run selected"
                  description="Run a mission with one click, or pick a run from the list to watch live progress, verification, reflection and handoff."
                  icon={<ChevronRight size={18} />}
                />
              </PanelBody>
            </Panel>
          )}
        </div>
      </div>
    </div>
  )
}
