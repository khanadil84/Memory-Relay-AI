import { RefreshCw, Activity, Cpu, Database, Radio } from 'lucide-react'
import { systemApi } from '../api'
import type { AiHealth, GeniffyConfig, HealthInfo, RootInfo } from '../api/types'
import { useAsync } from '../hooks/useAsync'
import { PageHeader } from '../components/ui/PageHeader'
import { Panel, PanelBody, PanelHeader } from '../components/ui/Panel'
import { Button } from '../components/ui/Button'
import { Badge } from '../components/ui/Badge'
import { ErrorState, SkeletonList } from '../components/ui/States'
import { API_BASE_URL } from '../api/client'

interface HealthBundle {
  root: RootInfo
  health: HealthInfo
  ai: AiHealth
  geniffy: GeniffyConfig
}

function StatusRow({
  label,
  ok,
  okText,
  badText,
}: {
  label: string
  ok: boolean | null
  okText: string
  badText: string
}) {
  return (
    <div className="flex items-center justify-between gap-3 border-b border-white/6 py-2.5 last:border-0">
      <span className="text-xs text-white/50">{label}</span>
      <Badge tone={ok === null ? 'slate' : ok ? 'green' : 'red'}>
        {ok === null ? 'unknown' : ok ? okText : badText}
      </Badge>
    </div>
  )
}

function DetailRow({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-start justify-between gap-3 py-2">
      <span className="shrink-0 text-xs text-white/50">{label}</span>
      <span className="truncate font-mono text-xs text-white/75" title={value}>
        {value}
      </span>
    </div>
  )
}

export function SystemHealthPage() {
  const { data, loading, error, reload } = useAsync<HealthBundle>(async () => {
    const [root, health, ai, geniffy] = await Promise.all([
      systemApi.root(),
      systemApi.health(),
      systemApi.aiHealth(),
      systemApi.geniffyConfig(),
    ])
    return { root, health, ai, geniffy }
  })

  return (
    <div className="space-y-6">
      <PageHeader
        title="System Health"
        description={`Live probes of every backend dependency at ${API_BASE_URL}.`}
        actions={
          <Button
            size="sm"
            variant="secondary"
            icon={<RefreshCw size={13} />}
            onClick={reload}
            disabled={loading}
          >
            Re-probe
          </Button>
        }
      />

      {error ? <ErrorState message={error} onRetry={reload} /> : null}

      {loading ? (
        <div className="grid gap-6 lg:grid-cols-3">
          {[0, 1, 2].map((i) => (
            <Panel key={i}>
              <PanelBody>
                <SkeletonList rows={4} />
              </PanelBody>
            </Panel>
          ))}
        </div>
      ) : null}

      {!loading && data ? (
        <>
          <div className="grid gap-6 lg:grid-cols-3">
            <Panel>
              <PanelHeader
                title="Backend"
                subtitle={API_BASE_URL}
                icon={<Radio size={16} />}
                action={
                  <Badge tone={data.health.status === 'healthy' ? 'green' : 'red'}>
                    {data.health.status}
                  </Badge>
                }
              />
              <PanelBody>
                <StatusRow
                  label="Service health"
                  ok={data.health.status === 'healthy'}
                  okText="healthy"
                  badText={data.health.status || 'unhealthy'}
                />
                <StatusRow
                  label="Service name"
                  ok={data.health.service === 'memory-relay-backend'}
                  okText={data.health.service}
                  badText={data.health.service || 'unknown'}
                />
                <StatusRow
                  label="API root"
                  ok={data.root.status === 'online'}
                  okText={data.root.status}
                  badText={data.root.status}
                />
                <div className="mt-3 rounded-xl border border-white/8 bg-black/20 p-3.5">
                  <p className="text-sm text-white/80">{data.root.project}</p>
                  <p className="mt-1 text-[11px] leading-relaxed text-white/40">
                    {data.root.message}
                  </p>
                </div>
              </PanelBody>
            </Panel>

            <Panel>
              <PanelHeader
                title="AI service"
                subtitle="Local Ollama planner"
                icon={<Cpu size={16} />}
                action={
                  <Badge tone={data.ai.connected ? 'green' : 'red'}>
                    {data.ai.connected ? 'connected' : 'offline'}
                  </Badge>
                }
              />
              <PanelBody>
                <StatusRow
                  label="Provider"
                  ok={data.ai.connected}
                  okText={data.ai.provider}
                  badText={data.ai.provider}
                />
                <StatusRow
                  label="Connection"
                  ok={data.ai.connected}
                  okText="reachable"
                  badText="unreachable"
                />
                <StatusRow
                  label={`Model ${data.ai.model}`}
                  ok={data.ai.model_available}
                  okText="installed"
                  badText="not installed"
                />
                <p className="mt-3 text-[11px] leading-relaxed text-white/40">
                  Used only by <code className="text-cyan-soft">POST /api/ai/plan</code>.
                  Planning fails with HTTP 503 while Ollama is down — the frontend surfaces
                  that error instead of inventing a plan.
                </p>
              </PanelBody>
            </Panel>

            <Panel>
              <PanelHeader
                title="Geniffy memory"
                subtitle="Shared persistent memory bridge"
                icon={<Database size={16} />}
                action={
                  <Badge tone={data.geniffy.authenticated ? 'green' : 'amber'}>
                    {data.geniffy.authenticated ? 'authenticated' : 'no API key'}
                  </Badge>
                }
              />
              <PanelBody>
                <StatusRow
                  label="Provider"
                  ok={data.geniffy.configured}
                  okText={data.geniffy.provider}
                  badText={data.geniffy.provider}
                />
                <StatusRow
                  label="Configuration"
                  ok={data.geniffy.configured}
                  okText="complete"
                  badText="incomplete"
                />
                <StatusRow
                  label="Authentication"
                  ok={data.geniffy.authenticated}
                  okText="API key present"
                  badText="API key missing"
                />
                <div className="mt-3 space-y-1.5">
                  <DetailRow label="Space" value={data.geniffy.space} />
                  <DetailRow label="MCP URL" value={data.geniffy.mcp_url} />
                </div>
                {!data.geniffy.authenticated ? (
                  <p className="mt-2 rounded-lg border border-amber-400/25 bg-amber-400/[0.07] px-3 py-2 text-[11px] leading-relaxed text-amber-200/80">
                    Memory, search and handoff endpoints return HTTP 401 until
                    GENIFFY_API_KEY is set in the backend .env file.
                  </p>
                ) : null}
              </PanelBody>
            </Panel>
          </div>

          <Panel>
            <PanelHeader
              title="Endpoint probe summary"
              subtitle="What the dashboard can reach right now"
              icon={<Activity size={16} />}
            />
            <PanelBody>
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                {[
                  { path: 'GET /', ok: data.root.status === 'online' },
                  { path: 'GET /health', ok: data.health.status === 'healthy' },
                  { path: 'GET /api/geniffy/config', ok: data.geniffy.configured },
                  { path: 'GET /api/ai/health', ok: data.ai.connected },
                ].map((probe) => (
                  <div
                    key={probe.path}
                    className="flex items-center gap-3 rounded-xl border border-white/8 bg-black/20 px-3.5 py-3"
                  >
                    <span
                      className={`h-2.5 w-2.5 shrink-0 rounded-full ${probe.ok ? 'bg-emerald-400' : 'bg-red-400'}`}
                    />
                    <span className="font-mono text-[11px] text-white/60">{probe.path}</span>
                  </div>
                ))}
              </div>
            </PanelBody>
          </Panel>
        </>
      ) : null}
    </div>
  )
}
