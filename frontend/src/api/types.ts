export type UUID = string
export type ISODate = string
export type ISODateTime = string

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
  mode?: 'quick_memo'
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
