import type { MemoReviewPreview, MemoSourceSpan } from '../api/types.ts'

const contextFields = [
  ['obs_date', '日期'],
  ['time_of_day', '时段'],
  ['place', '地点'],
] as const

export function MemoDraftSource({ preview, draftId }: { preview: MemoReviewPreview; draftId: string }) {
  const initial = preview.draft_observations.find((draft) => draft.client_draft_id === draftId)
  if (!initial) return null
  const excerpt = (span: MemoSourceSpan) => Array.from(preview.raw_text).slice(span.start, span.end).join('')
  const observationSpan = preview.excerpts[draftId]
  const photos = preview.photos.filter((photo) => photo.client_draft_id === draftId)

  return (
    <details className="memo-draft-source">
      <summary>查看候选来源</summary>
      {observationSpan && <p>原文片段：<q>{excerpt(observationSpan)}</q></p>}
      <ul>
        <li>初始物种候选：{initial.species_label ?? '待确认'}</li>
        {contextFields.map(([field, label]) => {
          const span = preview.context_sources[field]
          return <li key={field}>{label}：{initial[field] ?? '待确认'}{span && <> · 原文 <q>{excerpt(span)}</q></>}</li>
        })}
        {photos.map((photo) => (
          <li key={photo.photo_id}>初始归属照片：<a href={photo.url}>{photo.original_filename}</a></li>
        ))}
      </ul>
    </details>
  )
}
