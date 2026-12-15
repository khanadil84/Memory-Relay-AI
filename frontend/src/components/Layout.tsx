import { useEffect, useState } from 'react'
import { NavLink, Outlet, useLocation } from 'react-router-dom'
import {
  Activity,
  ArrowLeftRight,
  Brain,
  CheckCircle2,
  Gauge,
  HeartPulse,
  Menu,
  Sparkles,
  Workflow,
  X,
} from 'lucide-react'
import { systemApi } from '../api'
import { API_BASE_URL } from '../api/client'

const navItems = [
  { to: '/', label: 'Mission Control', icon: Gauge, end: true },
  { to: '/memory', label: 'Persistent Memory', icon: Brain },
  { to: '/handoffs', label: 'Agent Handoffs', icon: ArrowLeftRight },
  { to: '/runs', label: 'Autonomy Runs', icon: Workflow },
  { to: '/approvals', label: 'Approval Center', icon: CheckCircle2 },
  { to: '/planning', label: 'AI Planning', icon: Sparkles },
  { to: '/health', label: 'System Health', icon: HeartPulse },
]

type BackendState = 'checking' | 'online' | 'offline'

function useBackendStatus(): BackendState {
  const [state, setState] = useState<BackendState>('checking')

  useEffect(() => {
    let cancelled = false

    const check = async () => {
      try {
        const health = await systemApi.health()
        if (!cancelled) setState(health.status === 'healthy' ? 'online' : 'offline')
      } catch {
        if (!cancelled) setState('offline')
      }
    }

    check()
    const timer = window.setInterval(check, 30000)
    return () => {
      cancelled = true
      window.clearInterval(timer)
    }
  }, [])

  return state
}

function StatusPill({ state }: { state: BackendState }) {
  const config = {
    checking: { label: 'Connecting…', dot: 'bg-white/40', pulse: '' },
    online: { label: 'Backend online', dot: 'bg-emerald-400', pulse: 'pulse-dot' },
    offline: { label: 'Backend offline', dot: 'bg-red-400', pulse: 'pulse-dot' },
  }[state]

  return (
    <span className="inline-flex items-center gap-2 rounded-full border border-white/10 bg-black/30 px-3 py-1.5 text-[11px] font-medium text-white/60">
      <span className={`h-2 w-2 rounded-full ${config.dot} ${config.pulse}`} />
      {config.label}
    </span>
  )
}

function SidebarContent({ onNavigate }: { onNavigate?: () => void }) {
  return (
    <div className="flex h-full flex-col">
      <div className="border-b border-white/8 px-5 py-5">
        <div className="flex items-center gap-2.5">
          <span className="flex h-9 w-9 items-center justify-center rounded-xl border border-cyan/40 bg-gradient-to-br from-violet/30 to-cyan/20 text-cyan-soft">
            <Activity size={17} />
          </span>
          <div>
            <p className="text-sm font-semibold tracking-[0.14em] text-white/90">
              MEMORY RELAY
            </p>
            <p className="text-[10px] font-medium tracking-[0.3em] text-violet-soft">AI</p>
          </div>
        </div>
        <p className="mt-3 text-[11px] leading-relaxed text-white/35">
          One agent learns. Every agent remembers. The mission never stops.
        </p>
      </div>

      <nav className="flex-1 space-y-1 overflow-y-auto px-3 py-4">
        {navItems.map(({ to, label, icon: Icon, end }) => (
          <NavLink
            key={to}
            to={to}
            end={end}
            onClick={onNavigate}
            className={({ isActive }) =>
              `group flex items-center gap-3 rounded-xl px-3 py-2.5 text-sm transition-all duration-150 ${
                isActive
                  ? 'border border-violet/40 bg-violet/12 text-white shadow-[0_0_24px_-14px_rgba(139,92,246,0.9)]'
                  : 'border border-transparent text-white/50 hover:bg-white/5 hover:text-white/85'
              }`
            }
          >
            <Icon size={16} className="shrink-0" />
            <span className="truncate">{label}</span>
          </NavLink>
        ))}
      </nav>

      <div className="border-t border-white/8 px-5 py-4">
        <p className="font-mono text-[10px] break-all text-white/30">{API_BASE_URL}</p>
      </div>
    </div>
  )
}

export function Layout() {
  const backend = useBackendStatus()
  const [mobileOpen, setMobileOpen] = useState(false)
  const location = useLocation()
  const [prevPath, setPrevPath] = useState(location.pathname)

  if (prevPath !== location.pathname) {
    setPrevPath(location.pathname)
    setMobileOpen(false)
  }

  return (
    <div className="flex min-h-screen">
      <aside className="glass sticky top-0 hidden h-screen w-64 shrink-0 border-r border-white/8 lg:block">
        <SidebarContent />
      </aside>

      {mobileOpen ? (
        <div className="fixed inset-0 z-40 lg:hidden">
          <div
            className="absolute inset-0 bg-black/70 backdrop-blur-sm"
            onClick={() => setMobileOpen(false)}
            aria-hidden="true"
          />
          <div className="glass absolute inset-y-0 left-0 w-64 border-r border-white/10">
            <button
              type="button"
              aria-label="Close menu"
              className="absolute top-4 right-3 rounded-lg p-1.5 text-white/50 hover:bg-white/10 hover:text-white"
              onClick={() => setMobileOpen(false)}
            >
              <X size={16} />
            </button>
            <SidebarContent onNavigate={() => setMobileOpen(false)} />
          </div>
        </div>
      ) : null}

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="glass sticky top-0 z-30 border-b border-white/8">
          <div className="flex items-center justify-between gap-4 px-4 py-3 sm:px-6">
            <div className="flex min-w-0 items-center gap-3">
              <button
                type="button"
                aria-label="Open menu"
                className="rounded-lg border border-white/10 bg-white/5 p-2 text-white/60 hover:text-white lg:hidden"
                onClick={() => setMobileOpen(true)}
              >
                <Menu size={16} />
              </button>
              <div className="min-w-0">
                <h1 className="text-gradient truncate text-sm font-semibold tracking-wide sm:text-base">
                  MEMORY RELAY AI
                </h1>
                <p className="hidden truncate text-[11px] text-white/40 sm:block">
                  Autonomous mission control · shared persistent memory
                </p>
              </div>
            </div>
            <StatusPill state={backend} />
          </div>
        </header>

        <main className="fade-in mx-auto w-full max-w-[1400px] flex-1 px-4 py-6 sm:px-6 lg:px-8">
          <Outlet />
        </main>

        <footer className="border-t border-white/8 px-6 py-4 text-center text-[11px] text-white/30">
          MEMORY RELAY AI — approval gates enforced by the backend. The frontend never
          bypasses them.
        </footer>
      </div>
    </div>
  )
}
