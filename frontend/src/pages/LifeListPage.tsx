import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { ApiError, apiClient } from '../api/client.ts'
import type { LifeListObservation, LifeListReviewGroup, LifeListSpecies } from '../api/types.ts'

function useLifeListData<T>(load: (signal: AbortSignal) => Promise<T>) {
  const [result, setResult] = useState<T>()
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    void load(controller.signal).then((data) => {
      if (!controller.signal.aborted) setResult(data)
    }).catch((failure: unknown) => {
      if (!controller.signal.aborted) {
        setError(failure instanceof Error ? failure.message : '无法读取生涯清单，请稍后重试。')
      }
    })
    return () => controller.abort()
  }, [load, attempt])

  return {
    result, error,
    retry() {
      setError('')
      setResult(undefined)
      setAttempt((previous) => previous + 1)
    },
  }
}

function Loading({ error, retry }: { error: string, retry: () => void }) {
  return error ? (
    <div className="panel">
      <p role="alert">{error}</p>
      <button className="button button--secondary" type="button" onClick={retry}>重试</button>
    </div>
  ) : <p role="status">正在读取…</p>
}

function observationUrl(observation: LifeListObservation) {
  return `/observations?${new URLSearchParams({ observation_id: observation.observation_id })}`
}

function speciesUrl(speciesId: string, showList = false) {
  const params = new URLSearchParams({ species_id: speciesId })
  if (showList) params.set('view', 'list')
  return `/life-list?${params}`
}

function Sightings({ observations, explainDates = false }: {
  observations: LifeListObservation[]
  explainDates?: boolean
}) {
  if (observations.length === 0) return <p className="muted">暂无记录。</p>
  return (
    <ul className="life-list__sightings">
      {observations.map((observation) => (
        <li key={observation.observation_id}>
          <Link to={observationUrl(observation)}>{observation.species_label || '未填写物种标签'}</Link>
          <span>
            {observation.date_issue === 'invalid' && `日期无效（${observation.obs_date}）`}
            {observation.date_issue === 'missing' && '缺少观测日期'}
            {observation.date_issue === null && <time dateTime={observation.obs_date ?? undefined}>{observation.obs_date}</time>}
            {observation.place && ` · ${observation.place}`}
          </span>
          {observation.unresolved_species_id && (
            <small>名录中找不到提交的物种 ID {observation.unresolved_species_id}</small>
          )}
          {explainDates && (
            <small>{observation.identity_status === 'confirmed'
              ? '身份已确认，仍计入种数。'
              : observation.identity_status === 'pending_review'
                ? '身份待复核，不计种。'
                : '无法映射到规范物种，不计种。'}</small>
          )}
        </li>
      ))}
    </ul>
  )
}

function SightingsRange({ species }: { species: LifeListSpecies }) {
  return (
    <dl className="life-list__range">
      {([['首见', species.first_seen], ['最近', species.last_seen]] as const).map(([label, observation]) => (
        <div key={label}>
          <dt>{label}</dt>
          <dd>{observation
            ? <Link to={observationUrl(observation)}>{observation.obs_date}</Link>
            : '暂无有效日期'}</dd>
        </div>
      ))}
    </dl>
  )
}

type ListPosition = { speciesId: string, scrollY: number }

function LifeListOverview({ focusId, position, remember }: {
  focusId: string | null
  position: ListPosition | null
  remember: (speciesId: string) => void
}) {
  const { result, error, retry } = useLifeListData(apiClient.getLifeList)
  const [confirming, setConfirming] = useState(false)
  const [reviewError, setReviewError] = useState('')
  const [reviewStatus, setReviewStatus] = useState('')
  const entry = useRef<HTMLAnchorElement>(null)
  const heading = useRef<HTMLHeadingElement>(null)
  const pendingById = new Map(result?.pending_review.map((row) => [row.observation_id, row]))

  async function confirmGroup(group: LifeListReviewGroup) {
    if (group.species_id === null || confirming) return
    setConfirming(true)
    setReviewError('')
    setReviewStatus('')
    try {
      const { confirmed_count } = await apiClient.confirmLifeListReview({
        species_id: group.species_id,
        observations: group.observations,
      })
      setReviewStatus(confirmed_count === 0 ? '这组观测已确认。' : `已确认 ${confirmed_count} 条观测。`)
      retry()
    } catch (failure) {
      setReviewError(failure instanceof Error ? failure.message : '确认失败，请稍后重试。')
      if (failure instanceof ApiError && failure.status === 409) retry()
    } finally {
      setConfirming(false)
    }
  }

  useLayoutEffect(() => {
    if (!result || !focusId) return
    const anchor = entry.current
    if (!anchor) {
      heading.current?.focus()
      return
    }
    anchor.focus({ preventScroll: true })
    if (position?.speciesId === focusId) window.scrollTo(0, position.scrollY)
    else anchor.scrollIntoView({ block: 'center' })
  }, [result, focusId, position])

  return (
    <>
      <header className="page-heading">
        <div>
          <h1 ref={heading} tabIndex={-1}>生涯清单</h1>
          <p>每个已确认的规范物种计一次。首见和最近按观测日期计算。</p>
        </div>
      </header>
      {reviewError && <p role="alert">{reviewError}</p>}
      {reviewStatus && <p role="status">{reviewStatus}</p>}
      {!result ? <Loading error={error} retry={retry} /> : (
        <>
          <section className="panel" aria-labelledby="confirmed-species">
            <h2 id="confirmed-species">已确认物种 · {result.species_count} 种</h2>
            {result.items.length === 0 ? <p className="muted">暂无已确认物种。</p> : (
              <ul className="life-list__species">
                {result.items.map((species) => (
                  <li key={species.species_id}>
                    <div>
                      <h3><Link
                        ref={species.species_id === focusId ? entry : undefined}
                        to={speciesUrl(species.species_id)}
                        onClick={() => remember(species.species_id)}
                      >{species.canonical_chinese_name}</Link></h3>
                      {species.scientific_name && <i>{species.scientific_name}</i>}
                      <p className="muted">{species.observation_count} 条观测</p>
                    </div>
                    <SightingsRange species={species} />
                  </li>
                ))}
              </ul>
            )}
          </section>
          <section className="panel" aria-labelledby="pending-review">
            <h2 id="pending-review">身份待复核 · {result.pending_review.length} 条</h2>
            <p>旧物种关联或提交的物种 ID 仍需核实。这些记录不计种，也不参与首见和最近。</p>
            {result.pending_review_groups.length === 0 ? <p className="muted">暂无记录。</p> : (
              <ul className="life-list__review">
                {result.pending_review_groups.map((group) => (
                  <li key={group.observations[0].observation_id}>
                    <div className="life-list__review-heading">
                      <h3>{group.species_label} · {group.observation_count} 条</h3>
                      {group.species_id ? (
                        <button
                          className="button button--secondary"
                          type="button"
                          aria-label={`确认整组 ${group.species_label}`}
                          disabled={confirming}
                          onClick={() => void confirmGroup(group)}
                        >确认整组</button>
                      ) : <span className="muted">需先在观测记录中关联名录物种</span>}
                    </div>
                    <Sightings observations={group.observations.flatMap(({ observation_id }) =>
                      pendingById.get(observation_id) ?? [])} />
                  </li>
                ))}
              </ul>
            )}
          </section>
          <section className="panel" aria-labelledby="unmapped">
            <h2 id="unmapped">无法映射 · {result.unmapped.length} 条</h2>
            <p>没有规范物种 ID。这些记录不计种，也不参与首见和最近。</p>
            <Sightings observations={result.unmapped} />
          </section>
          <section className="panel" aria-labelledby="unknown-dates">
            <h2 id="unknown-dates">缺少或无效日期 · {result.unknown_dates.length} 条</h2>
            <p>日期缺失或无效的观测不参与首见和最近。身份已确认的仍计种，并保留在该物种的全部观测中。</p>
            <Sightings observations={result.unknown_dates} explainDates />
          </section>
        </>
      )}
    </>
  )
}

function SpeciesView({ speciesId }: { speciesId: string }) {
  const load = useCallback((signal: AbortSignal) => apiClient.getLifeListSpecies(speciesId, signal), [speciesId])
  const { result, error, retry } = useLifeListData(load)
  const heading = useRef<HTMLHeadingElement>(null)

  useLayoutEffect(() => {
    window.scrollTo(0, 0)
    heading.current?.focus({ preventScroll: true })
  }, [])

  return (
    <>
      <nav aria-label="生涯清单导航"><Link to={speciesUrl(speciesId, true)}>返回生涯清单</Link></nav>
      <header className="page-heading">
        <div>
          <h1 ref={heading} tabIndex={-1}>{result?.species.canonical_chinese_name ?? '物种观测'}</h1>
          {result?.species.scientific_name && <i>{result.species.scientific_name}</i>}
        </div>
      </header>
      {!result ? <Loading error={error} retry={retry} /> : (
        <section className="panel" aria-labelledby="species-observations">
          <h2 id="species-observations">全部观测 · {result.species.observation_count} 条</h2>
          <SightingsRange species={result.species} />
          <Sightings observations={result.observations} />
        </section>
      )}
    </>
  )
}

export function LifeListPage() {
  const [params] = useSearchParams()
  const speciesId = params.get('species_id')
  const [position, setPosition] = useState<ListPosition | null>(null)
  const showSpecies = speciesId && params.get('view') !== 'list'

  return (
    <div className="workspace life-list">
      {showSpecies ? <SpeciesView key={speciesId} speciesId={speciesId} /> : (
        <LifeListOverview focusId={speciesId || position?.speciesId || null} position={position} remember={(id) => {
          setPosition({ speciesId: id, scrollY: window.scrollY })
        }} />
      )}
    </div>
  )
}
