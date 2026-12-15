import { useMemo, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import {
  ArrowRight,
  CheckCircle2,
  AlertTriangle,
  Inbox,
  Lightbulb,
  ListTodo,
  Send,
} from 'lucide-react'
import { handoffApi } from '../api'
import type { CreateHandoffResponse, RetrieveHandoffsResponse } from '../api/types'
import {
  partitionHandoffResults,
  type GroupedHandoff,
} from '../lib/handoffParser'
import { PageHeader } from '../components/ui/PageHeader'
import { Panel, PanelBody, PanelHeader } from '../components/ui/Panel'
import { Button } from '../components/ui/Button'
import { Field, Input, Textarea } from '../components/ui/Field'
import { Badge } from '../components/ui/Badge'
import {
  EmptyState,
  ErrorState,
  InlineError,
  SuccessNote,
} from '../components/ui/States'

function linesToList(value: string): string[] {
  return value
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean)
}

function SectionList({
  label,
  items,
  tone,
  icon,
}: {
  label: string
  items: string[]
  tone: 'cyan' | 'green' | 'amber' | 'red' | 'slate'
  icon: ReactNode
}) {
  return (
    <div className="rounded-xl border border-white/8 bg-black/20 p-3.5">
      <div className="flex items-center gap-2">
        <span className="text-white/45">{icon}</span>
        <h4 className="text-xs font-semibold tracking-wide text-white/70">{label}</h4>
        <Badge tone={tone} className="ml-auto">
          {items.length}
        </Badge>
      </div>
      {items.length === 0 ? (
        <p className="mt-2 text-[11px] text-white/30">None recorded.</p>
      ) : (
        <ul className="mt-2.5 space-y-1.5">
          {items.map((item, index) => (
            <li
              key={index}
              className="flex gap-2 text-xs leading-relaxed text-white/70"
            >
              <span className="mt-1.5 h-1 w-1 shrink-0 rounded-full bg-violet-soft/70" />
              <span>{item}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

function HandoffCard({ entry, index }: { entry: GroupedHandoff; index: number }) {
  const { item, parsed, facts } = entry

  return (
    <div className="rounded-xl border border-white/8 bg-black/20 p-4 transition-colors duration-150 hover:border-violet/30">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-mono text-[10px] text-white/30">handoff #{index + 1}</span>
          {parsed.agent ? <Badge tone="violet">{parsed.agent}</Badge> : null}
          {item.id ? (
            <span className="font-mono text-[10px] text-white/25">{item.id}</span>
          ) : null}
        </div>
        <Badge tone="cyan">relay handoff</Badge>
      </div>

      {parsed.task ? (
        <p className="mt-2 text-sm text-white/85">{parsed.task}</p>
      ) : null}

      <div className="mt-3 grid gap-3 md:grid-cols-2">
        <SectionList
          label="Decisions"
          items={parsed.decisions}
          tone="cyan"
          icon={<CheckCircle2 size={13} />}
        />
        <SectionList
          label="Completed tasks"
          items={parsed.completed}
          tone="green"
          icon={<CheckCircle2 size={13} />}
        />
        <SectionList
          label="Pending tasks"
          items={parsed.pending}
          tone="amber"
          icon={<ListTodo size={13} />}
        />
        <SectionList
          label="Errors"
          items={parsed.errors}
          tone="red"
          icon={<AlertTriangle size={13} />}
        />
      </div>

      {facts.length > 0 ? (
        <div className="mt-3">
          <SectionList
            label="Learned from this handoff"
            items={facts.map((fact) => fact.text || fact.title || '').filter(Boolean)}
            tone="slate"
            icon={<Lightbulb size={13} />}
          />
        </div>
      ) : null}
    </div>
  )
}

export function HandoffsPage() {
  const [agent, setAgent] = useState('')
  const [task, setTask] = useState('')
  const [decisions, setDecisions] = useState('')
  const [completed, setCompleted] = useState('')
  const [pending, setPending] = useState('')
  const [errors, setErrors] = useState('')
  const [createState, setCreateState] = useState<{
    loading: boolean
    error: string | null
    result: CreateHandoffResponse | null
  }>({ loading: false, error: null, result: null })

  const [query, setQuery] = useState('')
  const [limit, setLimit] = useState(5)
  const [retrieveState, setRetrieveState] = useState<{
    loading: boolean
    error: string | null
    result: RetrieveHandoffsResponse | null
  }>({ loading: false, error: null, result: null })

  const handleCreate = async (event: FormEvent) => {
    event.preventDefault()
    setCreateState({ loading: true, error: null, result: null })
    try {
      const result = await handoffApi.create({
        agent: agent.trim(),
        task: task.trim(),
        decisions: linesToList(decisions),
        completed: linesToList(completed),
        pending: linesToList(pending),
        errors: linesToList(errors),
      })
      setCreateState({ loading: false, error: null, result })
      setTask('')
      setDecisions('')
      setCompleted('')
      setPending('')
      setErrors('')
    } catch (err) {
      setCreateState({
        loading: false,
        error: err instanceof Error ? err.message : 'Failed to create handoff.',
        result: null,
      })
    }
  }

  const handleRetrieve = async (event: FormEvent) => {
    event.preventDefault()
    setRetrieveState({ loading: true, error: null, result: null })
    try {
      const result = await handoffApi.retrieve(query.trim(), limit)
      setRetrieveState({ loading: false, error: null, result })
    } catch (err) {
      setRetrieveState({
        loading: false,
        error: err instanceof Error ? err.message : 'Retrieval failed.',
        result: null,
      })
    }
  }

  const results = useMemo(
    () => partitionHandoffResults(retrieveState.result?.handoffs),
    [retrieveState.result],
  )

  return (
    <div className="space-y-6">
      <PageHeader
        title="Agent Handoffs"
        description="Package decisions, completed work, pending tasks and errors into a relay handoff — then retrieve it from any other agent."
      />

      <div className="grid gap-6 xl:grid-cols-2">
        <Panel>
          <PanelHeader
            title="Create handoff"
            subtitle="One item per line in each list"
            icon={<Send size={16} />}
          />
          <PanelBody>
            <form onSubmit={handleCreate} className="space-y-4">
              <div className="grid gap-4 sm:grid-cols-2">
                <Field label="Agent" htmlFor="handoff-agent" hint="1–100 characters.">
                  <Input
                    id="handoff-agent"
                    value={agent}
                    onChange={(e) => setAgent(e.target.value)}
                    placeholder="OpenCode"
                    maxLength={100}
                    required
                  />
                </Field>
                <Field label="Task" htmlFor="handoff-task" hint="What is being handed over.">
                  <Input
                    id="handoff-task"
                    value={task}
                    onChange={(e) => setTask(e.target.value)}
                    placeholder="Continue frontend development"
                    maxLength={2000}
                    required
                  />
                </Field>
              </div>
              <div className="grid gap-4 sm:grid-cols-2">
                <Field label="Decisions" htmlFor="handoff-decisions">
                  <Textarea
                    id="handoff-decisions"
                    rows={3}
                    value={decisions}
                    onChange={(e) => setDecisions(e.target.value)}
                    placeholder={'Use Vite + React\nCentralize API calls'}
                  />
                </Field>
                <Field label="Completed tasks" htmlFor="handoff-completed">
                  <Textarea
                    id="handoff-completed"
                    rows={3}
                    value={completed}
                    onChange={(e) => setCompleted(e.target.value)}
                    placeholder={'Backend routes implemented'}
                  />
                </Field>
                <Field label="Pending tasks" htmlFor="handoff-pending">
                  <Textarea
                    id="handoff-pending"
                    rows={3}
                    value={pending}
                    onChange={(e) => setPending(e.target.value)}
                    placeholder={'Build approval center page'}
                  />
                </Field>
                <Field label="Errors" htmlFor="handoff-errors">
                  <Textarea
                    id="handoff-errors"
                    rows={3}
                    value={errors}
                    onChange={(e) => setErrors(e.target.value)}
                    placeholder={'None'}
                  />
                </Field>
              </div>

              {createState.error ? <InlineError message={createState.error} /> : null}
              {createState.result ? (
                <SuccessNote
                  message={`Handoff saved (status: ${createState.result.status}).`}
                />
              ) : null}

              <Button
                type="submit"
                variant="primary"
                loading={createState.loading}
                icon={<ArrowRight size={15} />}
                disabled={!agent.trim() || !task.trim()}
              >
                Relay handoff
              </Button>
            </form>
          </PanelBody>
        </Panel>

        <Panel>
          <PanelHeader
            title="Retrieve handoffs"
            subtitle="Search stored handoffs by keyword"
            icon={<Inbox size={16} />}
            action={
              <select
                value={limit}
                onChange={(e) => setLimit(Number(e.target.value))}
                className="rounded-lg border border-white/10 bg-black/30 px-2 py-1 text-[11px] text-white/70 focus:border-violet/60 focus:outline-none"
                aria-label="Handoff result limit"
              >
                {[3, 5, 10, 20].map((n) => (
                  <option key={n} value={n}>
                    top {n}
                  </option>
                ))}
              </select>
            }
          />
          <PanelBody>
            <form onSubmit={handleRetrieve} className="space-y-4">
              <Field
                label="Query"
                htmlFor="handoff-query"
                hint="The backend prefixes searches with the relay handoff marker."
              >
                <Input
                  id="handoff-query"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder="frontend"
                  required
                />
              </Field>
              <Button
                type="submit"
                variant="primary"
                loading={retrieveState.loading}
                icon={<Inbox size={15} />}
                disabled={!query.trim()}
              >
                Retrieve handoffs
              </Button>
            </form>

            <div className="mt-5 space-y-3">
              {retrieveState.error ? (
                <ErrorState message={retrieveState.error} />
              ) : retrieveState.result ? (
                results.handoffs.length === 0 && results.notes.length === 0 ? (
                  <EmptyState
                    title="No handoffs found"
                    description="Try a different keyword — for example the agent name or task."
                  />
                ) : (
                  <>
                    {results.handoffs.length > 0 ? (
                      <div className="space-y-3">
                        {results.handoffs.map((entry, index) => (
                          <HandoffCard
                            key={entry.item.id ?? `handoff-${index}`}
                            entry={entry}
                            index={index}
                          />
                        ))}
                      </div>
                    ) : null}

                    {results.notes.length > 0 ? (
                      <div className="rounded-xl border border-white/8 bg-black/20 p-4">
                        <div className="flex items-center gap-2">
                          <Lightbulb size={13} className="text-white/45" />
                          <h4 className="text-xs font-semibold tracking-wide text-white/70">
                            Related learned memories
                          </h4>
                          <Badge tone="slate" className="ml-auto">
                            {results.notes.length}
                          </Badge>
                        </div>
                        <ul className="mt-3 space-y-2.5">
                          {results.notes.map((note, index) => (
                            <li
                              key={note.id ?? `note-${index}`}
                              className="border-b border-white/6 pb-2.5 last:border-0 last:pb-0"
                            >
                              {note.title ? (
                                <p className="text-xs font-medium text-white/75">
                                  {note.title}
                                </p>
                              ) : null}
                              {note.text ? (
                                <p className="mt-1 text-[11px] leading-relaxed text-white/45">
                                  {note.text}
                                </p>
                              ) : null}
                            </li>
                          ))}
                        </ul>
                      </div>
                    ) : null}
                  </>
                )
              ) : (
                <EmptyState
                  title="No handoffs retrieved yet"
                  description="Query the relay to pull the latest decisions, pending work and errors from another agent."
                  icon={<ArrowRight size={18} />}
                />
              )}
            </div>
          </PanelBody>
        </Panel>
      </div>
    </div>
  )
}
