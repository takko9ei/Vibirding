import type {
  MediaUploadResponse, MemoReviewConfirmRequest, MemoReviewPreview, ObservationCreateRequest,
} from '../api/types.ts'
import type { LocalPhoto } from '../components/PhotoGrid.tsx'

const storageKey = 'vibirding.quick-memo.v1'

interface MemoDraft {
  text: string
  referenceDate: string
  attachments: { name: string; upload: MediaUploadResponse }[]
  pending: ObservationCreateRequest | null
  review?: PendingMemoReview
}

export interface PendingMemoReview {
  preview: MemoReviewPreview
  request: MemoReviewConfirmRequest
}

export function loadQuickMemoDraft(): MemoDraft | null {
  try {
    const stored = localStorage.getItem(storageKey)
    if (stored === null) return null
    const draft = JSON.parse(stored) as MemoDraft | null
    if (!draft || typeof draft.text !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(draft.referenceDate)
      || !Array.isArray(draft.attachments)) return null
    return draft
  } catch {
    return null
  }
}

export function saveQuickMemoDraft(
  text: string,
  referenceDate: string,
  photos: LocalPhoto[],
  pending: ObservationCreateRequest | null,
  review?: PendingMemoReview,
) {
  try {
    const attachments = photos.flatMap(({ name, upload }) => upload ? [{ name, upload }] : [])
    localStorage.setItem(storageKey, JSON.stringify({ text, referenceDate, attachments, pending, review }))
    return true
  } catch {
    return false
  }
}

export function memoConfirmationPath(token: string | null) {
  const url = new URL(window.location.href)
  if (token) url.searchParams.set('memo_confirmation', token)
  else url.searchParams.delete('memo_confirmation')
  return `${url.pathname}${url.search}${url.hash}`
}

export function clearQuickMemoDraft() {
  try {
    localStorage.removeItem(storageKey)
    return true
  } catch {
    return false
  }
}

export function tokyoDate() {
  const parts = new Intl.DateTimeFormat('en', {
    timeZone: 'Asia/Tokyo', year: 'numeric', month: '2-digit', day: '2-digit',
  }).formatToParts(new Date())
  return ['year', 'month', 'day'].map((type) => parts.find((part) => part.type === type)?.value).join('-')
}
