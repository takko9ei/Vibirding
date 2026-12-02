export type UUID = string
export type ISODate = string
export type ISODateTime = string

export type DialogueReadKind = 'list_observations' | 'count_observations' | 'count_species'
export type DialogueSlot = 'place' | 'species_id' | 'outing_id'

export interface DialogueContinuation {
  question: string
  intent: {
    kind: DialogueReadKind
    time: { kind: string; date_from?: ISODate; date_to?: ISODate } | null
    place: string | null
    species: string | null
    group: 'raptors' | 'shorebirds' | null
    outing: { kind: 'latest' } | { kind: 'named'; title: string } | null
  }
  reference_date: ISODate
  selections: Partial<Record<DialogueSlot, string | null>>
}

export type DialogueRequest =
  | { question: string }
  | { continuation: DialogueContinuation; cursor?: string }
  | { selection_token: UUID; value: string }

export type DialogueWriteKind = `${'create' | 'update' | 'delete'}_${'observation' | 'outing'}`
export type DialogueWriteValues = Record<string, string | number | null>

export interface DialogueWritePreview {
  status: 'preview'
  preview_token: UUID
  kind: DialogueWriteKind
  target_id: UUID | null
  before: DialogueWriteValues
  after: DialogueWriteValues
  summary: DialogueWriteValues
}

export interface DialogueWriteConfirmed {
  status: 'confirmed'
  kind: DialogueWriteKind
  target_id: UUID
  executed_at: ISODateTime
}

export interface DialogueConditions {
  kind: DialogueReadKind
  timezone: 'Asia/Tokyo'
  reference_date: ISODate
  date_from: ISODate | null
  date_to: ISODate | null
  place: string | null
  place_kind: 'place' | 'region' | null
  species: string | null
  group_label: string | null
  outing: OutingSummary | null
}

export type DialogueResponse = {
  status: 'result'
  conditions: DialogueConditions
  observations: ObservationListResponse
  total: number | null
  continuation: DialogueContinuation
} | {
  status: 'clarification'
  slot: DialogueSlot
  candidates: { value: string; label: string; detail: string | null }[]
  continuation: DialogueContinuation
} | {
  status: 'write_clarification'
  slot: DialogueSlot | 'observation_id' | 'change_place' | 'change_species_id'
  candidates: { value: string; label: string; detail: string | null }[]
  selection_token: UUID
} | DialogueWritePreview

export interface MediaUploadResponse {
  media_id: UUID
  hash: string
  url: string
}

export interface DraftObservation {
  client_draft_id: string
  place: string | null
  obs_date: ISODate | null
  time_of_day: string | null
  count: number | null
  behavior: string | null
  raw_note: string
  species_label: string | null
  species_id: UUID | null
  confidence: number | null
  source: string
  flags: string[]
  photo_ids: UUID[]
  needs_confirmation: boolean
}

export interface PhotoDraft {
  photo_id: UUID
  client_draft_id: string
}

export interface ParseRequest {
  text: string
  media_ids: UUID[]
  mode?: 'quick_memo' | 'memo_review'
  reference_date?: ISODate
}

export interface ParseResult {
  draft_observations: DraftObservation[]
  unmatched_photos: PhotoDraft[]
  warnings: string[]
  job_status: 'completed'
}

export interface QuickMemoParseResult extends ParseResult {
  memo_status: 'parsed' | 'unparsed'
  raw_text: string
  trip: {
    place: string | null
    obs_date: ISODate | null
    time_of_day: string | null
    timezone: 'Asia/Tokyo'
    reference_date: ISODate
  }
  media_ids: UUID[]
}

export interface MemoSourceSpan {
  start: number
  end: number
}

export interface MemoReviewPhoto {
  photo_id: UUID
  url: string
  original_filename: string
  species_label: string | null
  confidence: number | null
  status: 'matched' | 'unmatched' | 'ambiguous' | 'unmapped' | 'unrecognized' | 'failed'
  client_draft_id: string | null
  warning: string | null
}

export interface MemoReviewSource extends Omit<QuickMemoParseResult, 'raw_text'> {
  mode: 'memo_review'
  excerpts: Record<string, MemoSourceSpan>
  context_sources: Partial<Record<'obs_date' | 'place' | 'time_of_day', MemoSourceSpan>>
  photos: MemoReviewPhoto[]
}

export interface MemoReviewPreview extends MemoReviewSource {
  raw_text: string
}

export type MemoReviewConfirmRequest = {
  confirmed: true
  client_token: UUID
  observations: DraftObservation[]
} & ({ preview: MemoReviewPreview; outing_id?: UUID | null } | { previous_token: UUID })

export interface MemoReviewConfirmation {
  client_token: UUID
  raw_text: string
  status: 'completed' | 'partial' | 'failed'
  source: MemoReviewSource
  observations: DraftObservation[]
  result: BatchWriteResult
  available_media_ids: UUID[]
  previous_token: UUID | null
  continued_by: UUID | null
}

export interface ObservationCreateRequest {
  text: string
  media_ids: UUID[]
  observations: DraftObservation[]
  confirmed: boolean
  client_token: UUID
}

export interface CreatedObservation {
  client_draft_id: string
  observation_id: UUID
}

export interface FailedObservation {
  client_draft_id: string
  reason: string
}

export interface BatchWriteResult {
  session_id: UUID
  created: CreatedObservation[]
  failed: FailedObservation[]
}

export interface ObservationSummary {
  observation_id: UUID
  timestamp: ISODateTime
  species_label: string | null
  species_id: UUID | null
  count: number | null
  place: string | null
  obs_date: ISODate | null
  time_of_day: string | null
  photo_count: number
  thumbnail_url: string | null
}

export interface ObservationPhoto {
  media_id: UUID
  url: string
  original_filename: string
  mime_type: string
  size_bytes: number
}

export interface OutingCreateRequest {
  outing_id: UUID
  title: string
  place?: string | null
  obs_date?: ISODate | null
}

export interface OutingSummary extends OutingCreateRequest {
  created_at: ISODateTime
  place: string | null
  obs_date: ISODate | null
}

export interface OutingDetail extends OutingSummary {
  memos: {
    memo_id: UUID
    raw_text: string
    sessions: {
      session_id: UUID
      created_at: ISODateTime
      status: string
      photos: ObservationPhoto[]
    }[]
  }[]
  observations: (ObservationSummary & { session_id: UUID; date_issue: 'missing' | 'invalid' | null })[]
  species: { species_id: UUID; canonical_chinese_name: string }[]
}

export interface ObservationSessionInfo {
  session_id: UUID
  created_at: ISODateTime
  raw_text: string
  status: string
}

export interface ObservationDetail extends ObservationSummary {
  version: number
  behavior: string | null
  raw_note: string
  confidence: number | null
  source: string
  flags: string[]
  photos: ObservationPhoto[]
  session: ObservationSessionInfo | null
}

export interface ObservationListResponse {
  items: ObservationSummary[]
  next_cursor: string | null
  has_more: boolean
}

export interface ObservationListQuery {
  limit?: number
  place?: string
  species?: string
  species_id?: UUID
  date_from?: ISODate
  date_to?: ISODate
  cursor?: string
}

export interface ObservationUpdateRequest {
  version: number
  place?: string | null
  obs_date?: ISODate | null
  time_of_day?: string | null
  species_label?: string | null
  species_id?: UUID | null
  count?: number | null
  behavior?: string | null
  raw_note?: string
  confidence?: number | null
  flags?: string[]
}

export interface SpeciesSearchItem {
  species_id: UUID
  canonical_chinese_name: string
  scientific_name: string | null
  aliases: string[]
}

export interface SpeciesSearchResponse {
  items: SpeciesSearchItem[]
}
export interface LifeListObservation {
  observation_id: UUID
  species_id: UUID | null
  species_label: string | null
  place: string | null
  obs_date: string | null
  timestamp: string
  identity_status: 'confirmed' | 'pending_review' | 'unmapped'
  unresolved_species_id: UUID | null
  date_issue: 'missing' | 'invalid' | null
}

export interface LifeListSpecies {
  species_id: UUID
  canonical_chinese_name: string
  scientific_name: string | null
  observation_count: number
  first_seen: LifeListObservation | null
  last_seen: LifeListObservation | null
}

export interface LifeListReviewTarget {
  observation_id: UUID
  version: number
}

export interface LifeListReviewGroup {
  species_id: UUID | null
  species_label: string
  observation_count: number
  observations: LifeListReviewTarget[]
}

export interface LifeListReviewRequest {
  species_id: UUID
  observations: LifeListReviewTarget[]
}

export interface LifeListResponse {
  species_count: number
  items: LifeListSpecies[]
  pending_review: LifeListObservation[]
  pending_review_groups: LifeListReviewGroup[]
  unmapped: LifeListObservation[]
  unknown_dates: LifeListObservation[]
}

export interface LifeListSpeciesResponse {
  species: LifeListSpecies
  observations: LifeListObservation[]
}
