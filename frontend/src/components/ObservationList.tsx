import { Link } from 'react-router-dom'
import type { ObservationSummary } from '../api/types.ts'
import { showObservationDate } from './observationDate.ts'

interface ObservationListProps {
  items: ObservationSummary[]
  selectedId: string | null
  loading: boolean
  filtered: boolean
  onSelect?: (observationId: string) => void
}

function show(value: string | number | null, fallback = '未记录'): string {
  return value === null || value === '' ? fallback : String(value)
}

export function ObservationList({
  items,
  selectedId,
  loading,
  filtered,
  onSelect,
}: ObservationListProps) {
  if (loading && items.length === 0) {
    return (
      <div className="list-placeholder" aria-live="polite">
        <span className="loading-mark" aria-hidden="true">◎</span>
        <div>
          <h3>正在读取观察记录</h3>
          <p>记录和照片摘要马上就好。</p>
        </div>
      </div>
    )
  }

  if (items.length === 0) {
    return (
      <div className="list-placeholder">
        <span aria-hidden="true">◎</span>
        <div>
          <h3>{filtered ? '没有符合筛选条件的记录' : '还没有观察记录'}</h3>
          <p>{filtered ? '换一组条件或清除筛选再试。' : '先去“记一笔”完成第一条观察。'}</p>
        </div>
      </div>
    )
  }

  return (
    <ul className="observation-list" aria-busy={loading}>
      {items.map((item) => {
        const selected = selectedId === item.observation_id
        const rowClass = selected ? 'observation-row observation-row--selected' : 'observation-row'
        const content = (
          <>
            {item.thumbnail_url ? (
              <img alt="" src={item.thumbnail_url} />
            ) : (
              <span className="observation-row__placeholder" aria-hidden="true">◇</span>
            )}
            <span className="observation-row__main">
              <strong>{show(item.species_label, '待确认物种')}</strong>
              <span>{showObservationDate(item.obs_date)} · {show(item.time_of_day, '未记时段')}</span>
              <span>{show(item.place, '未记地点')}</span>
            </span>
            <span className="observation-row__facts">
              <strong>{item.count === null ? '数量 —' : `${item.count} 只`}</strong>
              <span>{item.photo_count} 张照片</span>
              <span>{item.species_id ? '规范物种' : item.species_label ? '自由标签' : '待确认'}</span>
              {selected && <span className="observation-row__selected-label">已选择</span>}
            </span>
          </>
        )
        return (
          <li key={item.observation_id}>
            {onSelect ? (
              <button
                aria-current={selected ? 'true' : undefined}
                className={rowClass}
                disabled={loading}
                onClick={() => onSelect(item.observation_id)}
                type="button"
              >{content}</button>
            ) : (
              <Link className={rowClass} to={`/observations?${new URLSearchParams({ observation_id: item.observation_id })}`}>
                {content}
              </Link>
            )}
          </li>
        )
      })}
    </ul>
  )
}
