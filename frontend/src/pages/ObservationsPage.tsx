import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { Link, useLocation, useSearchParams } from 'react-router-dom'
import { apiClient, type ApiClient } from '../api/client.ts'
import type {
  ObservationDetail as ObservationDetailType,
  ObservationListQuery,
  ObservationListResponse,
  ObservationUpdateRequest,
} from '../api/types.ts'
import { ConfirmDialog } from '../components/ConfirmDialog.tsx'
import { EditObservationDialog } from '../components/EditObservationDialog.tsx'
import { ObservationDetail } from '../components/ObservationDetail.tsx'
import {
  ObservationFilters,
  type ObservationFilterValues,
} from '../components/ObservationFilters.tsx'
import { ObservationList } from '../components/ObservationList.tsx'

const filterKeys = ['species', 'species_id', 'place', 'date_from', 'date_to'] as const

type LoadState = 'idle' | 'loading' | 'success' | 'error'
type RecordDialog = { kind: 'edit' | 'delete'; target: ObservationDetailType }
type CursorHistory = (string | null)[]

interface ObservationsPageProps {
  client?: ApiClient
}

function message(error: unknown): string {
  return error instanceof Error ? error.message : '请求失败，请稍后重试。'
}

function filterParams(read: (key: keyof ObservationFilterValues) => string | null) {
  const params = new URLSearchParams()
  for (const key of filterKeys) {
    const value = read(key)?.trim()
    if (value) params.set(key, value)
  }
  const speciesName = read('species_name')?.trim()
  if (params.has('species_id') && speciesName) params.set('species_name', speciesName)
  return params
}

export function ObservationsPage({ client = apiClient }: ObservationsPageProps) {
  const [params, setParams] = useSearchParams()
  const state = useLocation().state as { cursorHistory?: CursorHistory } | null
  const cursorHistory = state?.cursorHistory ?? []
  const filters = filterParams((key) => params.get(key))
  const filterKey = filters.toString()
  const filterValues: ObservationFilterValues = {
    species: filters.get('species') ?? '',
    species_id: filters.get('species_id') ?? '',
    species_name: filters.get('species_name') ?? '',
    place: filters.get('place') ?? '',
    date_from: filters.get('date_from') ?? '',
    date_to: filters.get('date_to') ?? '',
  }
  const cursor = params.get('cursor')
  const listParams = new URLSearchParams(filters)
  listParams.delete('species_name')
  const filtered = listParams.size > 0
  if (cursor !== null) listParams.set('cursor', cursor)
  const listSearch = listParams.toString()
  const explicitId = params.get('observation_id') || null
  const detailOpen = Boolean(explicitId && params.get('view') !== 'list')

  const [page, setPage] = useState<{ search: string; result: ObservationListResponse } | null>(null)
  const [listRevision, setListRevision] = useState(0)
  const [listState, setListState] = useState<LoadState>('idle')
  const [listError, setListError] = useState<string | null>(null)
  const items = page?.result.items ?? []
  const selectedId = explicitId ?? items[0]?.observation_id ?? null
  const [detailId, setDetailId] = useState<string | null>(null)
  const [detail, setDetail] = useState<ObservationDetailType | null>(null)
  const [detailState, setDetailState] = useState<LoadState>('idle')
  const [detailError, setDetailError] = useState<string | null>(null)
  const [dialog, setDialog] = useState<RecordDialog | null>(null)
  const [deletePending, setDeletePending] = useState(false)
  const [deleteError, setDeleteError] = useState<string | null>(null)
  const [pageMessage, setPageMessage] = useState<string | null>(null)
  const listRequest = useRef(0)
  const detailRequest = useRef(0)
  const detailPending = useRef(false)
  const latestSelection = useRef({ params, state, selectedId })
  const visibleDetail = detail?.observation_id === selectedId ? detail : null

  useLayoutEffect(() => {
    latestSelection.current = { params, state, selectedId }
  }, [params, state, selectedId])

  const loadDetail = useCallback(async (observationId: string) => {
    const requestId = ++detailRequest.current
    detailPending.current = true
    setDetailId(observationId)
    setDetailState('loading')
    setDetailError(null)
    try {
      const response = await client.getObservation(observationId)
      if (requestId !== detailRequest.current) return
      setDetail(response)
      setDetailState('success')
    } catch (error) {
      if (requestId !== detailRequest.current) return
      setDetail(null)
      setDetailError(message(error))
      setDetailState('error')
    } finally {
      if (requestId === detailRequest.current) detailPending.current = false
    }
  }, [client])

  useEffect(() => {
    if (!selectedId) return
    const requestId = detailRequest.current
    // A superseded URL does not need to start a detail request.
    void Promise.resolve().then(() => {
      if (requestId === detailRequest.current) void loadDetail(selectedId)
    })
    return () => {
      detailRequest.current += 1
      detailPending.current = false
    }
  }, [loadDetail, selectedId])

  useEffect(() => {
    const requestId = ++listRequest.current
    const query: ObservationListQuery = { limit: 20, ...Object.fromEntries(new URLSearchParams(listSearch)) }
    const reload = async () => {
      setListState('loading')
      setListError(null)
      try {
        const response = await client.listObservations(query)
        if (requestId !== listRequest.current) return
        setPage({ search: listSearch, result: response })
        setListState('success')
      } catch (error) {
        if (requestId !== listRequest.current) return
        setListError(message(error))
        setListState('error')
        // A failed refresh must leave an automatic preview retryable.
        if (detailPending.current && !latestSelection.current.params.has('observation_id')) {
          detailRequest.current += 1
          detailPending.current = false
          setDetail(null)
          setDetailError('列表刷新失败，请重试详情。')
          setDetailState('error')
        }
      }
    }
    void Promise.resolve().then(() => {
      if (requestId === listRequest.current) void reload()
    })
    return () => { listRequest.current += 1 }
  }, [client, listSearch, listRevision])

  function refreshList() {
    setListRevision((revision) => revision + 1)
  }

  function submitFilters(values?: ObservationFilterValues) {
    const next = filterParams((key) => values?.[key] ?? null)
    setPageMessage(null)
    // A submission also refreshes when the effective query has not changed.
    const nextQuery = new URLSearchParams(next)
    nextQuery.delete('species_name')
    if (nextQuery.toString() === listSearch) refreshList()
    if (next.toString() !== params.toString()) setParams(next)
  }

  function goToPage(nextCursor: string | null, history: CursorHistory) {
    const next = new URLSearchParams(filters)
    if (nextCursor !== null) next.set('cursor', nextCursor)
    setParams(next, { state: { cursorHistory: history } })
    setPageMessage(null)
    document.getElementById('list-title')?.focus()
  }

  function selectObservation(observationId: string) {
    const next = new URLSearchParams(params)
    next.set('observation_id', observationId)
    next.delete('view')
    if (next.toString() !== params.toString()) setParams(next, { state })
    setPageMessage(null)
  }

  function closeDetail() {
    const next = new URLSearchParams(params)
    next.set('view', 'list')
    setParams(next, { state })
    document.querySelector<HTMLButtonElement>('.observation-row[aria-current="true"]')?.focus()
  }

  async function saveObservation(targetId: string, update: ObservationUpdateRequest) {
    const updated = await client.updateObservation(targetId, update)
    if (latestSelection.current.selectedId === targetId) {
      detailRequest.current += 1
      detailPending.current = false
      setDetailId(targetId)
      setDetail(updated)
      setDetailState('success')
      setDetailError(null)
    }
    refreshList()
  }

  async function deleteObservation(deletingId: string) {
    if (deletePending) return
    setDeletePending(true)
    setDeleteError(null)
    try {
      await client.deleteObservation(deletingId)
      setPage((current) => current && {
        ...current,
        result: {
          ...current.result,
          items: current.result.items.filter((item) => item.observation_id !== deletingId),
        },
      })
      const current = latestSelection.current
      if (current.params.get('observation_id') === deletingId) {
        const next = new URLSearchParams(current.params)
        next.delete('observation_id')
        next.delete('view')
        setParams(next, { replace: true, state: current.state })
      }
      setDialog(null)
      setPageMessage('记录已删除；关联照片和原始批次仍然保留。')
      refreshList()
    } catch (error) {
      setDeleteError(message(error))
    } finally {
      setDeletePending(false)
    }
  }

  const listLoading = listState === 'loading'
  const nextCursor = listState === 'success' && page?.search === listSearch && page.result.has_more
    ? page.result.next_cursor : null

  return (
    <section className="workspace" aria-labelledby="observations-title">
      <div className="page-heading page-heading--records">
        <div>
          <p className="eyebrow">FIELD ARCHIVE / 02</p>
          <h1 id="observations-title" tabIndex={-1}>观察记录</h1>
        </div>
        <Link className="button button--compact" to="/">＋ 记一笔</Link>
      </div>

      <ObservationFilters
        busy={listLoading}
        client={client}
        initialValues={filterValues}
        key={filterKey}
        onClear={() => submitFilters()}
        onSubmit={submitFilters}
      />

      {pageMessage && <div className="success-box" role="status">{pageMessage}</div>}
      {listError && (
        <div className="error-box records-error" role="alert">
          <div>
            <strong>记录列表读取失败</strong>
            <span>{listError}</span>
            {items.length > 0 && <span>下面仍保留上一次成功读取的内容。</span>}
          </div>
          <button className="button button--secondary" onClick={refreshList} type="button">
            重试列表
          </button>
        </div>
      )}

      <div className="records-grid">
        <section className="panel records-panel" aria-labelledby="list-title">
          <div className="panel__heading">
            <div>
              <p className="eyebrow">RECENT SIGHTINGS</p>
              <h2 id="list-title" tabIndex={-1}>{filtered ? '筛选结果' : '最近记录'}</h2>
            </div>
            <span className="count-badge count-badge--purple">
              {listLoading && items.length > 0 ? '更新中…' : `${items.length} 条`}
            </span>
          </div>
          <ObservationList
            filtered={filtered}
            items={items}
            loading={listLoading}
            onSelect={selectObservation}
            selectedId={explicitId}
          />
          {explicitId && !detailOpen && !items.some((item) => item.observation_id === explicitId) && (
            <button className="button button--secondary" onClick={() => selectObservation(explicitId)} type="button">
              查看所选记录
            </button>
          )}
          {(cursor !== null || nextCursor) && (
            <nav aria-label="记录分页" className="records-pagination">
              {cursor !== null && (
                <button
                  className="button button--secondary"
                  disabled={listLoading}
                  onClick={() => goToPage(
                    listState === 'error' ? null : cursorHistory.at(-1) ?? null,
                    listState === 'error' ? [] : cursorHistory.slice(0, -1),
                  )}
                  type="button"
                >
                  {cursorHistory.length && listState !== 'error' ? '上一页' : '回到第一页'}
                </button>
              )}
              {nextCursor && (
                <button className="button button--secondary" onClick={() => goToPage(
                  nextCursor, [...cursorHistory, cursor],
                )} type="button">下一页</button>
              )}
            </nav>
          )}
        </section>

        <ObservationDetail
          detail={visibleDetail}
          error={detailId === selectedId ? detailError : null}
          loading={Boolean(selectedId && (detailId !== selectedId || detailState === 'loading'))}
          mobileOpen={detailOpen}
          onCloseMobile={closeDetail}
          onDelete={() => {
            if (!visibleDetail) return
            setDeleteError(null)
            setDialog({ kind: 'delete', target: visibleDetail })
          }}
          onEdit={() => visibleDetail && setDialog({ kind: 'edit', target: visibleDetail })}
          onRetry={() => selectedId && void loadDetail(selectedId)}
        />
      </div>

      {dialog?.kind === 'edit' && (
        <EditObservationDialog
          client={client}
          detail={dialog.target}
          onClose={() => setDialog(null)}
          onRefresh={() => {
            setDialog(null)
            if (selectedId === dialog.target.observation_id) void loadDetail(dialog.target.observation_id)
            else selectObservation(dialog.target.observation_id)
          }}
          onSave={(update) => saveObservation(dialog.target.observation_id, update)}
          open
        />
      )}
      {dialog?.kind === 'delete' && <ConfirmDialog
        confirmLabel="确认删除这条记录"
        description={`将删除“${dialog.target.species_label ?? '待确认物种'}”这条观察记录
          （${dialog.target.obs_date ?? '日期未记'} · ${dialog.target.place ?? '地点未记'}，记录 ID ${dialog.target.observation_id}）。
          照片文件和原始批次不会被删除。`}
        error={deleteError}
        onCancel={() => {
          setDialog(null)
          setDeleteError(null)
        }}
        onConfirm={() => void deleteObservation(dialog.target.observation_id)}
        open
        pending={deletePending}
        title="确定删除这条记录？"
      />}
    </section>
  )
}
