import { useEffect, useState } from 'react'
import type { ObservationDetail as ObservationDetailType } from '../api/types.ts'
import { Modal } from './Modal.tsx'
import { showObservationDate } from './observationDate.ts'

interface ObservationDetailProps {
  detail: ObservationDetailType | null
  loading: boolean
  error: string | null
  mobileOpen: boolean
  onRetry: () => void
  onEdit: () => void
  onDelete: () => void
  onCloseMobile: () => void
}

const sourceLabels: Record<string, string> = {
  user: '来自文字',
  bird_id: '照片鉴定',
  inferred: '描述推断',
  manual: '手动记录',
}

function show(value: string | number | null, fallback = '未记录'): string {
  return value === null || value === '' ? fallback : String(value)
}

export function ObservationDetail({
  detail,
  loading,
  error,
  mobileOpen,
  onRetry,
  onEdit,
  onDelete,
  onCloseMobile,
}: ObservationDetailProps) {
  const [mobile, setMobile] = useState(() => window.matchMedia('(max-width: 560px)').matches)
  useEffect(() => {
    const viewport = window.matchMedia('(max-width: 560px)')
    const update = () => setMobile(viewport.matches)
    viewport.addEventListener('change', update)
    update()
    return () => viewport.removeEventListener('change', update)
  }, [])
  if (mobile && !mobileOpen) return null

  const content = (
    <>
      <div className="panel__heading detail-panel__heading">
        <div>
          <p className="eyebrow">DETAIL</p>
          <h2 id="detail-title">记录详情</h2>
        </div>
        {mobile && (
          <button aria-label="关闭记录详情" className="detail-panel__close" data-initial-focus onClick={onCloseMobile} type="button">
            ×
          </button>
        )}
        {!mobile && mobileOpen && (
          <button className="button button--secondary button--compact" onClick={onCloseMobile} type="button">
            返回列表
          </button>
        )}
      </div>

      {loading ? (
        <div className="detail-placeholder" aria-live="polite">
          <span className="empty-state__mark empty-state__mark--small loading-mark" aria-hidden="true">↗</span>
          <h3>正在加载详情</h3>
        </div>
      ) : error ? (
        <div className="detail-placeholder detail-placeholder--error" role="alert">
          <span className="empty-state__mark empty-state__mark--small" aria-hidden="true">!</span>
          <h3>详情读取失败</h3>
          <p>{error}</p>
          <button className="button button--secondary" onClick={onRetry} type="button">重试详情</button>
        </div>
      ) : detail ? (
        <div className="observation-detail">
          <div className="observation-detail__title">
            <div>
              <span className="source-badge">{sourceLabels[detail.source] ?? detail.source}</span>
              <h3>{show(detail.species_label, '待确认物种')}</h3>
            </div>
            <span className="number-stamp number-stamp--small">{detail.count ?? '—'}</span>
          </div>

          {detail.photos.length > 0 ? (
            <div className="detail-photo-grid">
              {detail.photos.map((photo) => (
                <figure key={photo.media_id}>
                  <a
                    aria-label={`查看原图：${photo.original_filename || '观察照片'}`}
                    href={photo.url}
                    rel="noreferrer"
                    target="_blank"
                  >
                    <img alt={photo.original_filename || '观察照片'} src={photo.url} />
                  </a>
                  <figcaption>{photo.original_filename}</figcaption>
                </figure>
              ))}
            </div>
          ) : (
            <div className="detail-no-photo">这条记录没有关联照片</div>
          )}

          <dl className="detail-facts">
            <div><dt>日期</dt><dd>{showObservationDate(detail.obs_date)}</dd></div>
            <div><dt>时段</dt><dd>{show(detail.time_of_day)}</dd></div>
            <div><dt>地点</dt><dd>{show(detail.place)}</dd></div>
            <div><dt>数量</dt><dd>{detail.count !== null ? `${detail.count} 只`
              : detail.flags.includes('count_many') ? '很多（未记录确切数量）' : '未记录'}</dd></div>
            <div><dt>行为</dt><dd>{show(detail.behavior)}</dd></div>
            <div><dt>置信度</dt><dd>{detail.confidence === null ? '未提供' : `${Math.round(detail.confidence * 100)}%`}</dd></div>
          </dl>

          <section className="detail-note">
            <h4>这条记录的原文</h4>
            <p>{detail.raw_note || '未记录'}</p>
          </section>

          {detail.flags.length > 0 && (
            <section className="detail-flags">
              <h4>标记</h4>
              <div>{detail.flags.map((flag) => <span key={flag}>{flag}</span>)}</div>
            </section>
          )}

          <section className="detail-session">
            <h4>原始整篇笔记</h4>
            {detail.session ? (
              <>
                <p>{detail.session.raw_text || '本批次只有照片，没有文字。'}</p>
                <span>批次状态：{detail.session.status}</span>
              </>
            ) : (
              <p>这是一条没有 v2 批次信息的旧记录。</p>
            )}
          </section>

          <div className="detail-actions">
            <button className="button button--secondary" onClick={onEdit} type="button">编辑记录</button>
            <button className="button button--danger" onClick={onDelete} type="button">删除记录</button>
          </div>
        </div>
      ) : (
        <div className="detail-placeholder">
          <span className="empty-state__mark empty-state__mark--small" aria-hidden="true">↗</span>
          <h3>选择一条观察记录</h3>
          <p>照片、地点、数量和原始笔记会在这里展开。</p>
        </div>
      )}
    </>
  )

  return mobile ? (
    <Modal className="panel panel--mint detail-panel detail-panel--mobile-open" labelledBy="detail-title" onClose={onCloseMobile}>
      {content}
    </Modal>
  ) : (
    <aside aria-labelledby="detail-title" className="panel panel--mint detail-panel">
      {content}
    </aside>
  )
}
