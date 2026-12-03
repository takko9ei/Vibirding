import { createUuid, isRequestId, requestIdHeader } from './requestId.ts'
import type {
  BatchWriteResult,
  DialogueRequest,
  DialogueResponse,
  DialogueWriteConfirmed,
  LifeListResponse,
  LifeListReviewRequest,
  LifeListSpeciesResponse,
  MediaUploadResponse,
  MemoReviewConfirmation,
  MemoReviewConfirmRequest,
  MemoReviewPreview,
  ObservationCreateRequest,
  ObservationDetail,
  ObservationListQuery,
  ObservationListResponse,
  ObservationUpdateRequest,
  OutingCreateRequest,
  OutingDetail,
  OutingSummary,
  ParseRequest,
  ParseResult,
  QuickMemoParseResult,
  SpeciesSearchResponse,
  UUID,
} from './types.ts'

interface ErrorPayload {
  detail?: unknown
  category?: unknown
}

const webUnavailable = '无法连接 Web 服务，请检查页面连接或服务是否已启动，再重试。'

export class ApiError extends Error {
  readonly status: number
  readonly detail: unknown

  constructor(status: number, detail: unknown, requestId?: string) {
    const message = typeof detail === 'string' ? detail : `请求失败（${status}）`
    super(requestId ? `${message} 请求 ID ${requestId}` : message)
    this.name = 'ApiError'
    this.status = status
    this.detail = detail
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers)
  const sentId = createUuid()
  headers.set(requestIdHeader, sentId)
  if (init?.body && !(init.body instanceof FormData)) {
    headers.set('Content-Type', 'application/json')
  }

  let response: Response
  try {
    response = await fetch(path, { ...init, headers })
  } catch {
    throw new ApiError(0, webUnavailable, sentId)
  }
  const serverId = response.headers.get(requestIdHeader)
  const requestId = isRequestId(serverId) ? serverId : sentId
  if (!response.ok) {
    let detail = response.status >= 500 ? webUnavailable : '请求未能完成，请检查操作后重试。'
    try {
      const payload = (await response.json()) as ErrorPayload | null
      if (isRequestId(serverId) && typeof payload?.detail === 'string' &&
          ['web', 'db', 'model'].some((category) => category === payload.category)) {
        detail = payload.detail
      }
    } catch {
      // A gateway can send an empty body or an HTML error page.
    }
    throw new ApiError(response.status, detail, requestId)
  }

  if (response.status === 204) {
    return undefined as T
  }
  try {
    return (await response.json()) as T
  } catch {
    throw new ApiError(502, 'Web 服务响应无法读取，请稍后重试。', requestId)
  }
}

function jsonBody(value: unknown): Pick<RequestInit, 'body'> {
  return { body: JSON.stringify(value) }
}

function observationPath(observationId: UUID): string {
  return `/api/observations/${encodeURIComponent(observationId)}`
}

export const apiClient = {
  uploadMedia(photo: File): Promise<MediaUploadResponse> {
    const body = new FormData()
    body.set('photo', photo)
    return request('/api/media', { method: 'POST', body })
  },

  parse(input: ParseRequest): Promise<ParseResult | QuickMemoParseResult | MemoReviewPreview> {
    return request('/api/parse', { method: 'POST', ...jsonBody(input) })
  },

  queryDialogue(input: DialogueRequest): Promise<DialogueResponse> {
    return request('/api/dialogue-query', {
      method: 'POST', signal: AbortSignal.timeout(25_000), ...jsonBody(input),
    })
  },

  confirmDialogueWrite(previewToken: string): Promise<DialogueWriteConfirmed> {
    return request('/api/dialogue-query/confirm', {
      method: 'POST', signal: AbortSignal.timeout(25_000),
      ...jsonBody({ preview_token: previewToken, confirmed: true }),
    })
  },

  cancelDialogueWrite(previewToken: string): Promise<{ status: 'cancelled' }> {
    return request('/api/dialogue-query/cancel', {
      method: 'POST', signal: AbortSignal.timeout(25_000), ...jsonBody({ preview_token: previewToken }),
    })
  },

  createObservations(input: ObservationCreateRequest): Promise<BatchWriteResult> {
    return request('/api/observations', {
      method: 'POST',
      signal: AbortSignal.timeout(30_000),
      ...jsonBody(input),
    })
  },

  confirmMemoReview(input: MemoReviewConfirmRequest): Promise<BatchWriteResult> {
    return request('/api/memo-reviews/confirmations', {
      method: 'POST',
      signal: AbortSignal.timeout(30_000),
      ...jsonBody(input),
    })
  },

  getMemoConfirmation(token: UUID, signal?: AbortSignal): Promise<MemoReviewConfirmation> {
    return request(`/api/memo-reviews/confirmations/${encodeURIComponent(token)}`, { signal })
  },

  listOutings(signal: AbortSignal): Promise<{ items: OutingSummary[] }> {
    return request('/api/outings', { signal })
  },

  getOuting(outingId: UUID, signal: AbortSignal): Promise<OutingDetail> {
    return request(`/api/outings/${encodeURIComponent(outingId)}`, { signal })
  },

  createOuting(input: OutingCreateRequest): Promise<OutingSummary> {
    return request('/api/outings', {
      method: 'POST',
      signal: AbortSignal.timeout(30_000),
      ...jsonBody(input),
    })
  },

  listObservations(query: ObservationListQuery = {}): Promise<ObservationListResponse> {
    const params = new URLSearchParams()
    Object.entries(query).forEach(([key, value]) => {
      if (value !== undefined && (value !== '' || key === 'cursor')) {
        params.set(key, String(value))
      }
    })
    const suffix = params.size ? `?${params.toString()}` : ''
    return request(`/api/observations${suffix}`)
  },

  getObservation(observationId: UUID): Promise<ObservationDetail> {
    return request(observationPath(observationId))
  },

  getLifeList(signal: AbortSignal): Promise<LifeListResponse> {
    return request('/api/life-list', { signal })
  },

  confirmLifeListReview(input: LifeListReviewRequest): Promise<{ confirmed_count: number }> {
    return request('/api/life-list/review/confirm', {
      method: 'POST',
      signal: AbortSignal.timeout(30_000),
      ...jsonBody(input),
    })
  },

  getLifeListSpecies(speciesId: UUID, signal: AbortSignal): Promise<LifeListSpeciesResponse> {
    return request(`/api/life-list/${encodeURIComponent(speciesId)}`, { signal })
  },

  updateObservation(
    observationId: UUID,
    input: ObservationUpdateRequest,
  ): Promise<ObservationDetail> {
    return request(observationPath(observationId), {
      method: 'PATCH',
      ...jsonBody(input),
    })
  },

  deleteObservation(observationId: UUID): Promise<void> {
    return request(observationPath(observationId), { method: 'DELETE' })
  },

  searchSpecies(query: string, limit = 20): Promise<SpeciesSearchResponse> {
    const params = new URLSearchParams({ q: query, limit: String(limit) })
    return request(`/api/species?${params.toString()}`)
  },
}

export type ApiClient = typeof apiClient
