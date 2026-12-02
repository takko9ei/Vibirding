import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { apiClient } from '../api/client.ts'
import { createUuid } from '../api/requestId.ts'
import type { OutingCreateRequest, OutingDetail, OutingSummary } from '../api/types.ts'

const batchStatus: Record<string, string> = {
  completed: '已确认',
  partial: '部分成功',
  failed: '待续办',
}

function outingContext({ place, obs_date }: OutingSummary) {
  return [obs_date ?? '日期未知', place ?? '地点未知'].join(' · ')
}

function CreateOuting({ onCreated }: { onCreated: (id: string) => void }) {
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const previousRequest = useRef<OutingCreateRequest>(null)

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (saving) return
    const form = new FormData(event.currentTarget)
    const title = String(form.get('title') ?? '').trim()
    const place = String(form.get('place') ?? '').trim() || null
    const obs_date = String(form.get('obs_date') ?? '') || null
    if (!title) {
      setError('请填写经历名称。')
      return
    }

    const previous = previousRequest.current
    const outing_id = previous && previous.title === title && previous.place === place && previous.obs_date === obs_date
      ? previous.outing_id
      : createUuid()
    const request = { outing_id, title, place, obs_date }
    previousRequest.current = request
    setError('')
    setSaving(true)
    try {
      const created = await apiClient.createOuting(request)
      onCreated(created.outing_id)
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : '创建失败，请重试。')
    } finally {
      setSaving(false)
    }
  }

  return (
    <form className="panel outing-create" onSubmit={(event) => void submit(event)}>
      <h2>新建经历</h2>
      <div className="outing-create__fields">
        <label><span className="field-label">经历名称</span><input name="title" maxLength={120} required /></label>
        <label><span className="field-label">地点</span><input name="place" maxLength={200} /></label>
        <label><span className="field-label">出行日期</span><input name="obs_date" type="date" max="9999-12-31" /></label>
      </div>
      {error && <p className="error-box" role="alert">{error}</p>}
      <button className="button button--primary" type="submit" disabled={saving}>
        {saving ? '正在创建…' : '创建经历'}
      </button>
    </form>
  )
}

function OutingContents({ outing }: { outing: OutingDetail }) {
  return (
    <div className="outing-content">
      <section className="panel outing-section">
        <h3>本次物种（{outing.species.length}）</h3>
        {outing.species.length ? (
          <ul className="outing-list" aria-label="本次物种">
            {outing.species.map((species) => (
              <li key={species.species_id}>
                <Link to={`/observations?species_id=${species.species_id}`}>{species.canonical_chinese_name}</Link>
              </li>
            ))}
          </ul>
        ) : <p className="outing-empty">暂无已确认的规范物种。</p>}
      </section>

      <section className="panel outing-section">
        <h3>本次观察（{outing.observations.length}）</h3>
        {outing.observations.length ? (
          <ul className="outing-list outing-timeline" aria-label="本次观察">
            {outing.observations.map((observation) => (
              <li key={observation.observation_id}>
                <Link to={`/observations?observation_id=${observation.observation_id}`}>
                  {observation.species_label || '待确认物种'}
                </Link>
                <span>{observation.date_issue ? '日期未知' : observation.obs_date} · {observation.place ?? '地点未知'}</span>
              </li>
            ))}
          </ul>
        ) : <p className="outing-empty">暂无观察记录。</p>}
      </section>

      <section className="panel outing-section outing-section--memos">
        <h3>备忘与批次（{outing.memos.length} 篇）</h3>
        {outing.memos.length ? outing.memos.map((memo) => (
          <details className="memo-draft-source outing-memo" key={memo.memo_id}>
            <summary>查看原文 · {memo.sessions.length} 个确认批次</summary>
            <p className="outing-memo__text">{memo.raw_text}</p>
            <ul className="outing-list outing-batches">
              {memo.sessions.map((batch) => (
                <li key={batch.session_id}>
                  <strong>{batchStatus[batch.status] ?? batch.status} · {batch.photos.length} 张批次照片</strong>
                  {batch.photos.length > 0 && (
                    <div className="detail-photo-grid outing-batch-photos">
                      {batch.photos.map((photo) => (
                        <figure key={photo.media_id}>
                          <a href={photo.url} target="_blank" rel="noreferrer">
                            <img src={photo.url} alt={`查看原图：${photo.original_filename}`} />
                          </a>
                          <figcaption>{photo.original_filename}</figcaption>
                        </figure>
                      ))}
                    </div>
                  )}
                </li>
              ))}
            </ul>
          </details>
        )) : <p className="outing-empty">整理备忘后，可在确认时选取这趟经历。</p>}
      </section>
    </div>
  )
}

function OutingView({ id, onCreated }: { id: string | null; onCreated: (id: string) => void }) {
  const [result, setResult] = useState<{ items: OutingSummary[] } | OutingDetail>()
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    const load = id === null ? apiClient.listOutings(controller.signal) : apiClient.getOuting(id, controller.signal)
    void load.then((data) => {
      if (!controller.signal.aborted) setResult(data)
    }).catch((failure: unknown) => {
      if (!controller.signal.aborted) {
        setError(failure instanceof Error ? failure.message : '无法读取经历，请重试。')
      }
    })
    return () => controller.abort()
  }, [id, attempt])

  const view = (
    <div className="outing-view">
      {id !== null && <Link className="button button--secondary" to="/outings">返回经历列表</Link>}
      {error ? (
        <div className="error-box" role="alert">
          <p>{error}</p>
          <button className="button button--secondary" type="button" onClick={() => {
            setError('')
            setAttempt((current) => current + 1)
          }}>重试读取</button>
        </div>
      ) : !result ? <p role="status">正在读取经历…</p> : 'items' in result ? (
        <section className="panel outing-section">
          <h2>经历列表</h2>
          {result.items.length ? (
            <ul className="outing-list" aria-label="经历列表">
              {result.items.map((outing) => (
                <li key={outing.outing_id}>
                  <Link to={`/outings?outing_id=${outing.outing_id}`}>{outing.title}</Link>
                  <span>{outingContext(outing)}</span>
                </li>
              ))}
            </ul>
          ) : <p className="outing-empty">还没有经历。</p>}
        </section>
      ) : (
        <>
          <header className="outing-detail__heading">
            <h2>{result.title}</h2>
            <p>{outingContext(result)}</p>
          </header>
          <OutingContents outing={result} />
        </>
      )}
    </div>
  )

  return id === null ? (
    <div className="outing-index">
      {view}
      <CreateOuting onCreated={onCreated} />
    </div>
  ) : view
}

export function OutingsPage() {
  const [params, setParams] = useSearchParams()
  const id = params.get('outing_id')

  return (
    <section className="workspace outings-page" aria-labelledby="outings-title">
      <h1 id="outings-title">经历</h1>
      <OutingView key={id ?? 'list'} id={id} onCreated={(outingId) => setParams({ outing_id: outingId })} />
    </section>
  )
}
