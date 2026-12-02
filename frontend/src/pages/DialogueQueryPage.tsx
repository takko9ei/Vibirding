import { useState, type FormEvent } from 'react'
import { Link } from 'react-router-dom'
import { ApiError, apiClient } from '../api/client.ts'
import type { DialogueConditions, DialogueRequest, DialogueResponse } from '../api/types.ts'
import { ObservationList } from '../components/ObservationList.tsx'

const slotLabels = { place: '地点', species_id: '物种', outing_id: '经历' }
const resultLabels = {
  list_observations: '观察记录',
  count_observations: '记录总数',
  count_species: '已确认的规范物种数',
}

function QueryConditions({ conditions }: { conditions: DialogueConditions }) {
  const { date_from, date_to, timezone, place, place_kind, species, group_label, outing, kind } = conditions
  const showAll = !date_from && !place && !species && !group_label && !outing

  return (
    <section className="panel dialogue-section" aria-labelledby="dialogue-conditions">
      <h2 id="dialogue-conditions">我理解为：</h2>
      <dl className="life-list__range">
        <div><dt>查询内容</dt><dd>{resultLabels[kind]}</dd></div>
        {date_from && (
          <div>
            <dt>{outing ? '出行日期范围' : '观测日期'} · {timezone}</dt>
            <dd>{date_from === date_to ? date_from : `${date_from} 至 ${date_to}`}</dd>
          </div>
        )}
        {place && (
          <div>
            <dt>{outing ? '出行地点' : '观测地点'}</dt>
            <dd>{place}{place_kind === 'region' && '（含已登记子地点）'}</dd>
          </div>
        )}
        {species && <div><dt>已确认物种</dt><dd>{species}</dd></div>}
        {group_label && <div><dt>已确认类群</dt><dd>{group_label}</dd></div>}
        {outing && (
          <div>
            <dt>经历</dt>
            <dd>
              <Link to={`/outings?${new URLSearchParams({ outing_id: outing.outing_id })}`}>{outing.title}</Link>
              {' · '}{outing.obs_date ?? '日期未知'}{' · '}{outing.place ?? '地点未知'}
            </dd>
          </div>
        )}
        {showAll && <div><dt>范围</dt><dd>全部日期和地点</dd></div>}
      </dl>
    </section>
  )
}

export function DialogueQueryPage() {
  const [question, setQuestion] = useState('')
  const [response, setResponse] = useState<DialogueResponse>()
  const [pending, setPending] = useState(false)
  const [error, setError] = useState<{ message: string; retry?: DialogueRequest }>()

  async function run(request: DialogueRequest) {
    if (pending) return
    if ('question' in request) setResponse(undefined)
    setPending(true)
    setError(undefined)
    try {
      const result = await apiClient.queryDialogue(request)
      setResponse((previous) => {
        if ('cursor' in request && request.cursor && previous?.status === 'result' && result.status === 'result') {
          return {
            ...result,
            observations: { ...result.observations, items: [...previous.observations.items, ...result.observations.items] },
          }
        }
        return result
      })
    } catch (failure) {
      const canRetry = !(failure instanceof ApiError) || failure.status === 0 || failure.status >= 500
      setError({
        message: failure instanceof Error ? failure.message : '查询暂时无法完成，请重试。',
        retry: canRetry ? request : undefined,
      })
    } finally {
      setPending(false)
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (question.trim()) void run({ question })
  }

  return (
    <div className="workspace dialogue-workspace">
      <header className="page-heading">
        <div>
          <h1>对话查询</h1>
          <p>用自己的话查找观鸟记录或统计物种。</p>
        </div>
      </header>

      <form className="panel dialogue-section" onSubmit={submit}>
        <label className="field-label" htmlFor="dialogue-question">想查什么？</label>
        <textarea
          id="dialogue-question"
          rows={3}
          maxLength={500}
          disabled={pending}
          placeholder="上个月在多摩川看到的猛禽有哪些？"
          value={question}
          onChange={(event) => {
            setQuestion(event.target.value)
            setError(undefined)
            setResponse(undefined)
          }}
        />
        <button className="button button--primary" disabled={pending || !question.trim()} type="submit">查询</button>
        {pending && <p role="status">正在查询…</p>}
        {error && (
          <>
            <p role="alert">{error.message}</p>
            {error.retry && <button className="button button--secondary" type="button" onClick={() => {
              if (error.retry) void run(error.retry)
            }}>重试</button>}
          </>
        )}
      </form>

      {response?.status === 'clarification' && (
        <section className="panel dialogue-section" aria-labelledby="dialogue-candidates">
          <h2 id="dialogue-candidates">请选择{slotLabels[response.slot]}</h2>
          <ul className="life-list__sightings">
            {response.candidates.map(({ value, label, detail }) => (
              <li key={value}>
                <button className="button button--secondary" disabled={pending} type="button" onClick={() => {
                  void run({
                    continuation: {
                      ...response.continuation,
                      selections: { ...response.continuation.selections, [response.slot]: value },
                    },
                  })
                }}>
                  <strong>{label}</strong>{detail && <span> · {detail}</span>}
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}

      {response?.status === 'result' && (
        <>
          <QueryConditions conditions={response.conditions} />
          <section className="panel dialogue-section" aria-labelledby="dialogue-results">
            <div className="panel__heading">
              <h2 id="dialogue-results">查询结果</h2>
              {response.total !== null && (
                <span className="count-badge" role="status">
                  {response.conditions.kind === 'count_species' ? `${response.total} 种` : `${response.total} 条`}
                </span>
              )}
            </div>
            <ObservationList items={response.observations.items} selectedId={null} loading={pending} filtered />
            {response.observations.next_cursor && <button
              className="button button--secondary"
              disabled={pending}
              type="button"
              onClick={() => void run({
                continuation: response.continuation,
                cursor: response.observations.next_cursor ?? undefined,
              })}
            >加载更多记录</button>}
          </section>
        </>
      )}
    </div>
  )
}
