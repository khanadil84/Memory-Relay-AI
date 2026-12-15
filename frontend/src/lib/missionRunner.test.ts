import { afterEach, describe, expect, it, vi } from 'vitest'
import type { AutonomyRun, RunEvent } from '../api/types'
import {
  approveMission,
  canApprove,
  canStartMission,
  completionNote,
  describeFailure,
  describeStale,
  isBlockingRun,
  isExecuting,
  isFailure,
  isStale,
  isTerminal,
  mergeEvents,
  phaseLabel,
  pollMission,
  progressPercent,
  recoverMission,
  shouldStopPolling,
  startExistingMission,
  startMission,
} from './missionRunner'
import type { MissionProgress } from './missionRunner'

interface FetchResult {
  status?: number
  body: unknown
}

type FetchHandler = (url: string, init?: RequestInit) => FetchResult

function installFetch(handler: FetchHandler) {
  const mock = vi.fn(async (input: unknown, init?: RequestInit) => {
    const url = typeof input === 'string' ? input : String(input)
    const { status = 200, body } = handler(url, init)
    return {
      ok: status >= 200 && status < 300,
      status,
      statusText: status >= 200 && status < 300 ? 'OK' : 'Error',
      json: async () => body,
    } as unknown as Response
  })
  vi.stubGlobal('fetch', mock)
  return mock
}

function makeStep(stepId: number, status = 'pending') {
  return { step_id: stepId, description: `Step ${stepId}`, status } as AutonomyRun['plan'][number]
}

function makeRun(overrides: Partial<AutonomyRun> = {}): AutonomyRun {
  return {
    run_id: 'run-1',
    task: 'Demo mission',
    agent: 'Memory Relay Orchestrator',
    status: 'planned',
    autonomy_target: 'level_5',
    created_at: '2026-12-14T00:00:00+00:00',
    plan: [makeStep(1), makeStep(2)],
    requires_approval: true,
    approval: 'pending',
    reflection: null,
    handoff: null,
    ...overrides,
  }
}

function makeEvent(seq: number, message = `event ${seq}`): RunEvent {
  return {
    seq,
    at: '2026-12-14T00:00:00+00:00',
    level: 'info',
    step_id: null,
    message,
  }
}

function eventsPage(events: RunEvent[], nextSeq: number, status: string) {
  return {
    run_id: 'run-1',
    status,
    phase: null,
    progress: null,
    events,
    next_seq: nextSeq,
  }
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('startMission', () => {
  it('creates and starts the mission through POST /api/missions/run', async () => {
    const started = makeRun({ status: 'running', phase: 'starting' })
    const fetchMock = installFetch((url, init) => {
      expect(url).toContain('/api/missions/run')
      expect(init?.method).toBe('POST')
      expect(JSON.parse(String(init?.body))).toEqual({
        task: 'Ship the relay',
        next_agent: 'Frontend Agent',
      })
      return { body: started }
    })

    const run = await startMission({
      task: 'Ship the relay',
      next_agent: 'Frontend Agent',
    })

    expect(run.status).toBe('running')
    expect(run.run_id).toBe('run-1')
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('surfaces the backend validation detail when the plan is not standard', async () => {
    installFetch(() => ({
      status: 422,
      body: { detail: 'Autonomous execution requires the standard mission plan.' },
    }))

    await expect(startExistingMission('run-1')).rejects.toThrow(
      'standard mission plan',
    )
  })

  it('reports an unreachable backend instead of pretending to start', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        throw new Error('connection refused')
      }),
    )

    await expect(startMission({ task: 'anything' })).rejects.toThrow(
      'Cannot reach backend',
    )
  })

  it('posts an existing planned run to /api/autonomy/runs/{id}/run', async () => {
    const fetchMock = installFetch((url, init) => {
      expect(url).toContain('/api/autonomy/runs/run-7/run')
      expect(init?.method).toBe('POST')
      return { body: makeRun({ run_id: 'run-7', status: 'running' }) }
    })

    const run = await startExistingMission('run-7')

    expect(run.run_id).toBe('run-7')
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })
})

describe('approveMission', () => {
  it('calls the real backend approval endpoint and returns the completed run', async () => {
    const completed = makeRun({
      status: 'completed',
      approval: 'approved',
    })
    const fetchMock = installFetch((url, init) => {
      expect(url).toContain('/api/autonomy/runs/run-1/approve')
      expect(init?.method).toBe('POST')
      return { body: completed }
    })

    const run = await approveMission('run-1')

    expect(run.status).toBe('completed')
    expect(run.approval).toBe('approved')
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('surfaces the backend gate message when approval is not allowed', async () => {
    installFetch(() => ({
      status: 422,
      body: { detail: 'Run is not awaiting approval.' },
    }))

    await expect(approveMission('run-1')).rejects.toThrow('not awaiting approval')
  })
})

describe('pollMission', () => {
  it('streams progress updates until the mission is awaiting approval', async () => {
    const running = makeRun({
      status: 'running',
      phase: 'execution',
      progress: {
        phase: 'execution',
        current_step: 3,
        completed_steps: 2,
        total_steps: 6,
        percent: 33,
        updated_at: '2026-12-14T00:00:01+00:00',
      },
    })
    const awaiting = makeRun({
      status: 'awaiting_approval',
      phase: 'awaiting_approval',
      progress: {
        phase: 'awaiting_approval',
        current_step: null,
        completed_steps: 6,
        total_steps: 6,
        percent: 100,
        updated_at: '2026-12-14T00:00:02+00:00',
      },
    })

    let runTick = 0
    const sinceValues: number[] = []
    installFetch((url) => {
      if (url.includes('/events')) {
        const since = Number(url.split('since=')[1] ?? '0')
        sinceValues.push(since)
        const nextSeq = since + 1
        return {
          body: eventsPage([makeEvent(nextSeq)], nextSeq, 'running'),
        }
      }
      return { body: runTick++ === 0 ? running : awaiting }
    })

    const updates: MissionProgress[] = []
    const final = await pollMission('run-1', (progress) => updates.push(progress), {
      intervalMs: 1,
    })

    expect(updates).toHaveLength(2)
    expect(updates[0]!.run.status).toBe('running')
    expect(updates[0]!.run.progress?.percent).toBe(33)
    expect(updates[1]!.run.status).toBe('awaiting_approval')
    expect(final?.run.status).toBe('awaiting_approval')
    expect(sinceValues).toEqual([0, 1])
    expect(final?.events.map((event) => event.seq)).toEqual([1, 2])
  })

  it('stops on recovery_required and keeps the failure evidence', async () => {
    const failed = makeRun({
      status: 'recovery_required',
      plan: [{ ...makeStep(1), status: 'failed' }, makeStep(2)],
      task_plan: [
        {
          task_id: 1,
          id: 'step_1',
          agent: 'Ops',
          action: 'Deploy the application to the production server',
          tool: 'ai_reason',
          status: 'failed',
          result: null,
          error:
            'Action requires an external capability (files, git, servers, network, browser, mail) that is not integrated in this backend.',
        },
      ],
    })

    installFetch((url) => {
      if (url.includes('/events')) {
        return { body: eventsPage([], 0, 'recovery_required') }
      }
      return { body: failed }
    })

    const updates: MissionProgress[] = []
    const final = await pollMission('run-1', (progress) => updates.push(progress), {
      intervalMs: 1,
    })

    expect(updates).toHaveLength(1)
    expect(final?.run.status).toBe('recovery_required')
    expect(describeFailure(final!.run)).toContain('Step 1')
    expect(describeFailure(final!.run)).toContain('not integrated')
  })

  it('stops on verification_failed and names the failed critical checks', async () => {
    const unverified = makeRun({
      status: 'verification_failed',
      plan: [
        { ...makeStep(1), status: 'completed' },
        { ...makeStep(2), status: 'completed' },
        { ...makeStep(3), status: 'failed' },
      ],
      verification: {
        verified: false,
        checked_at: '2026-12-14T00:00:03+00:00',
        checks: [
          {
            name: 'all_task_steps_have_evidence',
            severity: 'critical',
            passed: false,
            detail: 'Task steps without evidence: [1].',
          },
          {
            name: 'memory_round_trip_match',
            severity: 'advisory',
            passed: false,
            detail: 'Written memory was not matched by Geniffy search.',
          },
        ],
      },
    })

    installFetch((url) => {
      if (url.includes('/events')) {
        return { body: eventsPage([], 0, 'verification_failed') }
      }
      return { body: unverified }
    })

    const final = await pollMission('run-1', () => {}, { intervalMs: 1 })

    expect(final?.run.status).toBe('verification_failed')
    expect(describeFailure(final!.run)).toContain('all_task_steps_have_evidence')
    expect(isFailure(final!.run.status)).toBe(true)
  })

  it('stops polling when the token is aborted before the first read', async () => {
    const fetchMock = installFetch(() => ({ body: makeRun() }))

    const result = await pollMission('run-1', () => {}, {
      token: { aborted: true },
      intervalMs: 1,
    })

    expect(result).toBeNull()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('tolerates transient errors and rethrows once the limit is reached', async () => {
    const errors: unknown[] = []
    const fetchMock = installFetch(() => {
      throw new Error('transient')
    })

    await expect(
      pollMission(
        'run-1',
        () => {},
        {
          intervalMs: 1,
          maxConsecutiveErrors: 2,
          onError: (error) => errors.push(error),
        },
      ),
    ).rejects.toThrow('Cannot reach backend')

    expect(errors).toHaveLength(2)
    // Two failed ticks, each reading the run and the events endpoint.
    expect(fetchMock).toHaveBeenCalledTimes(4)
  })
})

describe('mission status helpers', () => {
  it('recognises executing, terminal and failure states', () => {
    expect(isExecuting('running')).toBe(true)
    expect(isExecuting('planned')).toBe(false)
    expect(isTerminal('running')).toBe(false)
    expect(isTerminal('planned')).toBe(false)
    expect(isTerminal('awaiting_approval')).toBe(true)
    expect(isTerminal('completed')).toBe(true)
    expect(isTerminal('recovery_required')).toBe(true)
    expect(isTerminal('verification_failed')).toBe(true)
    expect(isFailure('recovery_required')).toBe(true)
    expect(isFailure('verification_failed')).toBe(true)
    expect(isFailure('completed')).toBe(false)
  })

  it('only allows starting a planned run and approving an awaiting one', () => {
    expect(canStartMission(makeRun({ status: 'planned' }))).toBe(true)
    expect(canStartMission(makeRun({ status: 'running' }))).toBe(false)
    expect(canStartMission(makeRun({ status: 'completed' }))).toBe(false)

    expect(canApprove(makeRun({ status: 'awaiting_approval' }))).toBe(true)
    expect(canApprove(makeRun({ status: 'running' }))).toBe(false)
    expect(canApprove(makeRun({ status: 'completed' }))).toBe(false)
  })

  it('reads backend progress and falls back to the plan when absent', () => {
    const withProgress = makeRun({
      progress: {
        phase: 'execution',
        current_step: 3,
        completed_steps: 3,
        total_steps: 6,
        percent: 50,
        updated_at: '2026-12-14T00:00:00+00:00',
      },
    })
    expect(progressPercent(withProgress)).toBe(50)

    const legacy = makeRun({
      plan: [makeStep(1, 'completed'), makeStep(2, 'completed'), makeStep(3)],
    })
    expect(progressPercent(legacy)).toBe(67)
  })

  it('maps backend phases to human labels', () => {
    expect(phaseLabel(makeRun({ phase: 'memory_retrieval' }))).toBe(
      'Retrieving persistent memory',
    )
    expect(phaseLabel(makeRun({ phase: 'execution' }))).toBe(
      'Executing task steps',
    )
    expect(phaseLabel(makeRun({ status: 'planned' }))).toBe('Ready to run')
    expect(phaseLabel(makeRun({ phase: 'unknown_phase' }))).toBe('unknown_phase')
  })

  it('describes approval completion only for approved missions', () => {
    expect(
      completionNote(makeRun({ status: 'completed', approval: 'approved' })),
    ).toContain('operator approval')
    expect(completionNote(makeRun({ status: 'awaiting_approval' }))).toBeNull()
    expect(describeFailure(makeRun({ status: 'completed' }))).toBeNull()
  })
})

describe('mergeEvents', () => {
  it('deduplicates by sequence and keeps ascending order', () => {
    const merged = mergeEvents(
      [makeEvent(1), makeEvent(3)],
      [makeEvent(2), makeEvent(3, 'updated')],
    )

    expect(merged.map((event) => event.seq)).toEqual([1, 2, 3])
    expect(merged[2]!.message).toBe('updated')
  })

  it('returns the existing feed when nothing new arrives', () => {
    const existing = [makeEvent(1)]
    expect(mergeEvents(existing, [])).toBe(existing)
  })

  it('caps the feed so the DOM stays bounded', () => {
    const incoming = Array.from({ length: 600 }, (_, index) => makeEvent(index + 1))
    const merged = mergeEvents([], incoming)

    expect(merged).toHaveLength(500)
    expect(merged[499]!.seq).toBe(600)
  })
})

describe('stale run lock and recovery', () => {
  const staleRunning = makeRun({
    status: 'running',
    stale: true,
    stale_reason:
      'No engine task holds this run and it has not progressed for 6501s (stale after 120s).',
    stale_after_seconds: 120,
    executing: false,
  })

  it('never lets a confirmed-stale run block new missions', () => {
    expect(isStale(staleRunning)).toBe(true)
    expect(isBlockingRun(staleRunning)).toBe(false)

    expect(isStale(makeRun({ status: 'running' }))).toBe(false)
    expect(isBlockingRun(makeRun({ status: 'running' }))).toBe(true)

    expect(isBlockingRun(makeRun({ status: 'planned' }))).toBe(false)
    expect(isBlockingRun(makeRun({ status: 'completed' }))).toBe(false)
    expect(isBlockingRun(makeRun({ status: 'recovery_required' }))).toBe(false)
    expect(isBlockingRun(makeRun({ status: 'awaiting_approval' }))).toBe(false)
  })

  it('stops polling a stale run because it can never progress again', () => {
    expect(shouldStopPolling(staleRunning)).toBe(true)
    expect(shouldStopPolling(makeRun({ status: 'running' }))).toBe(false)
    expect(shouldStopPolling(makeRun({ status: 'awaiting_approval' }))).toBe(true)
    expect(shouldStopPolling(makeRun({ status: 'planned' }))).toBe(false)
  })

  it('labels a stale run as stuck and explains why', () => {
    expect(phaseLabel(staleRunning)).toBe('Stuck — awaiting recovery')
    expect(describeStale(staleRunning)).toContain('stale after 120s')
    expect(
      describeStale(makeRun({ status: 'running', stale: true })),
    ).toContain('No engine task is attached')
    expect(describeStale(makeRun({ status: 'running' }))).toBe('')
  })

  it('polls a stale run exactly once instead of spinning forever', async () => {
    installFetch((url) => {
      if (url.includes('/events')) {
        return { body: eventsPage([], 0, 'running') }
      }
      return { body: staleRunning }
    })

    const updates: MissionProgress[] = []
    const final = await pollMission('run-1', (progress) => updates.push(progress), {
      intervalMs: 1,
    })

    expect(updates).toHaveLength(1)
    expect(final?.run.stale).toBe(true)
    expect(final?.run.status).toBe('running')
  })

  it('recovers a stuck run through POST /recover', async () => {
    const recovered = makeRun({ status: 'recovery_required', stale: false })
    const fetchMock = installFetch((url, init) => {
      expect(url).toContain('/api/autonomy/runs/run-1/recover')
      expect(init?.method).toBe('POST')
      return { body: recovered }
    })

    const run = await recoverMission('run-1')

    expect(run.status).toBe('recovery_required')
    expect(run.status).not.toBe('completed')
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('surfaces the backend refusal when a run is not recoverable', async () => {
    installFetch(() => ({
      status: 422,
      body: {
        detail:
          'Mission is still making progress; recovery is only allowed for confirmed stale runs.',
      },
    }))

    await expect(recoverMission('run-1')).rejects.toThrow(
      'confirmed stale runs',
    )
  })
})
