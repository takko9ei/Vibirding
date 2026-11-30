import { useEffect, useMemo, useRef, useState } from 'react'
import { ApiError, apiClient, type ApiClient } from '../api/client.ts'
import { createUuid } from '../api/requestId.ts'
import type { BatchWriteResult, DraftObservation, ObservationCreateRequest, ObservationSummary, QuickMemoParseResult } from '../api/types.ts'
import { DraftCard } from '../components/DraftCard.tsx'
import { NoteEditor } from '../components/NoteEditor.tsx'
import { PhotoGrid, type LocalPhoto } from '../components/PhotoGrid.tsx'
import { WriteResultPanel } from '../components/WriteResultPanel.tsx'
import { clearQuickMemoDraft, loadQuickMemoDraft, saveQuickMemoDraft, tokyoDate } from './quickMemoDraft.ts'

const steps = ['输入', '智能整理', '确认']
const maxPhotoBytes = 2 * 1024 * 1024

type WorkflowPhase = 'input' | 'parsing' | 'preview' | 'confirming' | 'result'
type RecentQuery =
  | { status: 'loading' }
  | { status: 'success'; items: ObservationSummary[] }
  | { status: 'error'; message: string }

function recentLimit(text: string) {
  const match = /^最近\s*([0-9]+)\s*条(?:\s*记录)?$/u.exec(text.trim())
  const limit = Number(match?.[1])
  return limit >= 1 && limit <= 100 ? limit : null
}

interface CapturePageProps {
  client?: ApiClient
}

function errorMessage(error: unknown): string {
  if (error instanceof Error) return error.message
  return '发生未知错误，请稍后重试。'
}

function validatePhoto(file: File): string | null {
  const extensionOkay = /\.(jpe?g)$/i.test(file.name)
  const mimeOkay = file.type === 'image/jpeg' || file.type === 'image/jpg'
  if (!extensionOkay || !mimeOkay) return '只接受 JPEG（.jpg / .jpeg）'
  if (file.size === 0) return '照片内容为空'
  if (file.size > maxPhotoBytes) return '超过 2 MiB 上限'
  return null
}

function localId(): string {
  return globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random()}`
}

function uniqueSuccessfulMedia(photos: LocalPhoto[]): string[] {
  return [
    ...new Set(
      photos.flatMap((photo) =>
        photo.status === 'success' && photo.upload ? [photo.upload.media_id] : [],
      ),
    ),
  ]
}

export function CapturePage({ client = apiClient }: CapturePageProps) {
  const [restoredMemo] = useState(loadQuickMemoDraft)
  const [memoDate, setMemoDate] = useState(restoredMemo?.referenceDate ?? null)
  const [trip, setTrip] = useState<QuickMemoParseResult['trip'] | null>(() => {
    const first = restoredMemo?.pending?.observations[0]
    return restoredMemo && first ? {
      place: first.place,
      obs_date: first.obs_date,
      time_of_day: first.time_of_day,
      timezone: 'Asia/Tokyo',
      reference_date: restoredMemo.referenceDate,
    } : null
  })
  const [memoStorageFailed, setMemoStorageFailed] = useState(false)
  const [text, setText] = useState(restoredMemo?.text ?? '')
  const [photos, setPhotos] = useState<LocalPhoto[]>(() =>
    (restoredMemo?.attachments ?? []).map(({ name, upload }, index) => ({
      localId: `${upload.media_id}-${index}`, name, file: null, previewUrl: upload.url,
      status: 'success', upload, error: null, canRetry: false,
    })),
  )
  const [phase, setPhase] = useState<WorkflowPhase>(restoredMemo?.pending ? 'preview' : 'input')
  const [drafts, setDrafts] = useState<DraftObservation[]>(restoredMemo?.pending?.observations ?? [])
  const [warnings, setWarnings] = useState<string[]>([])
  const [parseError, setParseError] = useState<string | null>(null)
  const [confirmError, setConfirmError] = useState<string | null>(null)
  const [pendingConfirmation, setPendingConfirmation] = useState(restoredMemo?.pending ?? null)
  const [previewIsStale, setPreviewIsStale] = useState(false)
  const [result, setResult] = useState<BatchWriteResult | null>(null)
  const [recentQuery, setRecentQuery] = useState<RecentQuery | null>(null)
  const photosRef = useRef(photos)

  useEffect(() => {
    if (!memoDate) return
    const saved = text || photos.length || pendingConfirmation
      ? saveQuickMemoDraft(text, memoDate, photos, pendingConfirmation)
      : clearQuickMemoDraft()
    const timer = window.setTimeout(() => setMemoStorageFailed(!saved), 0)
    return () => window.clearTimeout(timer)
  }, [text, memoDate, photos, pendingConfirmation])

  useEffect(() => {
    photosRef.current = photos
  }, [photos])

  useEffect(
    () => () => {
      photosRef.current.forEach((photo) => { if (photo.file) URL.revokeObjectURL(photo.previewUrl) })
    },
    [],
  )

  const mediaIds = useMemo(() => uniqueSuccessfulMedia(photos), [photos])
  const uploadsPending = photos.some((photo) => photo.status === 'uploading')
  const workflowPending = phase === 'parsing' || phase === 'confirming' || recentQuery?.status === 'loading'
  const inputLocked = workflowPending || phase === 'result' || pendingConfirmation !== null
  const hasInput = text.trim().length > 0 || mediaIds.length > 0
  const canParse = hasInput && !uploadsPending && !inputLocked
  const queryLimit = !memoDate && photos.length === 0 ? recentLimit(text) : null
  const canConfirm = phase === 'preview' && !previewIsStale && !uploadsPending && drafts.length > 0
  const assignedMedia = new Set(drafts.flatMap((draft) => draft.photo_ids))
  const unassignedCount = mediaIds.filter((mediaId) => !assignedMedia.has(mediaId)).length
  const activeStep = phase === 'input' ? 0 : phase === 'parsing' ? 1 : 2

  function markSourceChanged() {
    if (phase === 'preview' || phase === 'confirming') setPreviewIsStale(true)
    setParseError(null)
    setRecentQuery(null)
  }

  async function uploadPhoto(photo: LocalPhoto) {
    if (!photo.file) return
    try {
      const upload = await client.uploadMedia(photo.file)
      setPhotos((current) =>
        current.map((item) =>
          item.localId === photo.localId
            ? { ...item, status: 'success', upload, error: null, canRetry: false }
            : item,
        ),
      )
    } catch (error) {
      setPhotos((current) =>
        current.map((item) =>
          item.localId === photo.localId
            ? {
                ...item,
                status: 'error',
                upload: null,
                error: errorMessage(error),
                canRetry: true,
              }
            : item,
        ),
      )
    }
  }

  function addFiles(files: File[]) {
    if (!files.length) return
    markSourceChanged()
    const newPhotos = files.map<LocalPhoto>((file) => {
      const validationError = validatePhoto(file)
      return {
        localId: localId(),
        name: file.name,
        file,
        previewUrl: URL.createObjectURL(file),
        status: validationError ? 'error' : 'uploading',
        upload: null,
        error: validationError,
        canRetry: false,
      }
    })
    setPhotos((current) => [...current, ...newPhotos])
    newPhotos
      .filter((photo) => photo.status === 'uploading')
      .forEach((photo) => void uploadPhoto(photo))
  }

  function removePhoto(photoId: string) {
    const target = photos.find((photo) => photo.localId === photoId)
    if (!target) return
    markSourceChanged()
    if (target.file) URL.revokeObjectURL(target.previewUrl)
    setPhotos((current) => current.filter((photo) => photo.localId !== photoId))
    if (target.upload) {
      setDrafts((current) =>
        current.map((draft) => ({
          ...draft,
          photo_ids: draft.photo_ids.filter((mediaId) => mediaId !== target.upload!.media_id),
        })),
      )
    }
    clearMemoIfEmpty(text, photos.length - 1)
  }

  function retryPhoto(photoId: string) {
    const target = photos.find((photo) => photo.localId === photoId)
    if (!target) return
    markSourceChanged()
    setPhotos((current) =>
      current.map((photo) =>
        photo.localId === photoId
          ? { ...photo, status: 'uploading', error: null, canRetry: false }
          : photo,
      ),
    )
    void uploadPhoto(target)
  }

  async function parseInput(quickMemo = false) {
    if (!canParse) return
    if (queryLimit !== null) {
      setPhase('input')
      setDrafts([])
      setWarnings([])
      setPreviewIsStale(false)
      setRecentQuery({ status: 'loading' })
      try {
        const { items } = await client.listObservations({ limit: queryLimit })
        setRecentQuery({ status: 'success', items })
      } catch (error) {
        setRecentQuery({ status: 'error', message: errorMessage(error) })
      }
      return
    }
    setPhase('parsing')
    setParseError(null)
    setConfirmError(null)
    const referenceDate = quickMemo ? memoDate ?? tokyoDate() : null
    if (referenceDate) {
      setMemoDate(referenceDate)
      setMemoStorageFailed(!saveQuickMemoDraft(text, referenceDate, photos, null))
      setDrafts([])
      setWarnings([])
      setTrip(null)
      setPreviewIsStale(false)
    }
    try {
      const parsed = await client.parse({
        text,
        media_ids: mediaIds,
        ...(referenceDate ? { mode: 'quick_memo', reference_date: referenceDate } : {}),
      })
      setDrafts(parsed.draft_observations)
      setWarnings(parsed.warnings)
      if ('trip' in parsed) setTrip(parsed.trip)
      setPreviewIsStale(false)
      setPhase('preview')
    } catch (error) {
      setParseError(errorMessage(error))
      setPhase(!quickMemo && drafts.length > 0 ? 'preview' : 'input')
    }
  }

  function updateDraft(nextDraft: DraftObservation) {
    const shared = { place: nextDraft.place, obs_date: nextDraft.obs_date, time_of_day: nextDraft.time_of_day }
    if (trip) setTrip({ ...trip, ...shared })
    setDrafts((current) =>
      current.map((draft) =>
        draft.client_draft_id === nextDraft.client_draft_id ? nextDraft : trip ? { ...draft, ...shared } : draft,
      ),
    )
    setConfirmError(null)
  }

  function assignPhoto(mediaId: string, clientDraftId: string | null) {
    setDrafts((current) =>
      current.map((draft) => {
        const withoutPhoto = draft.photo_ids.filter((photoId) => photoId !== mediaId)
        return draft.client_draft_id === clientDraftId
          ? { ...draft, photo_ids: [...withoutPhoto, mediaId] }
          : { ...draft, photo_ids: withoutPhoto }
      }),
    )
    setConfirmError(null)
  }

  async function confirmWrite() {
    if (!canConfirm) return
    const request: ObservationCreateRequest = pendingConfirmation ?? {
      text,
      media_ids: mediaIds,
      observations: drafts,
      confirmed: true,
      client_token: createUuid(),
    }
    if (memoDate) {
      setMemoStorageFailed(!saveQuickMemoDraft(text, memoDate, photos, request))
    }
    setPendingConfirmation(request)
    setPhase('confirming')
    setConfirmError(null)
    try {
      const writeResult = await client.createObservations(request)
      if (memoDate) {
        setMemoStorageFailed(!clearQuickMemoDraft())
        setMemoDate(null)
      }
      setPendingConfirmation(null)
      setResult(writeResult)
      setPhase('result')
    } catch (error) {
      if (error instanceof ApiError && [400, 404, 409, 422].includes(error.status)) {
        setPendingConfirmation(null)
        setConfirmError(errorMessage(error))
      } else {
        const retry = '这批记录可能已提交。请在本页重试确认写入，系统会核对同一批次。'
        setConfirmError(error instanceof ApiError ? `${error.message} ${retry}` : retry)
      }
      setPhase('preview')
    }
  }

  function resetWorkspace() {
    photos.forEach((photo) => { if (photo.file) URL.revokeObjectURL(photo.previewUrl) })
    setText('')
    setPhotos([])
    setDrafts([])
    setWarnings([])
    setParseError(null)
    setConfirmError(null)
    setPreviewIsStale(false)
    setTrip(null)
    setResult(null)
    setPhase('input')
  }

  function discardMemoPreview() {
    setDrafts([])
    setWarnings([])
    setTrip(null)
    setConfirmError(null)
    setPreviewIsStale(false)
    setPhase('input')
    document.getElementById('observation-note')?.focus()
  }

  function clearMemoIfEmpty(nextText: string, photoCount: number) {
    if (!memoDate || nextText || photoCount) return
    setMemoStorageFailed(!clearQuickMemoDraft())
    setMemoDate(null)
    discardMemoPreview()
  }

  return (
    <section className="workspace" aria-labelledby="capture-title">
      <div className="page-heading">
        <div>
          <p className="eyebrow">FIELD NOTE / 01</p>
          <h1 id="capture-title">记下刚才看到的鸟</h1>
        </div>
        <ol className="steps" aria-label="记录步骤">
          {steps.map((step, index) => (
            <li
              aria-current={index === activeStep ? 'step' : undefined}
              className={index === activeStep ? 'steps__item steps__item--active' : 'steps__item'}
              key={step}
            >
              <span>{index + 1}</span>
              {step}
            </li>
          ))}
        </ol>
      </div>

      <div className="capture-grid">
        <section className="panel panel--yellow note-panel" aria-labelledby="note-title">
          <div className="panel__heading">
            <div>
              <p className="eyebrow">RAW NOTE</p>
              <h2 id="note-title">今天看到了什么？</h2>
            </div>
            <span className="number-stamp">01</span>
          </div>

          <NoteEditor
            disabled={inputLocked}
            onChange={(value) => {
              setText(value)
              markSourceChanged()
              clearMemoIfEmpty(value, photos.length)
            }}
            value={text}
          />
          <PhotoGrid
            disabled={inputLocked}
            drafts={phase === 'preview' || phase === 'confirming' ? drafts : []}
            onAssignment={assignPhoto}
            onFiles={addFiles}
            onRemove={removePhoto}
            onRetry={retryPhoto}
            photos={photos}
            tripAttachments={memoDate !== null}
          />

          {parseError && (
            <div className="error-box" role="alert">
              <strong>整理失败</strong>
              <span>{parseError}</span>
            </div>
          )}
          {previewIsStale && (
            <div className="warning-box" role="status">
              <strong>输入已改变</strong>
              <span>请重新整理后再确认写入，照片无需重新上传。</span>
            </div>
          )}
          {memoStorageFailed && (
            <p className="warning-box" role="status">浏览器无法更新备忘恢复副本。原文仍在当前页面。</p>
          )}

          {phase !== 'result' && !memoDate && (
            <button className="button button--primary" disabled={!canParse} onClick={() => void parseInput()} type="button">
              {queryLimit !== null
                ? recentQuery?.status === 'loading' ? '正在查询…' : '查询最近记录'
                : phase === 'parsing'
                ? '正在智能整理…'
                : drafts.length > 0
                  ? '重新整理观察笔记'
                  : '整理观察笔记'}
              {phase !== 'parsing' && <span aria-hidden="true">→</span>}
            </button>
          )}
          {phase !== 'result' && queryLimit === null && (text.trim() || memoDate) && (
            <button
              className={`button button--${memoDate ? 'primary' : 'secondary'}`}
              disabled={!canParse || !text.trim()}
              onClick={() => void parseInput(true)}
              type="button"
            >
              {phase === 'parsing' && memoDate ? '正在整理快速备忘…'
                : memoDate ? '重新整理快速备忘' : '整理快速备忘'}
            </button>
          )}
        </section>

        <section className="panel preview-panel" aria-labelledby="preview-title">
          <div className="panel__heading">
            <div>
              <p className="eyebrow">PREVIEW</p>
              <h2 id="preview-title">{recentQuery ? '最近记录' : '确认观察记录'}</h2>
            </div>
            {!recentQuery && <span className="count-badge">{drafts.length} 条草稿</span>}
          </div>

          {recentQuery ? (
            <div className="recent-query" aria-live="polite">
              {recentQuery.status === 'loading' && <p>正在读取最近记录…</p>}
              {recentQuery.status === 'error' && (
                <div className="error-box" role="alert">
                  <strong>最近记录读取失败</strong>
                  <span>{recentQuery.message} 请再次点击“查询最近记录”重试。</span>
                </div>
              )}
              {recentQuery.status === 'success' && (recentQuery.items.length ? (
                <ul>
                  {recentQuery.items.map((item) => (
                    <li key={item.observation_id}>
                      <strong>{item.species_label ?? '待确认物种'}</strong>
                      <span>{item.obs_date ?? '未记录日期'} · {item.place ?? '未记录地点'}</span>
                      {item.count !== null && <span>{item.count} 只</span>}
                    </li>
                  ))}
                </ul>
              ) : <p>还没有观察记录</p>)}
            </div>
          ) : phase === 'result' && result ? (
            <WriteResultPanel drafts={drafts} onReset={resetWorkspace} result={result} />
          ) : drafts.length > 0 || (phase === 'preview' && warnings.length > 0) ? (
            <div className="preview-content">
              {trip && (
                <div className="trip-summary">
                  <strong>本次出行</strong>
                  <span>
                    {trip.obs_date ?? '日期待补'} · {trip.place ?? '地点待补'} · {trip.time_of_day ?? '时段待补'}
                    {' · '}{trip.timezone} · {mediaIds.length} 张出行附件
                  </span>
                  <button
                    className="button button--secondary"
                    disabled={inputLocked}
                    onClick={discardMemoPreview}
                    type="button"
                  >
                    撤销整理
                  </button>
                </div>
              )}
              {warnings.length > 0 && (
                <div className="warning-list" role="status">
                  <strong>整理提示</strong>
                  <ul>
                    {warnings.map((warning, index) => (
                      <li key={`${index}-${warning}`}>
                        {warning.replace(/^照片 ([0-9a-f-]{36})：/u, (prefix, id: string) => {
                          const photoIndex = mediaIds.indexOf(id)
                          return photoIndex < 0 ? prefix : `第 ${photoIndex + 1} 张照片：`
                        })}
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              <div className="draft-list">
                {drafts.map((draft, index) => (
                  <DraftCard
                    disabled={inputLocked}
                    draft={draft}
                    index={index}
                    key={draft.client_draft_id}
                    onChange={updateDraft}
                    photos={photos}
                    tripAttachments={memoDate !== null}
                  />
                ))}
              </div>

              {confirmError && (
                <div className="error-box" role="alert">
                  <strong>{pendingConfirmation ? '暂未收到写入结果' : '写入失败'}</strong>
                  <span>{confirmError}</span>
                </div>
              )}

              {drafts.length === 0 ? (
                <p>本次没有生成可确认的草稿。可补充文字描述后重新整理。</p>
              ) : (
                <div className="confirm-bar">
                  <div>
                    <strong>即将写入 {drafts.length} 条记录</strong>
                    <span>
                      {memoDate ? `${unassignedCount} 张出行附件` : (
                        <>{assignedMedia.size} 张照片已归属
                          {unassignedCount > 0 ? `，${unassignedCount} 张仅保留在本批次` : ''}</>
                      )}
                    </span>
                  </div>
                  <div className="confirm-bar__actions">
                    <button
                      className="button button--secondary"
                      disabled={inputLocked}
                      onClick={() => document.getElementById('observation-note')?.focus()}
                      type="button"
                    >
                      继续修改
                    </button>
                    <button
                      className="button button--primary"
                      disabled={!canConfirm}
                      onClick={confirmWrite}
                      type="button"
                    >
                      {phase === 'confirming' ? '正在写入…' :
                        pendingConfirmation ? '重试确认写入' : `确认写入 ${drafts.length} 条`}
                    </button>
                  </div>
                </div>
              )}
            </div>
          ) : phase === 'parsing' ? (
            <div className="empty-state empty-state--busy" aria-live="polite">
              <span className="empty-state__mark" aria-hidden="true">✦</span>
              {memoDate ? <h3>正在拆分快速备忘</h3> : (
                <>
                  <h3>正在拆分笔记与匹配照片</h3>
                  <p>图片较多时可能需要几十秒，请保持这个页面打开。</p>
                </>
              )}
            </div>
          ) : (
            <div className="empty-state">
              <span className="empty-state__mark" aria-hidden="true">✦</span>
              <h3>整理结果会出现在这里</h3>
              <p>写下地点、鸟种、数量或行为，也可以只放照片。</p>
              <div className="empty-state__tags" aria-hidden="true">
                <span>文字拆分</span>
                <span>照片匹配</span>
                <span>确认后写入</span>
              </div>
            </div>
          )}
        </section>
      </div>
    </section>
  )
}
