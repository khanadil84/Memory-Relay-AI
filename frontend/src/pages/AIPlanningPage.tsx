import { useState } from 'react'
import type { FormEvent } from 'react'
import { useNavigate } from 'react-router-dom'
import { ArrowRight, Cpu, ListChecks, Sparkles, Wand2 } from 'lucide-react'
import { aiApi, runApi } from '../api'
import type { MissionPlan, PlanStepInput } from '../api/types'
import { PageHeader } from '../components/ui/PageHeader'
import { Panel, PanelBody, PanelHeader } from '../components/ui/Panel'
import { Button } from '../components/ui/Button'
import { Field, Textarea } from '../components/ui/Field'
import { Badge } from '../components/ui/Badge'
import { EmptyState, ErrorState, InlineError, SuccessNote } from '../components/ui/States'

const MIN_TASK_LENGTH = 5

export function AIPlanningPage() {
  const navigate = useNavigate()
  const [task, setTask] = useState('')
  const [plan, setPlan] = useState<MissionPlan | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const [requiresApproval, setRequiresApproval] = useState(true)
  const [creating, setCreating] = useState(false)
  const [createError, setCreateError] = useState<string | null>(null)
  const [createdNote, setCreatedNote] = useState<string | null>(null)

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault()
    if (task.trim().length < MIN_TASK_LENGTH) {
      setError(`Task must be at least ${MIN_TASK_LENGTH} characters (backend enforced).`)
      return
    }
    setLoading(true)
    setError(null)
    setCreatedNote(null)
    try {
      const result = await aiApi.plan(task.trim())
      setPlan(result)
    } catch (err) {
      setPlan(null)
      setError(err instanceof Error ? err.message : 'Planning failed.')
    } finally {
      setLoading(false)
    }
  }

  const createRunFromPlan = async () => {
    if (!plan) return
    setCreating(true)
    setCreateError(null)
    setCreatedNote(null)
    try {
      const steps = plan.steps.map((step: PlanStepInput) => step.action)
      const run = await runApi.create({
        task: plan.mission || task.trim(),
        steps: steps.length > 0 ? steps : null,
        requires_approval: requiresApproval,
      })
      setCreatedNote(
        requiresApproval
          ? 'Run created and is awaiting approval in the Approval Center.'
          : 'Run created without an approval requirement.',
      )
      navigate(`/runs?run=${encodeURIComponent(run.run_id)}`)
    } catch (err) {
      setCreateError(err instanceof Error ? err.message : 'Failed to create run.')
    } finally {
      setCreating(false)
    }
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="AI Planning"
        description="Submit a task to the local Ollama planner (gemma3:270m) and turn its mission plan into an autonomy run with the approval gate respected."
      />

      <Panel>
        <PanelHeader
          title="Plan a mission"
          subtitle="POST /api/ai/plan — requires a running Ollama instance"
          icon={<Wand2 size={16} />}
        />
        <PanelBody>
          <form onSubmit={handleSubmit} className="space-y-4">
            <Field
              label="Task"
              htmlFor="plan-task"
              hint="At least 5 characters. The model returns 3–5 practical backend steps."
            >
              <Textarea
                id="plan-task"
                rows={3}
                value={task}
                onChange={(e) => setTask(e.target.value)}
                placeholder="Add memory search endpoints with tests"
                maxLength={2000}
                required
              />
            </Field>
            {error ? <InlineError message={error} /> : null}
            <Button
              type="submit"
              variant="primary"
              loading={loading}
              icon={<Sparkles size={15} />}
              disabled={task.trim().length < MIN_TASK_LENGTH}
            >
              Generate plan
            </Button>
          </form>
        </PanelBody>
      </Panel>

      {loading ? (
        <Panel>
          <PanelHeader title="Generating plan" subtitle="Waiting for the local model…" icon={<Cpu size={16} />} />
          <PanelBody>
            <div className="space-y-3" aria-busy="true">
              <div className="shimmer h-5 w-1/3 rounded-lg" />
              <div className="shimmer h-3 w-full rounded-lg" />
              <div className="shimmer h-3 w-4/5 rounded-lg" />
              <div className="shimmer h-3 w-3/5 rounded-lg" />
            </div>
          </PanelBody>
        </Panel>
      ) : null}

      {!loading && error && error.includes('Ollama') ? (
        <ErrorState
          message={`${error} Start it with 'ollama serve' and ensure the gemma3:270m model is pulled.`}
        />
      ) : null}

      {!loading && plan ? (
        <Panel className="fade-in">
          <PanelHeader
            title="Generated plan"
            subtitle={plan.mission}
            icon={<ListChecks size={16} />}
            action={<Badge tone="cyan">{plan.steps.length} steps</Badge>}
          />
          <PanelBody className="space-y-5">
            <div className="overflow-x-auto">
              <table className="w-full min-w-[560px] text-left text-sm">
                <thead>
                  <tr className="border-b border-white/8 text-[11px] tracking-widest text-white/35 uppercase">
                    <th className="py-2 pr-3 font-medium">ID</th>
                    <th className="py-2 pr-3 font-medium">Agent</th>
                    <th className="py-2 pr-3 font-medium">Action</th>
                    <th className="py-2 font-medium">Status</th>
                  </tr>
                </thead>
                <tbody>
                  {plan.steps.map((step) => (
                    <tr key={step.id} className="border-b border-white/5 last:border-0">
                      <td className="py-3 pr-3 font-mono text-xs text-white/40">{step.id}</td>
                      <td className="py-3 pr-3">
                        <Badge tone="violet">{step.agent}</Badge>
                      </td>
                      <td className="py-3 pr-3 text-white/80">{step.action}</td>
                      <td className="py-3">
                        <Badge tone="slate">{step.status}</Badge>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            <div className="rounded-xl border border-white/8 bg-black/20 p-4">
              <div className="flex flex-wrap items-center justify-between gap-4">
                <label className="flex cursor-pointer items-start gap-3">
                  <input
                    type="checkbox"
                    checked={requiresApproval}
                    onChange={(e) => setRequiresApproval(e.target.checked)}
                    className="mt-0.5 h-4 w-4 shrink-0 accent-violet-500"
                  />
                  <span>
                    <span className="block text-xs font-medium text-white/80">
                      Require operator approval
                    </span>
                    <span className="mt-0.5 block text-[11px] text-white/40">
                      Recommended: the run waits in the Approval Center before any step runs.
                    </span>
                  </span>
                </label>
                <Button
                  variant="primary"
                  loading={creating}
                  icon={<ArrowRight size={15} />}
                  onClick={() => void createRunFromPlan()}
                >
                  Create run from plan
                </Button>
              </div>
              {createError ? (
                <div className="mt-3">
                  <InlineError message={createError} />
                </div>
              ) : null}
              {createdNote ? (
                <div className="mt-3">
                  <SuccessNote message={createdNote} />
                </div>
              ) : null}
            </div>

            <p className="text-[11px] leading-relaxed text-white/35">
              The planner only proposes steps — nothing is executed by generating a plan.
              Execution happens exclusively through the autonomy run lifecycle on the backend.
            </p>
          </PanelBody>
        </Panel>
      ) : null}

      {!loading && !plan && !error ? (
        <EmptyState
          title="No plan yet"
          description="Describe a task and the local model will break it down into concrete backend steps."
          icon={<Sparkles size={18} />}
        />
      ) : null}
    </div>
  )
}
