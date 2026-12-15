export interface RootInfo {
  project: string
  status: string
  message: string
}

export interface HealthInfo {
  status: string
  service: string
}

export interface GeniffyConfig {
  provider: string
  mcp_url: string
  space: string
  configured: boolean
  authenticated: boolean
}

export interface AiHealth {
  provider: string
  model: string
  connected: boolean
  model_available: boolean
}

export interface PlanStepInput {
  id: string
  agent: string
  action: string
  status: string
}

export interface MissionPlan {
  mission: string
  steps: PlanStepInput[]
}

/** Geniffy MCP results are opaque to the frontend; keep them loosely typed. */
export type GeniffyPayload = unknown

export interface SaveMemoryResponse {
  status: string
  memory: GeniffyPayload
}

export interface SearchMemoriesResponse {
  status: string
  results: GeniffyPayload
}

export interface ListMemoriesResponse {
  status: string
  memories: GeniffyPayload
}

export interface HandoffCreateRequest {
  agent: string
  task: string
  decisions: string[]
  completed: string[]
  pending: string[]
  errors: string[]
}

export interface CreateHandoffResponse {
  status: string
  handoff: GeniffyPayload
}

export interface RetrieveHandoffsResponse {
  status: string
  handoffs: GeniffyPayload
}

export type RunStatus =
  | 'planned'
  | 'running'
  | 'awaiting_approval'
  | 'recovery_required'
  | 'verification_required'
  | 'verification_failed'
  | 'completed'
  | 'handed_off'

export type StepStatus = 'pending' | 'running' | 'completed' | 'failed' | 'blocked'

export interface RunStep {
  step_id: number
  description: string
  status: StepStatus
}

export interface RunReflection {
  summary: string
  verified: boolean
  recorded_at: string
  memory_ref?: GeniffyPayload
}

export interface RunHandoff {
  next_agent: string
  context: string
  created_at: string
  memory_ref?: GeniffyPayload
}

export type EventLevel = 'info' | 'success' | 'error'

export interface RunEvent {
  seq: number
  at: string
  level: EventLevel
  step_id: number | null
  message: string
}

export interface RunProgress {
  phase: string
  current_step: number | null
  completed_steps: number
  total_steps: number
  percent: number
  updated_at: string
}

export type CheckSeverity = 'critical' | 'advisory'

export interface VerificationCheck {
  name: string
  severity: CheckSeverity
  passed: boolean
  detail: string
}

export interface RunVerification {
  verified: boolean
  checks: VerificationCheck[]
  checked_at: string
}

export interface MemoryRoundTrip {
  token: string
  query?: string
  saved_text: string
  saved_title?: string
  retrieved_texts?: string[]
  token_found: boolean
  content_match: boolean
  match: boolean
  checked_at: string
}

export interface TaskPlanResult {
  tool: string
  input?: string | null
  output: string
  round_trip?: MemoryRoundTrip | null
}

export interface ToolCallRecord {
  seq: number
  at: string
  tool: string
  input: string | null
  output: string | null
  status: 'ok' | 'failed'
  error: string | null
  task_id?: number | null
}

export interface TaskPlanStep {
  task_id: number
  id: string
  agent: string
  action: string
  tool: string
  status: StepStatus
  result: TaskPlanResult | null
  error: string | null
}

export interface AutonomyRun {
  run_id: string
  task: string
  agent: string
  status: RunStatus
  autonomy_target: string
  created_at: string
  plan: RunStep[]
  requires_approval: boolean
  approval: 'pending' | 'approved' | 'not_required'
  reflection: RunReflection | null
  handoff: RunHandoff | null
  phase?: string | null
  progress?: RunProgress | null
  events?: RunEvent[]
  event_seq?: number
  task_plan?: TaskPlanStep[] | null
  /** Real tool executions recorded by the backend, newest last. */
  tool_calls?: ToolCallRecord[] | null
  verification?: RunVerification | null
  mission_title?: string
  next_agent?: string
  started_at?: string | null
  finished_at?: string | null
  /** True when the backend has no executor attached to this run. */
  stale?: boolean
  /** Set only when `stale` is true; explains why the run stopped progressing. */
  stale_reason?: string | null
  stale_after_seconds?: number
  /** True while a live in-process engine task owns this run. */
  executing?: boolean
  recovered_at?: string | null
  recovery_reason?: string | null
}

export interface AutonomyRunCreateRequest {
  task: string
  agent?: string
  steps?: string[] | null
  requires_approval?: boolean
}

export interface MissionRunCreateRequest {
  task: string
  agent?: string
  next_agent?: string
}

export interface ListRunsResponse {
  runs: AutonomyRun[]
}

export interface MissionEventsResponse {
  run_id: string
  status: RunStatus
  phase: string | null
  progress: RunProgress | null
  events: RunEvent[]
  next_seq: number
}
