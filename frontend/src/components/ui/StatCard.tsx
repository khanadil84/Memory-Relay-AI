import type { ReactNode } from 'react'

interface StatCardProps {
  label: string
  value: ReactNode
  detail?: string
  icon: ReactNode
  accent?: 'violet' | 'cyan' | 'green' | 'amber' | 'red'
}

const accentStyles: Record<NonNullable<StatCardProps['accent']>, string> = {
  violet: 'from-violet/25 to-violet/5 text-violet-soft border-violet/30',
  cyan: 'from-cyan/25 to-cyan/5 text-cyan-soft border-cyan/30',
  green: 'from-emerald-400/25 to-emerald-400/5 text-emerald-300 border-emerald-400/30',
  amber: 'from-amber-400/25 to-amber-400/5 text-amber-300 border-amber-400/30',
  red: 'from-red-400/25 to-red-400/5 text-red-300 border-red-400/30',
}

export function StatCard({ label, value, detail, icon, accent = 'violet' }: StatCardProps) {
  return (
    <div className="glass glass-hover panel-edge rounded-2xl p-4">
      <div className="flex items-start justify-between gap-3">
        <div>
          <p className="text-[11px] font-medium tracking-widest text-white/40 uppercase">
            {label}
          </p>
          <p className="mt-2 text-2xl font-semibold text-white/95">{value}</p>
          {detail ? <p className="mt-1 text-[11px] text-white/40">{detail}</p> : null}
        </div>
        <span
          className={`flex h-10 w-10 items-center justify-center rounded-xl border bg-gradient-to-br ${accentStyles[accent]}`}
        >
          {icon}
        </span>
      </div>
    </div>
  )
}
