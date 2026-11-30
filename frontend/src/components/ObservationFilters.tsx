import { useRef, useState } from 'react'
import type { ApiClient } from '../api/client.ts'
import type { SpeciesSearchItem } from '../api/types.ts'

export interface ObservationFilterValues {
  species: string
  species_id: string
  species_name: string
  place: string
  date_from: string
  date_to: string
}

const emptyObservationFilters: ObservationFilterValues = {
  species: '',
  species_id: '',
  species_name: '',
  place: '',
  date_from: '',
  date_to: '',
}

interface ObservationFiltersProps {
  initialValues: ObservationFilterValues
  client: ApiClient
  busy: boolean
  onSubmit: (values: ObservationFilterValues) => void
  onClear: () => void
}

export function ObservationFilters({
  initialValues,
  client,
  busy,
  onSubmit,
  onClear,
}: ObservationFiltersProps) {
  const [values, setValues] = useState(initialValues)
  const [error, setError] = useState<string | null>(null)
  const [candidates, setCandidates] = useState<SpeciesSearchItem[] | null>(null)
  const [lookupState, setLookupState] = useState<'idle' | 'loading' | 'error'>('idle')
  const lookupRequest = useRef(0)

  function update(field: keyof ObservationFilterValues, value: string) {
    setValues({ ...values, [field]: value })
  }

  function closeLookup() {
    lookupRequest.current += 1
    setCandidates(null)
    setLookupState('idle')
  }

  async function lookupSpecies() {
    const request = ++lookupRequest.current
    setCandidates(null)
    setLookupState('loading')
    try {
      const response = await client.searchSpecies(values.species.trim())
      if (request !== lookupRequest.current) return
      setCandidates(response.items)
      setLookupState('idle')
    } catch {
      if (request === lookupRequest.current) setLookupState('error')
    }
  }

  return (
    <form
      className="filters"
      aria-label="筛选观察记录"
      onSubmit={(event) => {
        event.preventDefault()
        if (values.date_from && values.date_to && values.date_from > values.date_to) {
          setError('开始日期不能晚于结束日期。')
          return
        }
        setError(null)
        closeLookup()
        onSubmit(values)
      }}
    >
      <div className="filters__species">
        <label>
          <span>鸟种</span>
          <input
            disabled={busy}
            name="species"
            onChange={(event) => {
              closeLookup()
              update('species', event.target.value)
            }}
            placeholder="按展示标签筛选"
            type="search"
            value={values.species}
          />
        </label>
        <button
          className="button button--secondary button--compact"
          disabled={busy || !values.species.trim() || lookupState === 'loading'}
          onClick={() => void lookupSpecies()}
          type="button"
        >
          查找规范物种
        </button>
      </div>
      <label>
        <span>地点</span>
        <input
          disabled={busy}
          name="place"
          onChange={(event) => update('place', event.target.value)}
          placeholder="输入地点"
          type="search"
          value={values.place}
        />
      </label>
      <label>
        <span>开始日期</span>
        <input
          disabled={busy}
          name="date_from"
          onChange={(event) => update('date_from', event.target.value)}
          type="date"
          value={values.date_from}
        />
      </label>
      <label>
        <span>结束日期</span>
        <input
          disabled={busy}
          name="date_to"
          onChange={(event) => update('date_to', event.target.value)}
          type="date"
          value={values.date_to}
        />
      </label>
      <div className="filters__actions">
        <button className="button button--filter" disabled={busy} type="submit">
          {busy ? '筛选中…' : '筛选'}
        </button>
        <button className="button button--secondary" disabled={busy} onClick={() => {
          setValues(emptyObservationFilters)
          setError(null)
          closeLookup()
          onClear()
        }} type="button">
          清除筛选
        </button>
      </div>
      {values.species_id && (
        <div className="filters__identity">
          <span>规范物种：{values.species_name || values.species_id}</span>
          <button className="button button--secondary button--compact" disabled={busy} onClick={() => {
            setValues({ ...values, species_id: '', species_name: '' })
          }} type="button">移除规范物种</button>
        </div>
      )}
      {lookupState === 'loading' && <p className="filters__lookup" role="status">正在查询名录…</p>}
      {lookupState === 'error' && <p className="filters__lookup" role="alert">名录查询失败，请重试。</p>}
      {candidates && (
        <div className="filters__lookup species-options" role="group" aria-label="规范物种候选">
          {candidates.length ? candidates.map((candidate) => (
            <button
              key={candidate.species_id}
              disabled={busy}
              onClick={() => {
                setValues({
                  ...values,
                  species: '',
                  species_id: candidate.species_id,
                  species_name: [candidate.canonical_chinese_name, candidate.scientific_name].filter(Boolean).join(' · '),
                })
                closeLookup()
              }}
              type="button"
            >
              <strong>{candidate.canonical_chinese_name}</strong>
              <span>{candidate.scientific_name ?? (candidate.aliases.join('、') || '本地物种名录')}</span>
            </button>
          )) : <p>名录中没有匹配项，仍可按展示标签筛选。</p>}
        </div>
      )}
      {error && (
        <div className="filters__error" role="alert">
          {error}
        </div>
      )}
    </form>
  )
}
