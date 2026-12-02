import { useState, type FormEvent } from 'react'
import { Link } from 'react-router-dom'
import { ApiError, apiClient } from '../api/client.ts'
import type {
  DialogueConditions,
  DialogueRequest,
  DialogueResponse,
  DialogueWriteConfirmed,
  DialogueWriteKind,
  DialogueWritePreview,
  DialogueWriteValues,
} from '../api/types.ts'
import { ObservationList } from '../components/ObservationList.tsx'

const slotLabels = {
  place: '地点', species_id: '物种', outing_id: '经历', observation_id: '要修改或删除的观测',
  change_place: '要写入的地点', change_species_id: '要写入的物种',
}
const writeLabels: Record<DialogueWriteKind, string> = {
  create_observation: '新增观测', update_observation: '修改观测', delete_observation: '删除观测',
  create_outing: '新增经历', update_outing: '修改经历', delete_outing: '删除经历',
}
const fieldLabels: Record<string, string> = {
  species_label: '物种', species_id: '物种 ID', identity_status: '物种身份', unresolved_species_id: '待解析物种 ID',
  title: '经历标题', place: '地点', obs_date: '日期', time_of_day: '时段', count: '数量', behavior: '行为',
  raw_note: '原注记', source: '来源', timestamp: '记录时间', created_at: '创建时间',
  photo_count: '关联照片数', memo_count: '解除分组的备忘数', batch_count: '解除分组的批次数',
}
const valueLabels: Record<string, string> = {
  text: '文字', confirmed: '已确认', pending_review: '待复核', unmapped: '未映射',
}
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

function showValue(value: DialogueWriteValues[string], field: string) {
  if (value === null) return '未填写'
  if (value === '') return '空文本'
  if (field === 'source' || field === 'identity_status') return valueLabels[String(value)] ?? value
  return value
}

function WritePreviewPanel({ preview, pending, onDecision }: {
  preview: DialogueWritePreview
  pending: boolean
  onDecision: (confirm: boolean) => void
}) {
  const deleting = preview.kind.startsWith('delete_')

  return (
    <section className="panel dialogue-section" aria-labelledby="dialogue-preview">
      <h2 id="dialogue-preview">变更预览 · {writeLabels[preview.kind]}</h2>
      {preview.target_id && (
        <dl className="life-list__range dialogue-values" aria-label="目标摘要">
          <div><dt>目标 ID</dt><dd>{preview.target_id}</dd></div>
          {Object.entries(preview.summary).map(([field, value]) => (
            <div key={field}><dt>{fieldLabels[field] ?? field}</dt><dd>{showValue(value, field)}</dd></div>
          ))}
        </dl>
      )}
      {deleting ? (
        <p>{preview.kind === 'delete_observation'
          ? '删除这一条观测并解除照片关联，保留原照片和提交批次。'
          : '删除这一条经历并解除备忘分组，保留原备忘、观测、照片和提交批次。'}</p>
      ) : (
        <dl className="life-list__range dialogue-values" aria-label="拟写入的字段">
          {Object.entries(preview.after).map(([field, value]) => (
            <div key={field}>
              <dt>{fieldLabels[field] ?? field}</dt>
              <dd>{field in preview.before
                ? <>原值 {showValue(preview.before[field], field)} → 新值 {showValue(value, field)}</>
                : showValue(value, field)}</dd>
            </div>
          ))}
        </dl>
      )}
      <div className="dialogue-actions">
        <button className={`button ${deleting ? 'button--danger' : 'button--primary'}`} type="button"
          disabled={pending} onClick={() => onDecision(true)}>确认{writeLabels[preview.kind].slice(0, 2)}</button>
        <button className="button button--secondary" type="button"
          disabled={pending} onClick={() => onDecision(false)}>取消</button>
      </div>
    </section>
  )
}

export function DialogueQueryPage() {
  const [question, setQuestion] = useState('')
  const [response, setResponse] = useState<DialogueResponse>()
  const [pending, setPending] = useState(false)
  const [error, setError] = useState<{ message: string; retry?: DialogueRequest }>()
  const [writeResult, setWriteResult] = useState<DialogueWriteConfirmed | { status: 'cancelled' }>()

  async function run(request: DialogueRequest) {
    if (pending) return
    if ('question' in request) setResponse(undefined)
    setWriteResult(undefined)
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

  async function decide(preview: DialogueWritePreview, confirm: boolean) {
    if (pending) return
    setPending(true)
    setError(undefined)
    try {
      setWriteResult(await (confirm
        ? apiClient.confirmDialogueWrite(preview.preview_token)
        : apiClient.cancelDialogueWrite(preview.preview_token)))
      setResponse(undefined)
    } catch (failure) {
      if (failure instanceof ApiError && [400, 404, 409, 422].includes(failure.status)) {
        setResponse(undefined)
      }
      setError({ message: failure instanceof Error ? failure.message : '操作暂时无法完成，请重试。' })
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
          <h1>观鸟对话</h1>
          <p>查询观鸟记录，或预览并确认对观测和经历的修改。</p>
        </div>
      </header>

      <form className="panel dialogue-section" onSubmit={submit}>
        <label className="field-label" htmlFor="dialogue-question">想查询或修改什么？</label>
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
            setWriteResult(undefined)
          }}
        />
        <button className="button button--primary" disabled={pending || !question.trim()} type="submit">发送</button>
        {pending && <p role="status">正在处理…</p>}
        {error && (
          <>
            <p role="alert">{error.message}</p>
            {error.retry && <button className="button button--secondary" type="button" onClick={() => {
              if (error.retry) void run(error.retry)
            }}>重试</button>}
          </>
        )}
      </form>

      {(response?.status === 'clarification' || response?.status === 'write_clarification') && (
        <section className="panel dialogue-section" aria-labelledby="dialogue-candidates">
          <h2 id="dialogue-candidates">请选择{slotLabels[response.slot]}</h2>
          <ul className="life-list__sightings">
            {response.candidates.map(({ value, label, detail }) => (
              <li key={value}>
                <button className="button button--secondary" disabled={pending} type="button" onClick={() => {
                  const selection = response.status === 'write_clarification' ? {
                    selection_token: response.selection_token, value,
                  } : {
                    continuation: {
                      ...response.continuation,
                      selections: { ...response.continuation.selections, [response.slot]: value },
                    },
                  }
                  void run(selection)
                }}>
                  <strong>{label}</strong>{detail && <span> · {detail}</span>}
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}

      {response?.status === 'preview' && (
        <WritePreviewPanel preview={response} pending={pending} onDecision={(choice) => void decide(response, choice)} />
      )}
      {writeResult && (
        <p role="status">
          {writeResult.status === 'cancelled' ? '已取消，未保存变更。' : `已${writeLabels[writeResult.kind]}。`}
        </p>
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
