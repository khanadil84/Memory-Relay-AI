import type { ReactNode } from 'react'
import type { RunStatus, StepStatus } from '../../api/types'

type Tone = 'violet' | 'cyan' | 'green' | 'amber' | 'red' | 'slate'

const toneClasses: Record<Tone, string> = {
  violet: 'border-violet/40 bg-violet/12 text-violet-soft',
  cyan: 'border-cyan/40 bg-cyan/10 text-cyan-soft',
  green: 'border-emerald-400/40 bg-emerald-400/10 text-emerald-300',
  amber: 'border-amber-400/40 bg-amber-400/10 text-amber-300',
  red: 'border-red-400/40 bg-red-400/10 text-red-300',
  slate: 'border-white/12 bg-white/5 text-white/55',
}

export function Badge({
  children,
  tone = 'slate',
  className = '',
}: {
  children: ReactNode
  tone?: Tone
  className?: string
}) {
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-medium tracking-wide ${toneClasses[tone]} ${className}`}
    >
      {children}
    </span>
  )
}

const runStatusTone: Record<RunStatus, Tone> = {
  planned: 'cyan',
  running: 'cyan',
  awaiting_approval: 'amber',
  recovery_required: 'red',
  verification_required: 'violet',
  verification_failed: 'red',
  completed: 'green',
  handed_off: 'slate',
}

const runStatusLabel: Record<RunStatus, string> = {
  planned: 'Planned',
  running: 'Executing',
  awaiting_approval: 'Awaiting approval',
  recovery_required: 'Recovery required',
  verification_required: 'Verification required',
  verification_failed: 'Verification failed',
  completed: 'Completed',
  handed_off: 'Handed off',
}

export function RunStatusBadge({
  status,
  stale = false,
}: {
  status: RunStatus
  stale?: boolean
}) {
  if (stale) {
    return (
      <Badge tone="red">
        <span className="h-1.5 w-1.5 rounded-full bg-red-300" />
        Stuck
      </Badge>
    )
  }

  return (
    <Badge tone={runStatusTone[status] ?? 'slate'}>
      <span
        className={`h-1.5 w-1.5 rounded-full ${
          status === 'awaiting_approval'
            ? 'bg-amber-300 pulse-dot'
            : status === 'running'
              ? 'bg-cyan-300 pulse-dot'
              : status === 'completed'
                ? 'bg-emerald-300'
                : status === 'recovery_required' || status === 'verification_failed'
                  ? 'bg-red-300'
                  : 'bg-current'
        }`}
      />
      {runStatusLabel[status] ?? status}
    </Badge>
  )
}

const stepStatusTone: Record<StepStatus, Tone> = {
  pending: 'slate',
  running: 'cyan',
  completed: 'green',
  failed: 'red',
  blocked: 'amber',
}

const stepStatusLabel: Record<StepStatus, string> = {
  pending: 'Pending',
  running: 'Running',
  completed: 'Completed',
  failed: 'Failed',
  blocked: 'Blocked',
}

export function StepStatusBadge({ status }: { status: StepStatus }) {
  return <Badge tone={stepStatusTone[status] ?? 'slate'}>{stepStatusLabel[status] ?? status}</Badge>
}
