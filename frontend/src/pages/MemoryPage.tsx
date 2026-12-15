import { useState } from 'react'
import type { FormEvent } from 'react'
import { Brain, List, RefreshCw, Save, Search } from 'lucide-react'
import { memoryApi } from '../api'
import type { ListMemoriesResponse, SaveMemoryResponse, SearchMemoriesResponse } from '../api/types'
import { useAsync } from '../hooks/useAsync'
import { PageHeader } from '../components/ui/PageHeader'
import { Panel, PanelBody, PanelHeader } from '../components/ui/Panel'
import { Button } from '../components/ui/Button'
import { Field, Input, Textarea } from '../components/ui/Field'
import {
  EmptyState,
  ErrorState,
  InlineError,
  SkeletonList,
  SuccessNote,
} from '../components/ui/States'
import { DataPayload } from '../components/ui/DataPayload'

function parseMetadata(raw: string): Record<string, unknown> {
  const trimmed = raw.trim()
  if (!trimmed) return {}
  const parsed: unknown = JSON.parse(trimmed)
  if (parsed === null || typeof parsed !== 'object' || Array.isArray(parsed)) {
    throw new Error('Metadata must be a JSON object.')
  }
  return parsed as Record<string, unknown>
}

function MemoryBrowse({
  limit,
  onLimitChange,
}: {
  limit: number
  onLimitChange: (next: number) => void
}) {
  const browse = useAsync<ListMemoriesResponse>(() => memoryApi.list(limit))

  return (
    <Panel>
      <PanelHeader
        title="Browse saved memories"
        subtitle="Most recent entries stored in the relay"
        icon={<List size={16} />}
        action={
          <div className="flex items-center gap-2">
            <select
              value={limit}
              onChange={(e) => onLimitChange(Number(e.target.value))}
              className="rounded-lg border border-white/10 bg-black/30 px-2 py-1 text-[11px] text-white/70 focus:border-violet/60 focus:outline-none"
              aria-label="Browse limit"
            >
              {[5, 10, 20].map((n) => (
                <option key={n} value={n}>
                  {n} items
                </option>
              ))}
            </select>
            <Button
              size="sm"
              variant="ghost"
              icon={<RefreshCw size={13} />}
              onClick={browse.reload}
              disabled={browse.loading}
            >
              Refresh
            </Button>
          </div>
        }
      />
      <PanelBody>
        {browse.loading ? (
          <SkeletonList rows={4} />
        ) : browse.error ? (
          <ErrorState message={browse.error} onRetry={browse.reload} />
        ) : browse.data ? (
          <DataPayload payload={browse.data.memories} />
        ) : (
          <EmptyState title="Nothing stored yet" icon={<Brain size={18} />} />
        )}
      </PanelBody>
    </Panel>
  )
}

export function MemoryPage() {
  const [content, setContent] = useState('')
  const [metadata, setMetadata] = useState('')
  const [saveState, setSaveState] = useState<{
    loading: boolean
    error: string | null
    result: SaveMemoryResponse | null
  }>({ loading: false, error: null, result: null })

  const [query, setQuery] = useState('')
  const [searchLimit, setSearchLimit] = useState(5)
  const [searchState, setSearchState] = useState<{
    loading: boolean
    error: string | null
    result: SearchMemoriesResponse | null
    submitted: string | null
  }>({ loading: false, error: null, result: null, submitted: null })

  const [browseLimit, setBrowseLimit] = useState(10)
  const [browseVersion, setBrowseVersion] = useState(0)

  const handleSave = async (event: FormEvent) => {
    event.preventDefault()
    setSaveState({ loading: true, error: null, result: null })
    try {
      const parsedMetadata = parseMetadata(metadata)
      const result = await memoryApi.save(content.trim(), parsedMetadata)
      setSaveState({ loading: false, error: null, result })
      setContent('')
      setMetadata('')
      setBrowseVersion((v) => v + 1)
    } catch (err) {
      setSaveState({
        loading: false,
        error: err instanceof Error ? err.message : 'Failed to save memory.',
        result: null,
      })
    }
  }

  const handleSearch = async (event: FormEvent) => {
    event.preventDefault()
    setSearchState({ loading: true, error: null, result: null, submitted: query })
    try {
      const result = await memoryApi.search(query.trim(), searchLimit)
      setSearchState({ loading: false, error: null, result, submitted: query })
    } catch (err) {
      setSearchState({
        loading: false,
        error: err instanceof Error ? err.message : 'Search failed.',
        result: null,
        submitted: query,
      })
    }
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Persistent Memory"
        description="Save facts to shared memory, search it semantically and browse what the relay has stored. All operations go through the Geniffy MCP bridge on the backend."
      />

      <div className="grid gap-6 xl:grid-cols-2">
        <Panel>
          <PanelHeader
            title="Save memory"
            subtitle="Persist a fact for every connected agent"
            icon={<Save size={16} />}
          />
          <PanelBody>
            <form onSubmit={handleSave} className="space-y-4">
              <Field
                label="Memory content"
                htmlFor="memory-content"
                hint="1–10,000 characters (backend enforced)."
              >
                <Textarea
                  id="memory-content"
                  value={content}
                  onChange={(e) => setContent(e.target.value)}
                  placeholder="e.g. The deploy pipeline requires an explicit approval step."
                  maxLength={10000}
                  required
                />
              </Field>
              <Field
                label="Metadata (JSON, optional)"
                htmlFor="memory-metadata"
                hint='e.g. {"topic": "deploy"}'
              >
                <Input
                  id="memory-metadata"
                  value={metadata}
                  onChange={(e) => setMetadata(e.target.value)}
                  placeholder='{"topic": "deploy"}'
                  spellCheck={false}
                />
              </Field>

              {saveState.error ? <InlineError message={saveState.error} /> : null}
              {saveState.result ? (
                <SuccessNote message={`Memory saved (status: ${saveState.result.status}).`} />
              ) : null}

              <Button
                type="submit"
                variant="primary"
                loading={saveState.loading}
                icon={<Save size={15} />}
                disabled={!content.trim()}
              >
                Save to relay
              </Button>
            </form>
          </PanelBody>
        </Panel>

        <Panel>
          <PanelHeader
            title="Search memory"
            subtitle="Semantic search across stored memories"
            icon={<Search size={16} />}
            action={
              <select
                value={searchLimit}
                onChange={(e) => setSearchLimit(Number(e.target.value))}
                className="rounded-lg border border-white/10 bg-black/30 px-2 py-1 text-[11px] text-white/70 focus:border-violet/60 focus:outline-none"
                aria-label="Search result limit"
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
            <form onSubmit={handleSearch} className="space-y-4">
              <Field label="Query" htmlFor="memory-query">
                <Input
                  id="memory-query"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder="What should the agents remember?"
                  required
                />
              </Field>
              <Button
                type="submit"
                variant="primary"
                loading={searchState.loading}
                icon={<Search size={15} />}
                disabled={!query.trim()}
              >
                Search relay
              </Button>
            </form>

            <div className="mt-5">
              {searchState.error ? (
                <ErrorState message={searchState.error} />
              ) : searchState.result ? (
                searchState.result.results === null ||
                searchState.result.results === undefined ||
                (Array.isArray(searchState.result.results) &&
                  searchState.result.results.length === 0) ? (
                  <EmptyState
                    title="No matching memories"
                    description={`Nothing in the relay matched "${searchState.submitted}".`}
                  />
                ) : (
                  <DataPayload payload={searchState.result.results} />
                )
              ) : (
                <EmptyState
                  title="Search the shared memory"
                  description="Run a query to see what every agent already knows."
                  icon={<Search size={18} />}
                />
              )}
            </div>
          </PanelBody>
        </Panel>
      </div>

      <MemoryBrowse
        key={`${browseLimit}-${browseVersion}`}
        limit={browseLimit}
        onLimitChange={setBrowseLimit}
      />
    </div>
  )
}
