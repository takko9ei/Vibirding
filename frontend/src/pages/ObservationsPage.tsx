import { useCallback, useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { apiClient, type ApiClient } from '../api/client.ts'
import type {
  ObservationDetail as ObservationDetailType,
  ObservationListQuery,
  ObservationSummary,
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

const emptyFilters: ObservationFilterValues = {
  species: '',
  place: '',
  date_from: '',
  date_to: '',
}

type LoadState = 'idle' | 'loading' | 'success' | 'error'
type RecordDialog = { kind: 'edit' | 'delete'; target: ObservationDetailType }

interface ObservationsPageProps {
  client?: ApiClient
}

function message(error: unknown): string {
  return error instanceof Error ? error.message : '请求失败，请稍后重试。'
}

function isFiltered(values: ObservationFilterValues): boolean {
  return Object.values(values).some((value) => value.trim() !== '')
}

function toObservationQuery(values: ObservationFilterValues): ObservationListQuery {
  const query: ObservationListQuery = { limit: 20 }
  const species = values.species.trim()
  const place = values.place.trim()
  if (species) query.species = species
  if (place) query.place = place
  if (values.date_from) query.date_from = values.date_from
  if (values.date_to) query.date_to = values.date_to
  return query
}

export function ObservationsPage({ client = apiClient }: ObservationsPageProps) {
  const [filterValues, setFilterValues] = useState<ObservationFilterValues>(emptyFilters)
  const [appliedFilters, setAppliedFilters] = useState<ObservationFilterValues>(emptyFilters)
  const [filterError, setFilterError] = useState<string | null>(null)
  const [items, setItems] = useState<ObservationSummary[]>([])
  const [listState, setListState] = useState<LoadState>('idle')
  const [listError, setListError] = useState<string | null>(null)
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [detail, setDetail] = useState<ObservationDetailType | null>(null)
  const [detailState, setDetailState] = useState<LoadState>('idle')
  const [detailError, setDetailError] = useState<string | null>(null)
  const [mobileDetailOpen, setMobileDetailOpen] = useState(false)
  const [dialog, setDialog] = useState<RecordDialog | null>(null)
  const [deletePending, setDeletePending] = useState(false)
  const [deleteError, setDeleteError] = useState<string | null>(null)
  const [pageMessage, setPageMessage] = useState<string | null>(null)
  const listRequest = useRef(0)
  const detailRequest = useRef(0)
  const detailPending = useRef(false)
  const selection = useRef<string | null>(null)
  const initialLoadStarted = useRef(false)

  const loadDetail = useCallback(async (observationId: string) => {
    const requestId = ++detailRequest.current
    detailPending.current = true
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

  const loadList = useCallback(async (
    filters: ObservationFilterValues,
    preferredId: string | null = null,
    knownDetail: ObservationDetailType | null = null,
  ) => {
    const requestId = ++listRequest.current
    setListState('loading')
    setListError(null)
    try {
      const response = await client.listObservations(toObservationQuery(filters))
      if (requestId !== listRequest.current) return
      setItems(response.items)
      setListState('success')

      const nextId =
        preferredId && response.items.some((item) => item.observation_id === preferredId)
          ? preferredId
          : response.items[0]?.observation_id ?? null
      selection.current = nextId
      setSelectedId(nextId)
      if (!nextId) {
        detailRequest.current += 1
        detailPending.current = false
        setDetail(null)
        setDetailState('idle')
        setDetailError(null)
      } else if (knownDetail && knownDetail.observation_id === nextId) {
        detailRequest.current += 1
        detailPending.current = false
        setDetail(knownDetail)
        setDetailState('success')
        setDetailError(null)
      } else {
        await loadDetail(nextId)
      }
    } catch (error) {
      if (requestId !== listRequest.current) return
      setListError(message(error))
      setListState('error')
      if (detailPending.current) {
        // A failed refresh must leave a retryable detail even if the old request never settles.
        detailRequest.current += 1
        detailPending.current = false
        setDetail(null)
        setDetailError('列表刷新失败，请重试详情。')
        setDetailState('error')
      }
    }
  }, [client, loadDetail])

  useEffect(() => {
    if (initialLoadStarted.current) return
    initialLoadStarted.current = true
    void loadList(emptyFilters)
  }, [loadList])

  function submitFilters(values: ObservationFilterValues) {
    if (values.date_from && values.date_to && values.date_from > values.date_to) {
      setFilterError('开始日期不能晚于结束日期。')
      return
    }
    setFilterError(null)
    setPageMessage(null)
    setAppliedFilters(values)
    setMobileDetailOpen(false)
    void loadList(values, selectedId)
  }

  function clearFilters() {
    setFilterValues(emptyFilters)
    setAppliedFilters(emptyFilters)
    setFilterError(null)
    setPageMessage(null)
    setMobileDetailOpen(false)
    void loadList(emptyFilters, selectedId)
  }

  function selectObservation(observationId: string) {
    selection.current = observationId
    setSelectedId(observationId)
    setMobileDetailOpen(true)
    setPageMessage(null)
    if (detail?.observation_id === observationId && detailState === 'success') return
    setDetail(null)
    void loadDetail(observationId)
  }

  async function saveObservation(targetId: string, update: ObservationUpdateRequest) {
    const updated = await client.updateObservation(targetId, update)
    if (selection.current === targetId) {
      detailRequest.current += 1
      detailPending.current = false
      setDetail(updated)
      setDetailState('success')
      setDetailError(null)
    }
    await loadList(appliedFilters, selection.current, updated)
  }

  async function deleteObservation(deletingId: string) {
    if (deletePending) return
    setDeletePending(true)
    setDeleteError(null)
    try {
      await client.deleteObservation(deletingId)
      setItems((current) => current.filter((item) => item.observation_id !== deletingId))
      if (selection.current === deletingId) {
        detailRequest.current += 1
        detailPending.current = false
        selection.current = null
        setSelectedId(null)
        setDetail(null)
        setDetailState('idle')
        setDetailError(null)
        setMobileDetailOpen(false)
      }
      setDialog(null)
      setPageMessage('记录已删除；关联照片和原始批次仍然保留。')
      await loadList(appliedFilters, selection.current)
    } catch (error) {
      setDeleteError(message(error))
    } finally {
      setDeletePending(false)
    }
  }

  const listLoading = listState === 'loading'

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
        error={filterError}
        onChange={setFilterValues}
        onClear={clearFilters}
        onSubmit={submitFilters}
        values={filterValues}
      />

      {pageMessage && <div className="success-box" role="status">{pageMessage}</div>}
      {listError && (
        <div className="error-box records-error" role="alert">
          <div>
            <strong>记录列表读取失败</strong>
            <span>{listError}</span>
            {items.length > 0 && <span>下面仍保留上一次成功读取的内容。</span>}
          </div>
          <button className="button button--secondary" onClick={() => void loadList(appliedFilters, selectedId)} type="button">
            重试列表
          </button>
        </div>
      )}

      <div className="records-grid">
        <section className="panel records-panel" aria-labelledby="list-title">
          <div className="panel__heading">
            <div>
              <p className="eyebrow">RECENT SIGHTINGS</p>
              <h2 id="list-title">{isFiltered(appliedFilters) ? '筛选结果' : '最近记录'}</h2>
            </div>
            <span className="count-badge count-badge--purple">
              {listLoading && items.length > 0 ? '更新中…' : `${items.length} 条`}
            </span>
          </div>
          <ObservationList
            filtered={isFiltered(appliedFilters)}
            items={items}
            loading={listLoading}
            onSelect={selectObservation}
            selectedId={selectedId}
          />
        </section>

        <ObservationDetail
          detail={detail}
          error={detailError}
          loading={detailState === 'loading'}
          mobileOpen={mobileDetailOpen}
          onCloseMobile={() => setMobileDetailOpen(false)}
          onDelete={() => {
            if (!detail) return
            setDeleteError(null)
            setDialog({ kind: 'delete', target: detail })
          }}
          onEdit={() => detail && setDialog({ kind: 'edit', target: detail })}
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
            if (selection.current === dialog.target.observation_id) void loadDetail(dialog.target.observation_id)
          }}
          onSave={(update) => saveObservation(dialog.target.observation_id, update)}
          open
        />
      )}
      {dialog?.kind === 'delete' && <ConfirmDialog
        confirmLabel="确认删除这条记录"
        description={`将删除“${dialog.target.species_label ?? '待确认物种'}”这条观察记录。照片文件和原始批次不会被删除。`}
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
