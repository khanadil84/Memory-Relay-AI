import { Badge } from './Badge'

function extractItems(payload: unknown): unknown[] {
  if (Array.isArray(payload)) return payload
  if (payload && typeof payload === 'object') {
    const record = payload as Record<string, unknown>
    for (const key of ['memories', 'results', 'handoffs', 'items', 'entries', 'data']) {
      const value = record[key]
      if (Array.isArray(value)) return value
    }
  }
  return []
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null
}

function firstString(record: Record<string, unknown>, keys: string[]): string | null {
  for (const key of keys) {
    const value = record[key]
    if (typeof value === 'string' && value.trim()) return value
  }
  return null
}

const PRIMARY_KEYS = ['text', 'content', 'title', 'summary', 'description']
const SKIP_KEYS = new Set([...PRIMARY_KEYS, 'id', 'kind', 'status', 'metadata'])

interface ItemCardProps {
  item: unknown
  index: number
}

function ItemCard({ item, index }: ItemCardProps) {
  const record = asRecord(item)

  if (!record) {
    return (
      <div className="rounded-xl border border-white/8 bg-black/20 p-4">
        <pre className="font-mono text-xs leading-relaxed whitespace-pre-wrap text-white/60">
          {typeof item === 'string' ? item : JSON.stringify(item, null, 2)}
        </pre>
      </div>
    )
  }

  const primary = firstString(record, PRIMARY_KEYS)
  const secondary = firstString(record, ['about', 'agent', 'query', 'type', 'model'])
  const id = firstString(record, ['id', 'memory_id', 'run_id'])
  const status = firstString(record, ['status', 'kind'])
  const extras = Object.entries(record).filter(
    ([key, value]) =>
      !SKIP_KEYS.has(key) &&
      value !== null &&
      value !== undefined &&
      typeof value !== 'object',
  )

  return (
    <div className="rounded-xl border border-white/8 bg-black/20 p-4 transition-colors duration-150 hover:border-violet/30">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-mono text-[10px] text-white/30">
            #{index + 1}
            {id ? ` · ${id}` : ''}
          </span>
          {secondary ? <Badge tone="violet">{secondary}</Badge> : null}
        </div>
        {status ? <Badge tone="cyan">{status}</Badge> : null}
      </div>
      {primary ? (
        <p className="mt-2 text-sm leading-relaxed whitespace-pre-wrap text-white/80">
          {primary}
        </p>
      ) : null}
      {extras.length > 0 ? (
        <dl className="mt-3 grid grid-cols-1 gap-1.5 sm:grid-cols-2">
          {extras.map(([key, value]) => (
            <div key={key} className="flex gap-2 text-[11px]">
              <dt className="text-white/35">{key}</dt>
              <dd className="font-mono text-white/55">{String(value)}</dd>
            </div>
          ))}
        </dl>
      ) : null}
    </div>
  )
}

/**
 * Renders opaque Geniffy MCP payloads: normalizes common envelope shapes,
 * falls back to raw JSON so nothing from the backend is hidden.
 */
export function DataPayload({ payload }: { payload: unknown }) {
  if (payload === null || payload === undefined) {
    return <p className="text-xs text-white/40">No data returned.</p>
  }

  const items = extractItems(payload)

  if (items.length === 0) {
    const record = asRecord(payload)
    const single = record && firstString(record, PRIMARY_KEYS)
    if (single) {
      return <ItemCard item={payload} index={0} />
    }
    return (
      <pre className="overflow-x-auto rounded-xl border border-white/8 bg-black/20 p-4 font-mono text-xs leading-relaxed whitespace-pre-wrap text-white/60">
        {JSON.stringify(payload, null, 2)}
      </pre>
    )
  }

  return (
    <div className="space-y-3">
      {items.map((item, index) => (
        <ItemCard key={index} item={item} index={index} />
      ))}
    </div>
  )
}
