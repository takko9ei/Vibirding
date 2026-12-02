import { useEffect, useMemo, useRef, useState } from 'react'
import { ApiError, apiClient, type ApiClient } from '../api/client.ts'
import { createUuid } from '../api/requestId.ts'
import type {
  BatchWriteResult, DraftObservation, MemoReviewConfirmRequest, MemoReviewPreview,
  ObservationCreateRequest, ObservationSummary, OutingSummary, ParseRequest, QuickMemoParseResult,
} from '../api/types.ts'
import { DraftCard } from '../components/DraftCard.tsx'
import { MemoDraftSource } from '../components/MemoDraftSource.tsx'
import { NoteEditor } from '../components/NoteEditor.tsx'
import { PhotoGrid, type LocalPhoto } from '../components/PhotoGrid.tsx'
import { WriteResultPanel } from '../components/WriteResultPanel.tsx'
import {
  clearQuickMemoDraft, loadQuickMemoDraft, memoConfirmationPath, saveQuickMemoDraft, tokyoDate,
  type PendingMemoReview,
} from './quickMemoDraft.ts'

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

function restoredPhotos(source: MemoReviewPreview['photos']): LocalPhoto[] {
  return source.map(({ photo_id, url, original_filename }) => ({
    localId: photo_id, name: original_filename, file: null, previewUrl: url,
    status: 'success', upload: { media_id: photo_id, hash: url.slice(7, -4), url },
    error: null, canRetry: false,
  }))
}

function setMemoConfirmationPath(token: string | null) {
  window.history.replaceState(window.history.state, '', memoConfirmationPath(token))
}

export function CapturePage({ client = apiClient }: CapturePageProps) {
  const [linkedToken] = useState(() => new URLSearchParams(window.location.search).get('memo_confirmation'))
  const [restoredMemo] = useState(() => {
    const stored = loadQuickMemoDraft()
    return !linkedToken || stored?.review?.request.client_token === linkedToken ? stored : null
  })
  const [recoveryToken, setRecoveryToken] = useState(restoredMemo?.review ? null : linkedToken)
  const [recoveryAttempt, setRecoveryAttempt] = useState(0)
  const [recovery, setRecovery] = useState<{ error: string | null } | null>(() =>
    recoveryToken ? { error: null } : null,
  )
  const [memoDate, setMemoDate] = useState(restoredMemo?.referenceDate ?? null)
  const [trip, setTrip] = useState<QuickMemoParseResult['trip'] | null>(() => {
    if (restoredMemo?.review) return restoredMemo.review.preview.trip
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
  const [phase, setPhase] = useState<WorkflowPhase>(restoredMemo?.pending || restoredMemo?.review ? 'preview' : 'input')
  const [drafts, setDrafts] = useState<DraftObservation[]>(
    restoredMemo?.review?.request.observations ?? restoredMemo?.pending?.observations ?? [],
  )
  const [warnings, setWarnings] = useState<string[]>([])
  const [parseError, setParseError] = useState<string | null>(null)
  const [confirmError, setConfirmError] = useState<string | null>(null)
  const [pendingConfirmation, setPendingConfirmation] = useState(restoredMemo?.pending ?? null)
  const [pendingReview, setPendingReview] = useState<PendingMemoReview | undefined>(restoredMemo?.review)
  const [reviewPreview, setReviewPreview] = useState(restoredMemo?.review?.preview ?? null)
  const [outingId, setOutingId] = useState(() => {
    const pending = restoredMemo?.review?.request
    return pending && 'outing_id' in pending ? pending.outing_id ?? '' : ''
  })
  const [outingOptions, setOutingOptions] = useState<{ items?: OutingSummary[]; error?: string }>({})
  const [outingAttempt, setOutingAttempt] = useState(0)
  const [reviewPreviousToken, setReviewPreviousToken] = useState(() => {
    const pending = restoredMemo?.review?.request
    return pending && 'previous_token' in pending ? pending.previous_token : null
  })
  const [reviewToken, setReviewToken] = useState(restoredMemo?.review?.request.client_token ?? null)
  const [continuedBy, setContinuedBy] = useState<string | null>(null)
  const [resumePending, setResumePending] = useState(false)
  const [resumeError, setResumeError] = useState<string | null>(null)
  const [previewIsStale, setPreviewIsStale] = useState(false)
  const [result, setResult] = useState<BatchWriteResult | null>(null)
  const [recentQuery, setRecentQuery] = useState<RecentQuery | null>(null)
  const photosRef = useRef(photos)

  useEffect(() => {
    if (!memoDate) return
    const saved = text || photos.length || pendingConfirmation || pendingReview
      ? saveQuickMemoDraft(text, memoDate, photos, pendingConfirmation, pendingReview)
      : clearQuickMemoDraft()
    const timer = window.setTimeout(() => setMemoStorageFailed(!saved), 0)
    return () => window.clearTimeout(timer)
  }, [text, memoDate, photos, pendingConfirmation, pendingReview])

  useEffect(() => {
    if (!recoveryToken) return
    const controller = new AbortController()
    client.getMemoConfirmation(recoveryToken, controller.signal).then((confirmation) => {
      if (controller.signal.aborted) return
      setReviewPreview({ ...confirmation.source, raw_text: confirmation.raw_text })
      setText(confirmation.raw_text)
      setPhotos(restoredPhotos(confirmation.source.photos))
      setDrafts(confirmation.observations)
      setReviewToken(confirmation.client_token)
      setContinuedBy(confirmation.continued_by)
      setResult(confirmation.result)
      setPhase('result')
      setRecovery(null)
    }).catch((error: unknown) => {
      if (!controller.signal.aborted) setRecovery({ error: errorMessage(error) })
    })
    return () => controller.abort()
  }, [client, recoveryAttempt, recoveryToken])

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
  const retryPending = pendingConfirmation !== null || pendingReview !== undefined
  const inputLocked = workflowPending || phase === 'result' || retryPending || recovery !== null
  const sourceLocked = reviewPreviousToken !== null
  const tripAttachments = memoDate !== null && reviewPreview === null
  const hasInput = text.trim().length > 0 || mediaIds.length > 0
  const canParse = hasInput && !uploadsPending && !inputLocked && !sourceLocked
  const queryLimit = !memoDate && photos.length === 0 ? recentLimit(text) : null
  const canConfirm = phase === 'preview' && !previewIsStale && !uploadsPending && drafts.length > 0
  const assignedMedia = new Set(drafts.flatMap((draft) => draft.photo_ids))
  const unassignedCount = mediaIds.filter((mediaId) => !assignedMedia.has(mediaId)).length
  const activeStep = phase === 'input' ? 0 : phase === 'parsing' ? 1 : 2
  const selectingOuting = reviewPreview !== null && !sourceLocked && phase === 'preview' && !retryPending

  useEffect(() => {
    if (!selectingOuting) return
    const controller = new AbortController()
    void client.listOutings(controller.signal).then(({ items }) => {
      if (!controller.signal.aborted) setOutingOptions({ items })
    }).catch((error: unknown) => {
      if (!controller.signal.aborted) setOutingOptions({ error: errorMessage(error) })
    })
    return () => controller.abort()
  }, [client, selectingOuting, outingAttempt])

  function reloadOutings() {
    setOutingOptions({})
    setOutingAttempt((attempt) => attempt + 1)
  }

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

  async function parseInput(mode?: ParseRequest['mode']) {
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
    const referenceDate = mode ? memoDate ?? tokyoDate() : null
    if (referenceDate) {
      setMemoDate(referenceDate)
      setMemoStorageFailed(!saveQuickMemoDraft(text, referenceDate, photos, null))
      setDrafts([])
      setWarnings([])
      setTrip(null)
      setReviewPreview(null)
      setPreviewIsStale(false)
    }
    try {
      const parsed = await client.parse({
        text,
        media_ids: mediaIds,
        ...(referenceDate ? { mode, reference_date: referenceDate } : {}),
      })
      setDrafts(parsed.draft_observations)
      setWarnings(parsed.warnings)
      if ('trip' in parsed) setTrip(parsed.trip)
      if ('mode' in parsed) setReviewPreview(parsed)
      setPreviewIsStale(false)
      setPhase('preview')
    } catch (error) {
      setParseError(errorMessage(error))
      setPhase(!mode && drafts.length > 0 ? 'preview' : 'input')
    }
  }

  function updateDraft(nextDraft: DraftObservation) {
    const shared = { place: nextDraft.place, obs_date: nextDraft.obs_date, time_of_day: nextDraft.time_of_day }
    const sharedTrip = trip && !reviewPreview ? trip : null
    if (sharedTrip) setTrip({ ...sharedTrip, ...shared })
    setDrafts((current) =>
      current.map((draft) =>
        draft.client_draft_id === nextDraft.client_draft_id ? nextDraft : sharedTrip ? { ...draft, ...shared } : draft,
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
    let write: () => Promise<BatchWriteResult>
    if (reviewPreview) {
      const request: MemoReviewConfirmRequest = pendingReview?.request ?? {
        confirmed: true, client_token: createUuid(), observations: drafts,
        ...(reviewPreviousToken ? { previous_token: reviewPreviousToken } : {
          preview: reviewPreview,
          ...(outingId ? { outing_id: outingId } : {}),
        }),
      }
      const pending = { preview: reviewPreview, request }
      setMemoStorageFailed(!saveQuickMemoDraft(text, reviewPreview.trip.reference_date, photos, null, pending))
      setPendingReview(pending)
      setReviewToken(request.client_token)
      setMemoConfirmationPath(request.client_token)
      write = () => client.confirmMemoReview(request)
    } else {
      const request: ObservationCreateRequest = pendingConfirmation ?? {
        text, media_ids: mediaIds, observations: drafts, confirmed: true, client_token: createUuid(),
      }
      if (memoDate) setMemoStorageFailed(!saveQuickMemoDraft(text, memoDate, photos, request))
      setPendingConfirmation(request)
      write = () => client.createObservations(request)
    }
    setPhase('confirming')
    setConfirmError(null)
    try {
      const writeResult = await write()
      if (memoDate || reviewPreview) {
        setMemoStorageFailed(!clearQuickMemoDraft())
        setMemoDate(null)
      }
      setPendingConfirmation(null)
      setPendingReview(undefined)
      setContinuedBy(null)
      setResult(writeResult)
      setPhase('result')
    } catch (error) {
      if (error instanceof ApiError && [400, 404, 409, 422].includes(error.status)) {
        setPendingConfirmation(null)
        if (reviewPreview) {
          setPendingReview(undefined)
          setReviewToken(reviewPreviousToken)
          setMemoConfirmationPath(reviewPreviousToken)
          setMemoStorageFailed(!(memoDate
            ? saveQuickMemoDraft(text, memoDate, photos, null)
            : clearQuickMemoDraft()))
        }
        setConfirmError(errorMessage(error))
      } else {
        const retry = '这批记录可能已提交。请在本页重试确认写入，系统会核对同一批次。'
        setConfirmError(error instanceof ApiError ? `${error.message} ${retry}` : retry)
      }
      setPhase('preview')
    }
  }

  async function resumeMemoReview() {
    if (!reviewToken || resumePending) return
    setResumePending(true)
    setResumeError(null)
    try {
      const confirmation = await client.getMemoConfirmation(reviewToken)
      if (confirmation.continued_by) {
        setContinuedBy(confirmation.continued_by)
        return
      }
      const failedIds = new Set(confirmation.result.failed.map((item) => item.client_draft_id))
      const available = new Set(confirmation.available_media_ids)
      setDrafts(confirmation.observations.filter((draft) => failedIds.has(draft.client_draft_id)).map((draft) => ({
        ...draft,
        photo_ids: [...new Set(draft.photo_ids.filter((id) => available.has(id)))],
      })))
      photos.forEach((photo) => { if (photo.file) URL.revokeObjectURL(photo.previewUrl) })
      setPhotos(restoredPhotos(confirmation.source.photos.filter((photo) => available.has(photo.photo_id))))
      setReviewPreviousToken(reviewToken)
      setRecoveryToken(null)
      setResult(null)
      setPhase('preview')
    } catch (error) {
      setResumeError(errorMessage(error))
    } finally {
      setResumePending(false)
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
    setRecoveryToken(null)
    setRecovery(null)
    setReviewPreview(null)
    setReviewPreviousToken(null)
    setOutingId('')
    setReviewToken(null)
    setContinuedBy(null)
    setResumeError(null)
    if (reviewToken || recoveryToken) setMemoConfirmationPath(null)
    setPhase('input')
  }

  function discardMemoPreview() {
    setDrafts([])
    setWarnings([])
    setTrip(null)
    setReviewPreview(null)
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
            disabled={inputLocked || sourceLocked}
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
            memoSource={!previewIsStale ? reviewPreview : null}
            sourceLocked={sourceLocked}
            onAssignment={assignPhoto}
            onFiles={addFiles}
            onRemove={removePhoto}
            onRetry={retryPhoto}
            photos={photos}
            tripAttachments={tripAttachments}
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

          {phase !== 'result' && !memoDate && !sourceLocked && !recovery && (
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
          {phase !== 'result' && queryLimit === null && !sourceLocked && !recovery && (text.trim() || memoDate) && (
            <button
              className={`button button--${tripAttachments ? 'primary' : 'secondary'}`}
              disabled={!canParse || !text.trim()}
              onClick={() => void parseInput('quick_memo')}
              type="button"
            >
              {phase === 'parsing' && memoDate ? '正在整理快速备忘…'
                : memoDate ? '重新整理快速备忘' : '整理快速备忘'}
            </button>
          )}
          {phase !== 'result' && queryLimit === null && !sourceLocked && !recovery && (text.trim() || memoDate) && (
            <button
              className={`button button--${reviewPreview ? 'primary' : 'secondary'}`}
              disabled={!canParse || !text.trim()}
              onClick={() => void parseInput('memo_review')}
              type="button"
            >
              {reviewPreview ? '重新整理备忘并核对来源' : '整理备忘并核对来源'}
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
          ) : recovery ? (
            recovery.error ? (
              <div className="error-box" role="alert">
                <strong>备忘确认读取失败</strong>
                <span>{recovery.error}</span>
                <button className="button button--secondary" onClick={() => {
                  setRecovery({ error: null })
                  setRecoveryAttempt((attempt) => attempt + 1)
                }} type="button">重试读取</button>
                <button className="button button--secondary" onClick={resetWorkspace} type="button">返回记一笔</button>
              </div>
            ) : <p role="status">正在读取备忘确认结果…</p>
          ) : phase === 'result' && result ? (
            <WriteResultPanel drafts={drafts} onReset={resetWorkspace} resetDisabled={resumePending} result={result}>
              {reviewPreview && reviewToken && (
                <div className="memo-result-actions">
                  {continuedBy ? (
                    <a href={memoConfirmationPath(continuedBy)}>查看续办结果</a>
                  ) : result.failed.length > 0 && (
                    <button className="button button--primary" disabled={resumePending}
                      onClick={() => void resumeMemoReview()} type="button">
                      {resumePending ? '正在读取失败项…' : '续办失败项'}
                    </button>
                  )}
                  {resumeError && <p className="error-box" role="alert">{resumeError}</p>}
                  <a href={memoConfirmationPath(reviewToken)}>本批确认结果链接</a>
                  <details className="memo-draft-source">
                    <summary>查看已提交的工作稿与来源</summary>
                    <ul>
                      {drafts.map((draft) => (
                        <li key={draft.client_draft_id}>
                          <strong>{draft.species_label ?? '待确认物种'}（{draft.client_draft_id}）</strong>
                          <p>{[draft.obs_date, draft.time_of_day, draft.place].filter(Boolean).join(' · ')}</p>
                          <p>{draft.raw_note}</p>
                          {draft.photo_ids.map((id, index) => {
                            const photo = reviewPreview.photos.find((item) => item.photo_id === id)
                            return <p key={`${id}-${index}`}>提交照片：{photo
                              ? <a href={photo.url}>{photo.original_filename}</a>
                              : '本备忘之外的照片'}</p>
                          })}
                          <MemoDraftSource draftId={draft.client_draft_id} preview={reviewPreview} />
                        </li>
                      ))}
                    </ul>
                  </details>
                </div>
              )}
            </WriteResultPanel>
          ) : drafts.length > 0 || (phase === 'preview' && warnings.length > 0) ? (
            <div className="preview-content">
              {sourceLocked && <p role="status">正在续办上一批失败项。原文及来源已保留。</p>}
              {trip && !sourceLocked && (
                <div className="trip-summary">
                  <strong>本次出行</strong>
                  <span>
                    {trip.obs_date ?? '日期待补'} · {trip.place ?? '地点待补'} · {trip.time_of_day ?? '时段待补'}
                    {' · '}{trip.timezone} · {mediaIds.length} 张{tripAttachments ? '出行附件' : '照片'}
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
                    memoSource={reviewPreview && <MemoDraftSource draftId={draft.client_draft_id} preview={reviewPreview} />}
                    onChange={updateDraft}
                    photos={photos}
                    tripAttachments={tripAttachments}
                  />
                ))}
              </div>

              {confirmError && (
                <div className="error-box" role="alert">
                  <strong>{retryPending ? '暂未收到写入结果' : '写入失败'}</strong>
                  <span>{confirmError}</span>
                </div>
              )}

              {drafts.length === 0 ? (
                <p>本次没有生成可确认的草稿。可补充文字描述后重新整理。</p>
              ) : (
                <div className={selectingOuting ? 'confirm-bar confirm-bar--outing' : 'confirm-bar'}>
                  {selectingOuting && (
                    <div className="outing-picker">
                      <label className="field-label" htmlFor="memo-outing">归入经历</label>
                      <select id="memo-outing" value={outingId} onChange={(event) => setOutingId(event.target.value)}>
                        <option value="">单独保存</option>
                        {outingOptions.items?.map((outing) => (
                          <option key={outing.outing_id} value={outing.outing_id}>
                            {[outing.title, outing.obs_date, outing.place].filter(Boolean).join(' · ')}
                          </option>
                        ))}
                      </select>
                      {outingOptions.error ? (
                        <div className="error-box" role="alert">
                          <span>{outingOptions.error}</span>
                          <button className="button button--secondary" type="button" onClick={reloadOutings}>重新读取经历</button>
                        </div>
                      ) : !outingOptions.items ? <span role="status">正在读取经历…</span> : (
                        outingOptions.items.length === 0 && (
                          <div className="confirm-bar__actions">
                            <a href="/outings" target="_blank" rel="noreferrer">创建经历</a>
                            <button className="button button--secondary" type="button" onClick={reloadOutings}>刷新经历</button>
                          </div>
                        )
                      )}
                    </div>
                  )}
                  <div>
                    <strong>即将写入 {drafts.length} 条记录</strong>
                    <span>
                      {tripAttachments ? `${unassignedCount} 张出行附件` : (
                        <>{assignedMedia.size} 张照片已归属
                          {unassignedCount > 0 && (reviewPreview
                            ? `，${unassignedCount} 张仍待分配` : `，${unassignedCount} 张仅保留在本批次`)}</>
                      )}
                    </span>
                  </div>
                  <div className="confirm-bar__actions">
                    {!sourceLocked && <button
                      className="button button--secondary"
                      disabled={inputLocked}
                      onClick={() => document.getElementById('observation-note')?.focus()}
                      type="button"
                    >
                      继续修改
                    </button>}
                    <button
                      className="button button--primary"
                      disabled={!canConfirm}
                      onClick={confirmWrite}
                      type="button"
                    >
                      {phase === 'confirming' ? '正在写入…' :
                        retryPending ? '重试确认写入' : `确认写入 ${drafts.length} 条`}
                    </button>
                  </div>
                  {reviewToken && <a href={memoConfirmationPath(reviewToken)}>本批确认结果链接</a>}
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
