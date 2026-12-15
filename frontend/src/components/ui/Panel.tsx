import type { ReactNode } from 'react'

interface PanelProps {
  children: ReactNode
  className?: string
  glow?: boolean
}

export function Panel({ children, className = '', glow = false }: PanelProps) {
  return (
    <div
      className={`glass panel-edge rounded-2xl ${glow ? 'glass-hover' : ''} ${className}`}
    >
      {children}
    </div>
  )
}

interface PanelHeaderProps {
  title: string
  subtitle?: string
  icon?: ReactNode
  action?: ReactNode
}

export function PanelHeader({ title, subtitle, icon, action }: PanelHeaderProps) {
  return (
    <div className="flex flex-wrap items-start justify-between gap-3 border-b border-white/8 px-5 py-4">
      <div className="flex items-center gap-3">
        {icon ? (
          <span className="flex h-9 w-9 items-center justify-center rounded-xl border border-violet/30 bg-violet/10 text-violet-soft">
            {icon}
          </span>
        ) : null}
        <div>
          <h2 className="text-sm font-semibold tracking-wide text-white/90">{title}</h2>
          {subtitle ? (
            <p className="mt-0.5 text-xs text-white/45">{subtitle}</p>
          ) : null}
        </div>
      </div>
      {action}
    </div>
  )
}

export function PanelBody({ children, className = '' }: { children: ReactNode; className?: string }) {
  return <div className={`p-5 ${className}`}>{children}</div>
}
