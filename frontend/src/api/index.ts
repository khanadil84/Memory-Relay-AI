import { api } from './client'
import type {
  AiHealth,
  AutonomyRun,
  AutonomyRunCreateRequest,
  CreateHandoffResponse,
  GeniffyConfig,
  HandoffCreateRequest,
  HealthInfo,
  ListMemoriesResponse,
  ListRunsResponse,
  MissionEventsResponse,
  MissionPlan,
  MissionRunCreateRequest,
  RetrieveHandoffsResponse,
  RootInfo,
  SaveMemoryResponse,
  SearchMemoriesResponse,
} from './types'

export const systemApi = {
  root: () => api.get<RootInfo>('/'),
  health: () => api.get<HealthInfo>('/health'),
  geniffyConfig: () => api.get<GeniffyConfig>('/api/geniffy/config'),
  aiHealth: () => api.get<AiHealth>('/api/ai/health'),
}

export const memoryApi = {
  list: (limit = 10) => api.get<ListMemoriesResponse>(`/api/memories?limit=${limit}`),
  save: (content: string, metadata: Record<string, unknown> = {}) =>
    api.post<SaveMemoryResponse>('/api/memories', { content, metadata }),
  search: (query: string, limit = 5) =>
    api.post<SearchMemoriesResponse>('/api/memories/search', { query, limit }),
}

export const handoffApi = {
  create: (handoff: HandoffCreateRequest) =>
    api.post<CreateHandoffResponse>('/api/handoffs', handoff),
  retrieve: (query: string, limit = 5) =>
    api.get<RetrieveHandoffsResponse>(
      `/api/handoffs/retrieve?query=${encodeURIComponent(query)}&limit=${limit}`,
    ),
}

export const runApi = {
  list: () => api.get<ListRunsResponse>('/api/autonomy/runs'),
  get: (runId: string) => api.get<AutonomyRun>(`/api/autonomy/runs/${runId}`),
  create: (request: AutonomyRunCreateRequest) =>
    api.post<AutonomyRun>('/api/autonomy/runs', request),
  /** One-button autonomous mission: creates the run and starts execution. */
  runMission: (request: MissionRunCreateRequest) =>
    api.post<AutonomyRun>('/api/missions/run', request),
  /** Starts autonomous execution of an existing standard-plan run. */
  start: (runId: string) =>
    api.post<AutonomyRun>(`/api/autonomy/runs/${runId}/run`),
  /** Incremental live progress feed with a `since` sequence cursor. */
  events: (runId: string, since = 0) =>
    api.get<MissionEventsResponse>(
      `/api/autonomy/runs/${runId}/events?since=${since}`,
    ),
  updateStep: (runId: string, stepId: number, status: string) =>
    api.patch<AutonomyRun>(`/api/autonomy/runs/${runId}/steps/${stepId}`, { status }),
  approve: (runId: string) =>
    api.post<AutonomyRun>(`/api/autonomy/runs/${runId}/approve`),
  reflect: (runId: string, summary: string, verified: boolean) =>
    api.post<AutonomyRun>(`/api/autonomy/runs/${runId}/reflect`, {
      summary,
      verified,
    }),
  handoff: (runId: string, nextAgent: string, context: string) =>
    api.post<AutonomyRun>(`/api/autonomy/runs/${runId}/handoff`, {
      next_agent: nextAgent,
      context,
    }),
  /** Releases a confirmed-stale run (422 for healthy or non-running runs). */
  recover: (runId: string) =>
    api.post<AutonomyRun>(`/api/autonomy/runs/${runId}/recover`),
}

export const aiApi = {
  plan: (task: string) => api.post<MissionPlan>('/api/ai/plan', { task }),
}
