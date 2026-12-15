import type { ReactNode } from 'react'
import { AlertTriangle, Inbox, RefreshCw } from 'lucide-react'
import { Button } from './Button'

export function Spinner({ label = 'Loading' }: { label?: string }) {
  return (
    <div className="flex items-center justify-center gap-3 py-10 text-sm text-white/45">
      <span className="h-4 w-4 animate-spin rounded-full border-2 border-violet/70 border-t-transparent" />
      {label}…
    </div>
  )
}

export function Skeleton({ className = '' }: { className?: string }) {
  return <div className={`shimmer rounded-lg ${className}`} />
}

export function SkeletonList({ rows = 4 }: { rows?: number }) {
  return (
    <div className="space-y-3" aria-busy="true" aria-label="Loading">
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className="flex flex-col gap-2">
          <Skeleton className="h-4 w-2/5" />
          <Skeleton className="h-3 w-full" />
          <Skeleton className="h-3 w-4/5" />
        </div>
      ))}
    </div>
  )
}

export function EmptyState({
  title,
  description,
  icon,
  action,
}: {
  title: string
  description?: string
  icon?: ReactNode
  action?: ReactNode
}) {
  return (
    <div className="flex flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-white/10 bg-white/[0.02] px-6 py-10 text-center">
      <span className="mb-1 flex h-10 w-10 items-center justify-center rounded-full bg-white/5 text-white/35">
        {icon ?? <Inbox size={18} />}
      </span>
      <p className="text-sm font-medium text-white/70">{title}</p>
      {description ? (
        <p className="max-w-md text-xs leading-relaxed text-white/40">{description}</p>
      ) : null}
      {action ? <div className="mt-3">{action}</div> : null}
    </div>
  )
}

export function ErrorState({
  message,
  onRetry,
}: {
  message: string
  onRetry?: () => void
}) {
  return (
    <div
      role="alert"
      className="flex flex-col items-center justify-center gap-3 rounded-xl border border-red-400/25 bg-red-500/[0.06] px-6 py-8 text-center"
    >
      <span className="flex h-10 w-10 items-center justify-center rounded-full bg-red-500/15 text-red-300">
        <AlertTriangle size={18} />
      </span>
      <p className="max-w-md text-sm text-red-200/90">{message}</p>
      {onRetry ? (
        <Button size="sm" variant="secondary" icon={<RefreshCw size={13} />} onClick={onRetry}>
          Retry
        </Button>
      ) : null}
    </div>
  )
}

export function InlineError({ message }: { message: string }) {
  return (
    <p
      role="alert"
      className="rounded-lg border border-red-400/25 bg-red-500/[0.08] px-3 py-2 text-xs text-red-300"
    >
      {message}
    </p>
  )
}

export function SuccessNote({ message }: { message: string }) {
  return (
    <p
      role="status"
      className="rounded-lg border border-emerald-400/25 bg-emerald-500/[0.08] px-3 py-2 text-xs text-emerald-300"
    >
      {message}
    </p>
  )
}
