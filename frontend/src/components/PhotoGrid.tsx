import { useRef } from 'react'
import type { DraftObservation, MediaUploadResponse, MemoReviewSource } from '../api/types.ts'

export interface LocalPhoto {
  localId: string
  name: string
  file: File | null
  previewUrl: string
  status: 'uploading' | 'success' | 'error'
  upload: MediaUploadResponse | null
  error: string | null
  canRetry: boolean
}

interface PhotoGridProps {
  photos: LocalPhoto[]
  drafts: DraftObservation[]
  disabled: boolean
  onFiles: (files: File[]) => void
  onRemove: (localId: string) => void
  onRetry: (localId: string) => void
  onAssignment: (mediaId: string, clientDraftId: string | null) => void
  tripAttachments?: boolean
  memoSource?: MemoReviewSource | null
  sourceLocked?: boolean
}

const photoStatuses = {
  matched: '已匹配',
  unmatched: '由照片生成草稿',
  ambiguous: '归属有歧义',
  unmapped: '物种未映射',
  unrecognized: '未识别出候选',
  failed: '识别失败',
}

function assignmentFor(photo: LocalPhoto, drafts: DraftObservation[]): string {
  const mediaId = photo.upload?.media_id
  if (!mediaId) return ''
  return drafts.find((draft) => draft.photo_ids.includes(mediaId))?.client_draft_id ?? ''
}

export function PhotoGrid({
  photos,
  tripAttachments = false,
  memoSource,
  sourceLocked = false,
  drafts,
  disabled,
  onFiles,
  onRemove,
  onRetry,
  onAssignment,
}: PhotoGridProps) {
  const inputRef = useRef<HTMLInputElement>(null)

  return (
    <div className="photo-field">
      {!sourceLocked && <input
        accept="image/jpeg,.jpg,.jpeg"
        aria-label="选择照片"
        className="visually-hidden"
        disabled={disabled}
        id="photo-input"
        multiple
        onChange={(event) => {
          onFiles(Array.from(event.target.files ?? []))
          event.target.value = ''
        }}
        ref={inputRef}
        tabIndex={-1}
        type="file"
      />}
      {!sourceLocked && <button
        className="photo-drop"
        disabled={disabled}
        onClick={() => inputRef.current?.click()}
        type="button"
      >
        <span className="photo-drop__icon" aria-hidden="true">
          +
        </span>
        <span>
          <strong>插入照片</strong>
          <small>可多选 · JPEG · 单张不超过 2 MB</small>
        </span>
      </button>}

      {photos.length > 0 && (
        <ul className="photo-grid" aria-label="待提交照片">
          {photos.map((photo) => {
            const initial = memoSource?.photos.find((item) => item.photo_id === photo.upload?.media_id)
            const initialDraft = memoSource?.draft_observations.find((item) => item.client_draft_id === initial?.client_draft_id)
            return (
              <li className={`photo-tile photo-tile--${photo.status}`} key={photo.localId}>
                <img alt={photo.name} src={photo.previewUrl} />
                <div className="photo-tile__body">
                  <strong title={photo.name}>{photo.name}</strong>
                  <span className="status-label" aria-live="polite">
                    {photo.status === 'uploading' && '上传中…'}
                    {photo.status === 'success' && '已上传'}
                    {photo.status === 'error' && `失败：${photo.error}`}
                  </span>
                  {photo.status === 'success' && tripAttachments && <span>出行附件</span>}
                  {initial && (
                    <div className="memo-photo-source">
                      <span>识别判定：{photoStatuses[initial.status]}</span>
                      {initial.species_label && (
                        <span>照片候选：{initial.species_label}{initial.confidence !== null && ` · ${Math.round(initial.confidence)}%`}</span>
                      )}
                      <span>初始归属：{initialDraft
                        ? `${initialDraft.species_label ?? '待确认物种'}（${initialDraft.client_draft_id}）`
                        : '未分配'}</span>
                      {initial.warning && <span>{initial.warning}</span>}
                    </div>
                  )}
                  {!tripAttachments && photo.status === 'success' && drafts.length > 0 && photo.upload && (
                    <label>
                      <span>照片归属</span>
                      <select
                        disabled={disabled}
                        onChange={(event) =>
                          onAssignment(photo.upload!.media_id, event.target.value || null)
                        }
                        value={assignmentFor(photo, drafts)}
                      >
                        <option value="">不写入任何草稿</option>
                        {drafts.map((draft, index) => (
                          <option key={draft.client_draft_id} value={draft.client_draft_id}>
                            {index + 1}. {draft.species_label || '待确认物种'}
                          </option>
                        ))}
                      </select>
                    </label>
                  )}
                  {!sourceLocked && <div className="photo-tile__actions">
                    {photo.status === 'error' && photo.canRetry && (
                      <button disabled={disabled} onClick={() => onRetry(photo.localId)} type="button">
                        重试
                      </button>
                    )}
                    <button disabled={disabled} onClick={() => onRemove(photo.localId)} type="button">
                      移除
                    </button>
                  </div>}
                </div>
              </li>
            )
          })}
        </ul>
      )}
    </div>
  )
}
