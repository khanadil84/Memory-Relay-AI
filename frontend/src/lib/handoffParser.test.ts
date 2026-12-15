import { describe, expect, it } from 'vitest'
import {
  extractItemText,
  extractResultItems,
  parseHandoffContent,
  partitionHandoffResults,
} from './handoffParser'

const FLAT_TRANSCRIPT =
  '[2026-12-13T15:41:44.725093+00:00] The user: Memory Relay handoff ' +
  '[2026-12-13T15:41:44.725093+00:00] The user: [MEMORY RELAY HANDOFF] ' +
  "Agent: ParserProbe Task: Probe handoff structure " +
  "Decisions: ['Use Tailwind', 'Keep parser pure'] Completed: ['Build page'] " +
  "Pending: ['Fix parser'] Errors: ['none yet'] " +
  'Next agent: retrieve this handoff and continue the task.'

const RAW_BACKEND_FORMAT =
  '[MEMORY RELAY HANDOFF]\n' +
  'Agent: OpenCode\n' +
  'Task: Continue backend development\n' +
  "Decisions: ['FastAPI']\n" +
  "Completed: ['Memory routes']\n" +
  "Pending: ['Frontend']\n" +
  'Errors: []\n' +
  'Next agent: retrieve this handoff and continue the task.'

const REAL_RETRIEVE_RESPONSE = {
  results: [
    {
      id: 'memory:10243',
      title: 'The Memory Relay handoff task is to continue backend development.',
      text: 'The Memory Relay handoff task is to continue backend development.',
      about: 'Memory Relay handoff',
      kind: 'plan',
      source: { id: 'source:db457caeb24345f49f1a8af366ac0819', kind: 'note' },
    },
    {
      id: 'memory:10242',
      title: 'The Memory Relay handoff names OpenCode as the agent.',
      text: 'The Memory Relay handoff names OpenCode as the agent.',
      about: 'Memory Relay handoff',
      kind: 'detail',
      source: { id: 'source:db457caeb24345f49f1a8af366ac0819', kind: 'note' },
    },
    {
      id: 'memory:10247',
      title: 'The user noted a Memory Relay AI live integration test on December 13 2026.',
      text: 'The user noted a Memory Relay AI live integration test on December 13 2026.',
      about: 'Memory Relay AI',
      kind: 'plan',
      source: { id: 'source:86017433940e49bdaf0b0a822cf3d1e3', kind: 'note' },
    },
    {
      id: 'source:94df2afa321742fe8885f7888054f47d',
      title: 'Memory Relay handoff',
      url: 'https://geniffy.com/app/sources',
      text: FLAT_TRANSCRIPT,
      about: null,
      kind: null,
      status: 'saved',
      source: { id: 'source:94df2afa321742fe8885f7888054f47d', kind: 'note' },
    },
    {
      id: 'source:8bbe7d9c12ad477bb60747e6b2c6ed24',
      title: 'Memory Relay handoff',
      text:
        '[2026-12-13T15:37:50.586945+00:00] The user: [MEMORY RELAY HANDOFF] ' +
        'Agent: OpenCode Task: Continue Memory Relay AI frontend integration ' +
        "Decisions: ['FastAPI backend, Geniffy persistent memory'] " +
        "Completed: ['Memory save and search verified'] " +
        "Pending: ['Test dashboard handoff retrieval'] Errors: ['None'] " +
        'Next agent: retrieve this handoff and continue the task.',
      status: 'saved',
      source: { id: 'source:8bbe7d9c12ad477bb60747e6b2c6ed24', kind: 'note' },
    },
    {
      id: 'source:db457caeb24345f49f1a8af366ac0819',
      title: 'Memory Relay handoff',
      text:
        '[2026-12-13T15:31:10.261312+00:00] The user: [MEMORY RELAY HANDOFF] ' +
        'Agent: OpenCode Task: Continue backend development ' +
        "Decisions: ['FastAPI'] Completed: ['Memory routes'] " +
        "Pending: ['Frontend'] Errors: [] " +
        'Next agent: retrieve this handoff and continue the task.',
      status: 'saved',
      source: { id: 'source:db457caeb24345f49f1a8af366ac0819', kind: 'note' },
    },
  ],
}

describe('extractResultItems', () => {
  it('unwraps the {results: [...]} envelope from GET /api/handoffs/retrieve', () => {
    const items = extractResultItems(REAL_RETRIEVE_RESPONSE)
    expect(items).toHaveLength(6)
  })

  it('passes through plain arrays', () => {
    expect(extractResultItems(['a', 'b'])).toEqual(['a', 'b'])
  })

  it('wraps a single object', () => {
    expect(extractResultItems({ id: 'x' })).toEqual([{ id: 'x' }])
  })

  it('returns an empty list for null', () => {
    expect(extractResultItems(null)).toEqual([])
  })
})

describe('extractItemText', () => {
  it('reads the text field of a result item', () => {
    expect(extractItemText({ text: 'hello' })).toBe('hello')
  })

  it('joins MCP content blocks', () => {
    expect(
      extractItemText({
        content: [
          { type: 'text', text: 'hello' },
          { type: 'text', text: 'world' },
        ],
      }),
    ).toBe('hello\nworld')
  })

  it('returns an empty string when no text exists', () => {
    expect(extractItemText({ id: 'x', source: {} })).toBe('')
  })
})

describe('parseHandoffContent — real flat transcript format', () => {
  const parsed = parseHandoffContent(FLAT_TRANSCRIPT)

  it('detects the relay handoff marker', () => {
    expect(parsed.isHandoff).toBe(true)
  })

  it('parses agent and task from space-separated text', () => {
    expect(parsed.agent).toBe('ParserProbe')
    expect(parsed.task).toBe('Probe handoff structure')
  })

  it('parses all four sections', () => {
    expect(parsed.decisions).toEqual(['Use Tailwind', 'Keep parser pure'])
    expect(parsed.completed).toEqual(['Build page'])
    expect(parsed.pending).toEqual(['Fix parser'])
    expect(parsed.errors).toEqual(['none yet'])
  })
})

describe('parseHandoffContent — raw backend newline format', () => {
  const parsed = parseHandoffContent(RAW_BACKEND_FORMAT)

  it('parses agent, task and sections across newlines', () => {
    expect(parsed.isHandoff).toBe(true)
    expect(parsed.agent).toBe('OpenCode')
    expect(parsed.task).toBe('Continue backend development')
    expect(parsed.decisions).toEqual(['FastAPI'])
    expect(parsed.completed).toEqual(['Memory routes'])
    expect(parsed.pending).toEqual(['Frontend'])
  })

  it('returns an empty list for an empty bracket list', () => {
    expect(parsed.errors).toEqual([])
  })
})

describe('parseHandoffContent — list edge cases', () => {
  it('keeps items that contain closing brackets', () => {
    const parsed = parseHandoffContent(
      '[MEMORY RELAY HANDOFF] Agent: A Task: T ' +
        "Decisions: ['Deploy [v2] now'] Completed: ['ship'] Pending: [] Errors: []",
    )
    expect(parsed.decisions).toEqual(['Deploy [v2] now'])
    expect(parsed.completed).toEqual(['ship'])
  })

  it('unescapes quoted items', () => {
    const parsed = parseHandoffContent(
      "[MEMORY RELAY HANDOFF] Agent: A Task: T Decisions: ['Don\\'t block'] Completed: [] Pending: [] Errors: []",
    )
    expect(parsed.decisions).toEqual(["Don't block"])
  })

  it('preserves commas inside quoted items', () => {
    const parsed = parseHandoffContent(
      "[MEMORY RELAY HANDOFF] Agent: A Task: T Decisions: ['FastAPI backend, Geniffy persistent memory'] Completed: [] Pending: [] Errors: []",
    )
    expect(parsed.decisions).toEqual(['FastAPI backend, Geniffy persistent memory'])
  })

  it('marks content without the marker as not a handoff', () => {
    const parsed = parseHandoffContent('Just a regular memory about the project.')
    expect(parsed.isHandoff).toBe(false)
    expect(parsed.agent).toBeNull()
    expect(parsed.decisions).toEqual([])
  })
})

describe('partitionHandoffResults — real response shape', () => {
  const partitioned = partitionHandoffResults(REAL_RETRIEVE_RESPONSE)

  it('finds exactly the handoff transcripts, not the extracted facts', () => {
    expect(partitioned.handoffs).toHaveLength(3)
    expect(partitioned.handoffs.every((entry) => entry.parsed.isHandoff)).toBe(true)
  })

  it('renders sections for the flat transcript card', () => {
    const probe = partitioned.handoffs.find(
      (entry) => entry.parsed.agent === 'ParserProbe',
    )
    expect(probe).toBeDefined()
    expect(probe?.parsed.task).toBe('Probe handoff structure')
    expect(probe?.parsed.decisions).toEqual(['Use Tailwind', 'Keep parser pure'])
    expect(probe?.parsed.completed).toEqual(['Build page'])
    expect(probe?.parsed.pending).toEqual(['Fix parser'])
    expect(probe?.parsed.errors).toEqual(['none yet'])
  })

  it('groups learned facts under their source handoff', () => {
    const backend = partitioned.handoffs.find(
      (entry) => entry.parsed.task === 'Continue backend development',
    )
    expect(backend).toBeDefined()
    expect(backend?.facts).toHaveLength(2)
    expect(backend?.facts.map((fact) => fact.id)).toEqual([
      'memory:10243',
      'memory:10242',
    ])
  })

  it('collects facts whose source is not in the result page as notes', () => {
    expect(partitioned.notes).toHaveLength(1)
    expect(partitioned.notes[0]?.id).toBe('memory:10247')
  })

  it('returns empty results for an empty envelope', () => {
    const empty = partitionHandoffResults({ results: [] })
    expect(empty.handoffs).toEqual([])
    expect(empty.notes).toEqual([])
  })

  it('returns empty results for a null payload', () => {
    const empty = partitionHandoffResults(null)
    expect(empty.handoffs).toEqual([])
    expect(empty.notes).toEqual([])
  })
})
