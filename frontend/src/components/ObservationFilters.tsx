export interface ObservationFilterValues {
  species: string
  place: string
  date_from: string
  date_to: string
}

interface ObservationFiltersProps {
  values: ObservationFilterValues
  busy: boolean
  error: string | null
  onChange: (values: ObservationFilterValues) => void
  onSubmit: (values: ObservationFilterValues) => void
  onClear: () => void
}

export function ObservationFilters({
  values,
  busy,
  error,
  onChange,
  onSubmit,
  onClear,
}: ObservationFiltersProps) {
  function update(field: keyof ObservationFilterValues, value: string) {
    onChange({ ...values, [field]: value })
  }

  return (
    <form
      className="filters"
      aria-label="筛选观察记录"
      onSubmit={(event) => {
        event.preventDefault()
        onSubmit(values)
      }}
    >
      <label>
        <span>鸟种</span>
        <input
          disabled={busy}
          name="species"
          onChange={(event) => update('species', event.target.value)}
          placeholder="输入鸟种"
          type="search"
          value={values.species}
        />
      </label>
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
        <button className="button button--secondary" disabled={busy} onClick={onClear} type="button">
          清除筛选
        </button>
      </div>
      {error && (
        <div className="filters__error" role="alert">
          {error}
        </div>
      )}
    </form>
  )
}
