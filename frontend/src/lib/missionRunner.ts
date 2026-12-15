import { runApi } from '../api'
import type {
  AutonomyRun,
  MissionRunCreateRequest,
  RunEvent,
  RunStatus,
} from '../api/types'

/** Statuses where the backend engine is actively executing a mission. */
export const EXECUTING_STATUSES: readonly RunStatus[] = ['running']

/** Statuses that mean the mission stopped because something went wrong. */
export const FAILURE_STATUSES: readonly RunStatus[] = [
  'recovery_required',
  'verification_failed',
]

export interface PollToken {
  aborted: boolean
}

export interface MissionProgress {
  run: AutonomyRun
  events: RunEvent[]
}

export interface PollOptions {
  intervalMs?: number
  since?: number
  token?: PollToken
  onError?: (error: unknown) => void
  maxConsecutiveErrors?: number
}

const PHASE_LABELS: Record<string, string> = {
  planned: 'Ready to run',
  starting: 'Starting',
  memory_retrieval: 'Retrieving persistent memory',
  planning: 'Creating execution plan',
  execution: 'Executing task steps',
  verification: 'Verifying results',
  reflection: 'Recording reflection',
  handoff: 'Preparing handoff',
  awaiting_approval: 'Awaiting operator approval',
  recovery_required: 'Recovery required',
  verification_failed: 'Verification failed',
  verification_required: 'Verification required',
  handed_off: 'Handed off',
  completed: 'Completed',
}

const MAX_FEED_EVENTS = 500

export function isExecuting(status: RunStatus): boolean {
  return status === 'running'
}

/**
 * The backend marks a run stale when it is still `running` but no engine task
 * owns it, so it can never make progress again.
 */
export function isStale(run: AutonomyRun): boolean {
  return run.stale === true
}

/**
 * Only a run the backend is really executing may hold the active-mission lock.
 * Terminal runs and confirmed-stale runs never block a new mission.
 */
export function isBlockingRun(run: AutonomyRun): boolean {
  return isExecuting(run.status) && !isStale(run)
}

/** No further autonomous progress will happen without operator input. */
export function isTerminal(status: RunStatus): boolean {
  return status !== 'planned' && status !== 'running'
}

/** Polling can stop: the run is terminal, or it is confirmed stale. */
export function shouldStopPolling(run: AutonomyRun): boolean {
  return isTerminal(run.status) || isStale(run)
}

export function isFailure(status: RunStatus): boolean {
  return status === 'recovery_required' || status === 'verification_failed'
}

/** The backend only starts autonomous execution from `planned`. */
export function canStartMission(run: AutonomyRun): boolean {
  return run.status === 'planned'
}

/** Approval is the final human gate and only unlocks on `awaiting_approval`. */
export function canApprove(run: AutonomyRun): boolean {
  return run.status === 'awaiting_approval'
}

export function progressPercent(run: AutonomyRun): number {
  if (run.progress && typeof run.progress.percent === 'number') {
    return run.progress.percent
  }
  const total = run.plan.length
  if (!total) return 0
  const done = run.plan.filter((step) => step.status === 'completed').length
  return Math.round((done / total) * 100)
}

export function phaseLabel(run: AutonomyRun): string {
  if (isStale(run)) return 'Stuck — awaiting recovery'
  const phase = run.phase ?? run.status
  return PHASE_LABELS[phase] ?? phase
}

export function mergeEvents(
  existing: RunEvent[],
  incoming: RunEvent[],
): RunEvent[] {
  if (incoming.length === 0) return existing
  const bySequence = new Map<number, RunEvent>()
  for (const event of existing) bySequence.set(event.seq, event)
  for (const event of incoming) bySequence.set(event.seq, event)
  return [...bySequence.values()]
    .sort((a, b) => a.seq - b.seq)
    .slice(-MAX_FEED_EVENTS)
}

export function describeFailure(run: AutonomyRun): string | null {
  if (run.status === 'recovery_required') {
    const failedStep = run.plan.find((step) => step.status === 'failed')
    const failedTask = run.task_plan?.find((step) => step.status === 'failed')
    const parts: string[] = []
    if (failedStep) {
      parts.push(`Step ${failedStep.step_id}: ${failedStep.description}`)
    }
    if (failedTask) {
      parts.push(
        `Task step ${failedTask.task_id}: ${failedTask.error ?? failedTask.action}`,
      )
    }
    return parts.length > 0
      ? `Autonomous execution stopped — ${parts.join(' · ')}`
      : 'Autonomous execution stopped before the mission finished.'
  }

  if (run.status === 'verification_failed') {
    const failed = (run.verification?.checks ?? []).filter(
      (check) => check.severity === 'critical' && !check.passed,
    )
    return failed.length > 0
      ? `Verification failed — ${failed.map((check) => check.name).join(', ')}`
      : 'The agent could not verify the mission results.'
  }

  return null
}

export function completionNote(run: AutonomyRun): string | null {
  if (run.status !== 'completed') return null
  return run.approval === 'approved'
    ? 'Mission completed after operator approval.'
    : 'Mission completed.'
}

/** Human-readable explanation for a confirmed-stale run. */
export function describeStale(run: AutonomyRun): string {
  if (!isStale(run)) return ''
  if (run.stale_reason) return run.stale_reason
  const seconds = run.stale_after_seconds ?? 120
  return `No engine task is attached to this run and it has not progressed for over ${seconds}s.`
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

/** One-click autonomous mission: POST /api/missions/run. */
export async function startMission(
  request: MissionRunCreateRequest,
): Promise<AutonomyRun> {
  return runApi.runMission(request)
}

/** Starts an existing standard-plan run: POST /api/autonomy/runs/{id}/run. */
export async function startExistingMission(runId: string): Promise<AutonomyRun> {
  return runApi.start(runId)
}

/** Final human review gate: POST /api/autonomy/runs/{id}/approve. */
export async function approveMission(runId: string): Promise<AutonomyRun> {
  return runApi.approve(runId)
}

/** Releases a confirmed-stale run: POST /api/autonomy/runs/{id}/recover. */
export async function recoverMission(runId: string): Promise<AutonomyRun> {
  return runApi.recover(runId)
}

/** Reads the incremental event feed from GET /api/autonomy/runs/{id}/events. */
export async function fetchMissionEvents(
  runId: string,
  since = 0,
): Promise<MissionProgress['events']> {
  const page = await runApi.events(runId, since)
  return page.events
}

/**
 * Polls the run for state and the events endpoint for a live feed until the
 * mission reaches a terminal status. Resolves with the last progress payload,
 * or `null` when the token was aborted before any successful read.
 */
export async function pollMission(
  runId: string,
  onUpdate: (progress: MissionProgress) => void,
  options: PollOptions = {},
): Promise<MissionProgress | null> {
  const {
    intervalMs = 750,
    since = 0,
    token = { aborted: false },
    onError,
    maxConsecutiveErrors = 3,
  } = options

  let cursor = since
  let feed: RunEvent[] = []
  let consecutiveErrors = 0
  let latest: MissionProgress | null = null

  for (;;) {
    if (token.aborted) return latest

    try {
      const [run, page] = await Promise.all([
        runApi.get(runId),
        runApi.events(runId, cursor),
      ])
      cursor = page.next_seq
      feed = mergeEvents(feed, page.events)
      consecutiveErrors = 0
      latest = { run, events: feed }
      onUpdate(latest)
      if (shouldStopPolling(run)) return latest
    } catch (error) {
      consecutiveErrors += 1
      onError?.(error)
      if (consecutiveErrors >= maxConsecutiveErrors) throw error
    }

    await sleep(intervalMs)
  }
}
