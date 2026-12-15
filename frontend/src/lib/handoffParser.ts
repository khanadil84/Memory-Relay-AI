export const HANDOFF_MARKER = '[MEMORY RELAY HANDOFF]'

export interface ParsedHandoff {
  isHandoff: boolean
  agent: string | null
  task: string | null
  decisions: string[]
  completed: string[]
  pending: string[]
  errors: string[]
}

export interface NormalizedHandoffItem {
  id: string | null
  title: string | null
  text: string
  sourceId: string | null
  isHandoff: boolean
}

export interface GroupedHandoff {
  item: NormalizedHandoffItem
  parsed: ParsedHandoff
  facts: NormalizedHandoffItem[]
}

export interface PartitionedResults {
  handoffs: GroupedHandoff[]
  notes: NormalizedHandoffItem[]
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

export function extractResultItems(payload: unknown): unknown[] {
  if (Array.isArray(payload)) return payload
  if (typeof payload === 'string') return [payload]
  if (isRecord(payload)) {
    for (const key of ['results', 'memories', 'handoffs', 'items', 'entries', 'data']) {
      const value = payload[key]
      if (Array.isArray(value)) return value
    }
    return [payload]
  }
  return []
}

export function extractItemText(item: unknown): string {
  if (typeof item === 'string') return item
  if (!isRecord(item)) return ''

  const blocks = item['content']
  if (Array.isArray(blocks)) {
    const texts = blocks
      .map((block) =>
        isRecord(block) && typeof block['text'] === 'string' ? block['text'] : '',
      )
      .filter((text) => text.length > 0)
    if (texts.length > 0) return texts.join('\n')
  }

  for (const key of ['text', 'content', 'body', 'description', 'title']) {
    const value = item[key]
    if (typeof value === 'string' && value.trim()) return value
  }
  return ''
}

function unescapePythonString(value: string): string {
  return value.replace(/\\(.)/g, (_match, char: string) => {
    if (char === 'n') return '\n'
    if (char === 't') return '\t'
    return char
  })
}

function parseListItems(inner: string): string[] {
  const quoted = [...inner.matchAll(/'((?:[^'\\]|\\.)*)'|"((?:[^"\\]|\\.)*)"/g)]
  if (quoted.length > 0) {
    return quoted.map((match) => unescapePythonString(match[1] ?? match[2] ?? ''))
  }
  const trimmed = inner.trim()
  if (!trimmed || trimmed === 'None' || trimmed === 'null') return []
  return trimmed
    .split(',')
    .map((item) => item.trim())
    .filter(Boolean)
}

function findBracketContent(source: string, label: string): string | null {
  const header = source.search(new RegExp(`\\b${label}:\\s*\\[`))
  if (header < 0) return null

  const bracketIndex = source.indexOf('[', header)
  if (bracketIndex < 0) return null

  let quote: string | null = null
  for (let i = bracketIndex + 1; i < source.length; i += 1) {
    const char = source.charAt(i)
    if (quote) {
      if (char === '\\') {
        i += 1
        continue
      }
      if (char === quote) quote = null
      continue
    }
    if (char === "'" || char === '"') {
      quote = char
      continue
    }
    if (char === ']') {
      return source.slice(bracketIndex + 1, i)
    }
  }
  return null
}

function parseSection(source: string, label: string): string[] {
  const inner = findBracketContent(source, label)
  return inner === null ? [] : parseListItems(inner)
}

function parseLabelValue(source: string, label: string, stopLabels: string[]): string | null {
  const stop = stopLabels.map((name) => `\\s+\\b${name}:`).join('|')
  const pattern = new RegExp(`\\b${label}:\\s*(.*?)(?:${stop}|$)`, 's')
  const match = pattern.exec(source)
  if (!match || match[1] === undefined) return null
  const value = match[1].trim()
  return value.length > 0 ? value : null
}

export function hasHandoffMarker(text: string): boolean {
  return text.toUpperCase().includes(HANDOFF_MARKER.toUpperCase())
}

export function parseHandoffContent(content: string): ParsedHandoff {
  return {
    isHandoff: hasHandoffMarker(content),
    agent: parseLabelValue(content, 'Agent', ['Task', 'Decisions', 'Completed', 'Pending', 'Errors', 'Next agent']),
    task: parseLabelValue(content, 'Task', ['Decisions', 'Completed', 'Pending', 'Errors', 'Next agent']),
    decisions: parseSection(content, 'Decisions'),
    completed: parseSection(content, 'Completed'),
    pending: parseSection(content, 'Pending'),
    errors: parseSection(content, 'Errors'),
  }
}

export function normalizeItem(raw: unknown): NormalizedHandoffItem {
  if (typeof raw === 'string') {
    return {
      id: null,
      title: null,
      text: raw,
      sourceId: null,
      isHandoff: hasHandoffMarker(raw),
    }
  }
  if (isRecord(raw)) {
    const text = extractItemText(raw)
    const id = typeof raw['id'] === 'string' ? raw['id'] : null
    const title = typeof raw['title'] === 'string' ? raw['title'] : null
    const source = raw['source']
    const sourceId =
      isRecord(source) && typeof source['id'] === 'string' ? source['id'] : null
    return { id, title, text, sourceId, isHandoff: hasHandoffMarker(text) }
  }
  return { id: null, title: null, text: '', sourceId: null, isHandoff: false }
}

/**
 * Splits a retrieve response into real handoff transcripts (with their
 * learned facts grouped by source id) and unrelated learned memories.
 */
export function partitionHandoffResults(payload: unknown): PartitionedResults {
  const items = extractResultItems(payload).map(normalizeItem)

  const factsBySource = new Map<string, NormalizedHandoffItem[]>()
  const handoffIds = new Set<string>()

  for (const item of items) {
    if (item.isHandoff && item.id) handoffIds.add(item.id)
    if (!item.isHandoff && item.sourceId) {
      const list = factsBySource.get(item.sourceId)
      if (list) list.push(item)
      else factsBySource.set(item.sourceId, [item])
    }
  }

  const handoffs: GroupedHandoff[] = []
  const attached = new Set<NormalizedHandoffItem>()

  for (const item of items) {
    if (!item.isHandoff) continue
    const facts = item.id ? (factsBySource.get(item.id) ?? []) : []
    facts.forEach((fact) => attached.add(fact))
    handoffs.push({ item, parsed: parseHandoffContent(item.text), facts })
  }

  const notes = items.filter(
    (item) => !item.isHandoff && !attached.has(item) && (item.text || item.title),
  )

  return { handoffs, notes }
}
