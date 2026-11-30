import { useEffect, useRef, useState } from 'react'
import { ApiError, type ApiClient } from '../api/client.ts'
import type {
  ObservationDetail,
  ObservationUpdateRequest,
  SpeciesSearchItem,
} from '../api/types.ts'
import { Modal } from './Modal.tsx'

interface EditObservationDialogProps {
  open: boolean
  detail: ObservationDetail | null
  client: ApiClient
  onClose: () => void
  onRefresh: () => void
  onSave: (update: ObservationUpdateRequest) => Promise<void>
}

interface EditValues {
  speciesLabel: string
  speciesId: string | null
  place: string
  obsDate: string
  timeOfDay: string
  count: string
  behavior: string
  rawNote: string
  confidence: string
  flags: string
}

const emptyValues: EditValues = {
  speciesLabel: '',
  speciesId: null,
  place: '',
  obsDate: '',
  timeOfDay: '',
  count: '',
  behavior: '',
  rawNote: '',
  confidence: '',
  flags: '',
}

function fromDetail(detail: ObservationDetail): EditValues {
  return {
    speciesLabel: detail.species_label ?? '',
    speciesId: detail.species_id,
    place: detail.place ?? '',
    obsDate: detail.obs_date ?? '',
    timeOfDay: detail.time_of_day ?? '',
    count: detail.count === null ? '' : String(detail.count),
    behavior: detail.behavior ?? '',
    rawNote: detail.raw_note,
    confidence: detail.confidence === null ? '' : String(detail.confidence),
    flags: detail.flags.join('，'),
  }
}

function nullable(value: string): string | null {
  const clean = value.trim()
  return clean || null
}

function message(error: unknown): string {
  return error instanceof Error ? error.message : '保存失败，请稍后再试。'
}

export function EditObservationDialog({
  open,
  detail,
  client,
  onClose,
  onRefresh,
  onSave,
}: EditObservationDialogProps) {
  const [values, setValues] = useState<EditValues>(() => detail ? fromDetail(detail) : emptyValues)
  const [speciesDirty, setSpeciesDirty] = useState(false)
  const [speciesResults, setSpeciesResults] = useState<SpeciesSearchItem[]>([])
  const [speciesState, setSpeciesState] = useState<'idle' | 'loading' | 'success' | 'error'>('idle')
  const [speciesError, setSpeciesError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState<string | null>(null)
  const [versionConflict, setVersionConflict] = useState(false)
  const searchRequest = useRef(0)

  useEffect(() => {
    if (!open || !speciesDirty) return undefined
    const query = values.speciesLabel.trim()
    if (!query) return undefined

    const requestId = ++searchRequest.current
    const timer = window.setTimeout(() => {
      void client.searchSpecies(query).then(
        (response) => {
          if (requestId !== searchRequest.current) return
          setSpeciesResults(response.items)
          setSpeciesState('success')
        },
        (error: unknown) => {
          if (requestId !== searchRequest.current) return
          setSpeciesResults([])
          setSpeciesError(message(error))
          setSpeciesState('error')
        },
      )
    }, 250)

    return () => {
      window.clearTimeout(timer)
      searchRequest.current += 1
    }
  }, [client, open, speciesDirty, values.speciesLabel])

  if (!open || !detail) return null

  function update(field: keyof EditValues, value: string | null) {
    setValues((current) => ({ ...current, [field]: value }))
    setSaveError(null)
  }

  async function submit() {
    if (saving || versionConflict || !detail) return
    setSaving(true)
    setSaveError(null)
    const flags = values.flags
      .split(/[，,]/)
      .map((flag) => flag.trim())
      .filter(Boolean)
      .filter((flag) => !values.count || (flag !== 'count_many' && flag !== 'count_unknown'))
    const patch: ObservationUpdateRequest = {
      version: detail.version,
      place: nullable(values.place),
      obs_date: nullable(values.obsDate),
      time_of_day: nullable(values.timeOfDay),
      count: values.count === '' ? null : Number(values.count),
      behavior: nullable(values.behavior),
      raw_note: values.rawNote,
      confidence: values.confidence === '' ? null : Number(values.confidence),
      flags,
    }
    // Sending an unchanged species ID would replace historical display text.
    if (values.speciesLabel !== (detail.species_label ?? '') || values.speciesId !== detail.species_id) {
      patch.species_label = nullable(values.speciesLabel)
      patch.species_id = values.speciesId
    }
    try {
      await onSave(patch)
      onClose()
    } catch (error) {
      if (error instanceof ApiError && error.status === 409) {
        setVersionConflict(true)
      } else {
        setSaveError(message(error))
      }
    } finally {
      setSaving(false)
    }
  }

  return (
    <Modal className="dialog dialog--edit" labelledBy="edit-title" onClose={onClose} pending={saving}>
      <div className="dialog__heading">
        <div>
          <p className="eyebrow">EDIT OBSERVATION</p>
          <h2 id="edit-title">编辑观察记录</h2>
        </div>
        <button aria-label="关闭编辑" disabled={saving} onClick={onClose} type="button">×</button>
      </div>

      <form
        className="edit-form"
        onSubmit={(event) => {
          event.preventDefault()
          void submit()
        }}
      >
        <div className="edit-form__wide species-picker">
          <label htmlFor="edit-species">物种</label>
          <input
            aria-autocomplete="list"
            aria-controls="species-options"
            aria-expanded={speciesDirty && speciesState === 'success'}
            autoComplete="off"
            disabled={saving}
            id="edit-species"
            onChange={(event) => {
              update('speciesLabel', event.target.value)
              update('speciesId', null)
              const hasQuery = event.target.value.trim().length > 0
              setSpeciesDirty(hasQuery)
              setSpeciesState(hasQuery ? 'loading' : 'idle')
              setSpeciesError(null)
              if (!hasQuery) {
                setSpeciesResults([])
              }
            }}
            value={values.speciesLabel}
          />
          {values.speciesId && <small>已关联本地物种名录</small>}
          {speciesDirty && speciesState === 'loading' && <small aria-live="polite">正在查询名录…</small>}
          {speciesDirty && speciesState === 'error' && <small className="field-error">名录查询失败：{speciesError}</small>}
          {speciesDirty && speciesState === 'success' && (
            <div className="species-options" id="species-options" role="listbox">
              {speciesResults.length > 0 ? speciesResults.map((species) => (
                <button
                  key={species.species_id}
                  onClick={() => {
                    setValues((current) => ({
                      ...current,
                      speciesLabel: species.canonical_chinese_name,
                      speciesId: species.species_id,
                    }))
                    setSpeciesDirty(false)
                    setSpeciesResults([])
                  }}
                  role="option"
                  type="button"
                >
                  <strong>{species.canonical_chinese_name}</strong>
                  <span>{species.scientific_name ?? (species.aliases.join('、') || '本地物种名录')}</span>
                </button>
              )) : <p>名录中没有匹配项，也可以保存为自由文字。</p>}
            </div>
          )}
        </div>

        <label>
          <span>数量</span>
          <input disabled={saving} min="1" onChange={(event) => update('count', event.target.value)} type="number" value={values.count} />
        </label>
        <label>
          <span>置信度</span>
          <input disabled={saving} max="1" min="0" onChange={(event) => update('confidence', event.target.value)} step="0.01" type="number" value={values.confidence} />
        </label>
        <label className="edit-form__wide">
          <span>地点</span>
          <input data-initial-focus disabled={saving} onChange={(event) => update('place', event.target.value)} value={values.place} />
        </label>
        <label>
          <span>日期</span>
          <input disabled={saving} onChange={(event) => update('obsDate', event.target.value)} type="date" value={values.obsDate} />
        </label>
        <label>
          <span>时段</span>
          <input disabled={saving} onChange={(event) => update('timeOfDay', event.target.value)} value={values.timeOfDay} />
        </label>
        <label className="edit-form__wide">
          <span>行为</span>
          <input disabled={saving} onChange={(event) => update('behavior', event.target.value)} value={values.behavior} />
        </label>
        <label className="edit-form__wide">
          <span>标记</span>
          <input disabled={saving} onChange={(event) => update('flags', event.target.value)} placeholder="多个标记用逗号分开" value={values.flags} />
        </label>
        <label className="edit-form__full">
          <span>这条记录的原文</span>
          <textarea disabled={saving} onChange={(event) => update('rawNote', event.target.value)} rows={4} value={values.rawNote} />
        </label>

        {(versionConflict || saveError) && (
          <div className="error-box edit-form__full" role="alert">
            <strong>保存失败</strong>
            <span>{versionConflict ? '记录已更新，请刷新' : saveError}</span>
          </div>
        )}

        <div className="dialog__actions edit-form__full">
          <button className="button button--secondary" disabled={saving} onClick={onClose} type="button">取消</button>
          {versionConflict && <button className="button button--secondary" onClick={onRefresh} type="button">刷新记录</button>}
          <button className="button button--primary" disabled={saving || versionConflict} type="submit">
            {saving ? '正在保存…' : '保存修改'}
          </button>
        </div>
      </form>
    </Modal>
  )
}
