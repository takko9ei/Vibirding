import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError, type ApiClient } from '../api/client.ts'
import type { ObservationDetail, ObservationSummary } from '../api/types.ts'
import { ObservationsPage } from './ObservationsPage.tsx'

;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const observationId1 = '00000000-0000-0000-0000-000000000501'
const observationId2 = '00000000-0000-0000-0000-000000000502'
const speciesId = '00000000-0000-0000-0000-000000000601'

const summary1: ObservationSummary = {
  observation_id: observationId1,
  timestamp: '2026-09-07T08:00:00Z',
  species_label: '家燕',
  species_id: speciesId,
  count: 3,
  place: '井之头公园',
  obs_date: '2026-09-07',
  time_of_day: '傍晚',
  photo_count: 1,
  thumbnail_url: '/media/swallow.jpg',
}

const summary2: ObservationSummary = {
  ...summary1,
  observation_id: observationId2,
  species_label: '鸬鹚',
  species_id: '00000000-0000-0000-0000-000000000602',
  count: 1,
  photo_count: 0,
  thumbnail_url: null,
}

function detailFrom(summary: ObservationSummary): ObservationDetail {
  return {
    ...summary,
    version: 1,
    behavior: '贴水飞行',
    raw_note: `原文：${summary.species_label}`,
    confidence: 0.92,
    source: 'user',
    flags: ['season_checked'],
    photos: summary.photo_count ? [
      {
        media_id: '00000000-0000-0000-0000-000000000701',
        url: '/media/swallow.jpg',
        original_filename: 'swallow.jpg',
        mime_type: 'image/jpeg',
        size_bytes: 1024,
      },
    ] : [],
    session: {
      session_id: '00000000-0000-0000-0000-000000000801',
      created_at: '2026-09-07T08:00:00Z',
      raw_text: '今天在公园看到了家燕和鸬鹚。',
      status: 'completed',
    },
  }
}

function makeClient(overrides: Partial<ApiClient> = {}): ApiClient {
  return {
    uploadMedia: vi.fn(),
    parse: vi.fn(),
    createObservations: vi.fn(),
    listObservations: vi.fn().mockResolvedValue({ items: [summary1, summary2] }),
    getObservation: vi.fn().mockImplementation((id: string) =>
      Promise.resolve(detailFrom(id === observationId1 ? summary1 : summary2)),
    ),
    updateObservation: vi.fn(),
    deleteObservation: vi.fn(),
    searchSpecies: vi.fn(),
    ...overrides,
  } as ApiClient
}

function renderPage(client: ApiClient) {
  return render(
    <MemoryRouter>
      <ObservationsPage client={client} />
    </MemoryRouter>,
  )
}

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((done) => {
    resolve = done
  })
  return { promise, resolve }
}

beforeEach(() => {
  // jsdom does not implement native dialogs or media queries.
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  HTMLDialogElement.prototype.close = function () { this.open = false }
  mockMobile(false)
})

function mockMobile(matches: boolean) {
  vi.stubGlobal('matchMedia', () => ({
    matches,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }))
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

describe('ObservationsPage', () => {
  it('loads the default list and first detail from the API', async () => {
    const client = makeClient()
    renderPage(client)

    await screen.findByRole('heading', { name: '家燕' })
    expect(client.listObservations).toHaveBeenCalledWith({ limit: 20 })
    expect(client.getObservation).toHaveBeenCalledWith(observationId1)
    expect(screen.getByText('今天在公园看到了家燕和鸬鹚。')).toBeTruthy()
    expect(screen.getByAltText('swallow.jpg')).toBeTruthy()
  })

  it('validates dates locally and distinguishes a filtered empty result', async () => {
    const user = userEvent.setup()
    const listObservations = vi
      .fn()
      .mockResolvedValueOnce({ items: [summary1] })
      .mockResolvedValueOnce({ items: [] })
    const client = makeClient({ listObservations })
    renderPage(client)
    await screen.findByRole('heading', { name: '家燕' })

    await user.type(screen.getByLabelText('开始日期'), '2026-09-09')
    await user.type(screen.getByLabelText('结束日期'), '2026-09-01')
    await user.click(screen.getByRole('button', { name: '筛选' }))
    expect(screen.getByText('开始日期不能晚于结束日期。')).toBeTruthy()
    expect(listObservations).toHaveBeenCalledTimes(1)

    await user.clear(screen.getByLabelText('开始日期'))
    await user.clear(screen.getByLabelText('结束日期'))
    await user.type(screen.getByLabelText('鸟种'), '不存在的鸟')
    await user.click(screen.getByRole('button', { name: '筛选' }))

    await screen.findByText('没有符合筛选条件的记录')
    expect(listObservations).toHaveBeenLastCalledWith({ limit: 20, species: '不存在的鸟' })
  })

  it('keeps a persistent list error and retries explicitly', async () => {
    const user = userEvent.setup()
    const listObservations = vi
      .fn()
      .mockRejectedValueOnce(new Error('数据库暂不可用'))
      .mockResolvedValueOnce({ items: [summary1] })
    const client = makeClient({ listObservations })
    renderPage(client)

    await screen.findByText('数据库暂不可用')
    await user.click(screen.getByRole('button', { name: '重试列表' }))

    await screen.findByRole('heading', { name: '家燕' })
    expect(listObservations).toHaveBeenCalledTimes(2)
  })

  it('ignores an older detail response after the user selects another record', async () => {
    const user = userEvent.setup()
    const first = deferred<ObservationDetail>()
    const getObservation = vi.fn().mockImplementation((id: string) =>
      id === observationId1 ? first.promise : Promise.resolve(detailFrom(summary2)),
    )
    const client = makeClient({ getObservation })
    renderPage(client)

    const cormorantRow = await screen.findByRole('button', { name: /鸬鹚/ })
    await user.click(cormorantRow)
    await screen.findByRole('heading', { name: '鸬鹚' })

    await act(() => {
      first.resolve(detailFrom(summary1))
    })
    expect(screen.getByRole('heading', { name: '鸬鹚' })).toBeTruthy()
    expect(screen.queryByRole('heading', { name: '家燕' })).toBeNull()
  })

  it('retries a failed detail request without reloading the list', async () => {
    const user = userEvent.setup()
    const getObservation = vi
      .fn()
      .mockRejectedValueOnce(new Error('详情超时'))
      .mockResolvedValueOnce(detailFrom(summary1))
    const client = makeClient({ getObservation })
    renderPage(client)

    await screen.findByText('详情超时')
    await user.click(screen.getByRole('button', { name: '重试详情' }))

    await screen.findByRole('heading', { name: '家燕' })
    expect(client.listObservations).toHaveBeenCalledTimes(1)
    expect(getObservation).toHaveBeenCalledTimes(2)
  })

  it('offers detail recovery when a list refresh fails during a pending detail', async () => {
    const user = userEvent.setup()
    const firstDetail = deferred<ObservationDetail>()
    const getObservation = vi.fn()
      .mockReturnValueOnce(firstDetail.promise)
      .mockResolvedValueOnce(detailFrom(summary1))
    const listObservations = vi.fn()
      .mockResolvedValueOnce({ items: [summary1] })
      .mockRejectedValueOnce(new Error('列表刷新超时'))
    renderPage(makeClient({ getObservation, listObservations }))

    await screen.findByText('正在加载详情')
    await user.click(screen.getByRole('button', { name: '筛选' }))
    await screen.findByText('列表刷新超时')
    expect(screen.queryByText('正在加载详情')).toBeNull()
    await user.click(screen.getByRole('button', { name: '重试详情' }))
    await screen.findByRole('heading', { name: '家燕' })
    await act(() => firstDetail.resolve({ ...detailFrom(summary1), species_label: '旧请求' }))
    expect(screen.queryByRole('heading', { name: '旧请求' })).toBeNull()
    expect(screen.getByRole('heading', { name: '家燕' })).toBeTruthy()
  })

  it.each([
    { open: '编辑记录', action: '保存修改', kind: 'dialog' as const },
    { open: '删除记录', action: '确认删除这条记录', kind: 'alertdialog' as const },
  ])('keeps the target of $open when an in-flight list refresh changes selection', async ({ open, action, kind }) => {
    const user = userEvent.setup()
    const refresh = deferred<{ items: ObservationSummary[] }>()
    const listObservations = vi.fn()
      .mockResolvedValueOnce({ items: [summary1, summary2] })
      .mockReturnValueOnce(refresh.promise)
      .mockResolvedValue({ items: [summary2] })
    const updateObservation = vi.fn().mockResolvedValue(detailFrom(summary1))
    const deleteObservation = vi.fn().mockResolvedValue(undefined)
    renderPage(makeClient({ listObservations, updateObservation, deleteObservation }))

    await screen.findByRole('heading', { name: '家燕' })
    await user.click(screen.getByRole('button', { name: '筛选' }))
    await user.click(screen.getByRole('button', { name: open }))
    const dialog = screen.getByRole(kind)
    await act(() => refresh.resolve({ items: [summary2] }))
    await waitFor(() => expect(listObservations).toHaveBeenCalledTimes(2))
    if (kind === 'dialog') {
      expect((within(dialog).getByLabelText('物种') as HTMLInputElement).value).toBe('家燕')
    } else {
      expect(within(dialog).getByText(/将删除“家燕”/)).toBeTruthy()
    }
    await user.click(within(dialog).getByRole('button', { name: action }))
    if (kind === 'dialog') {
      expect(updateObservation).toHaveBeenCalledWith(observationId1, expect.anything())
    } else {
      expect(deleteObservation).toHaveBeenCalledWith(observationId1)
    }
    await waitFor(() => expect(screen.queryByRole(kind)).toBeNull())
  })

  it('uses species suggestions, preserves failed edits, and refreshes after saving', async () => {
    const user = userEvent.setup()
    const updated = {
      ...detailFrom(summary1),
      species_label: '普通楼燕',
      species_id: '00000000-0000-0000-0000-000000000603',
      place: '葛西临海公园',
    }
    const updateObservation = vi
      .fn()
      .mockRejectedValueOnce(new Error('保存冲突'))
      .mockResolvedValueOnce(updated)
    const searchSpecies = vi.fn().mockResolvedValue({
      items: [
        {
          species_id: updated.species_id,
          canonical_chinese_name: '普通楼燕',
          scientific_name: 'Apus apus',
          aliases: ['楼燕'],
        },
      ],
    })
    const client = makeClient({ updateObservation, searchSpecies })
    renderPage(client)
    await screen.findByRole('heading', { name: '家燕' })

    await user.click(screen.getByRole('button', { name: '编辑记录' }))
    const dialog = screen.getByRole('dialog', { name: '编辑观察记录' })
    const speciesInput = within(dialog).getByLabelText('物种')
    await user.clear(speciesInput)
    await user.type(speciesInput, '楼燕')
    await user.click(await screen.findByRole('option', { name: /普通楼燕/ }))
    const placeInput = within(dialog).getByLabelText('地点')
    await user.clear(placeInput)
    await user.type(placeInput, '葛西临海公园')
    await user.click(within(dialog).getByRole('button', { name: '保存修改' }))

    await screen.findByText('保存冲突')
    expect((placeInput as HTMLInputElement).value).toBe('葛西临海公园')
    await user.click(within(dialog).getByRole('button', { name: '保存修改' }))

    await waitFor(() => expect(screen.queryByRole('dialog', { name: '编辑观察记录' })).toBeNull())
    expect(updateObservation).toHaveBeenLastCalledWith(
      observationId1,
      expect.objectContaining({
        species_label: '普通楼燕',
        species_id: updated.species_id,
        place: '葛西临海公园',
      }),
    )
    expect(client.listObservations).toHaveBeenCalledTimes(2)
  })

  it('keeps stale edits on conflict and uses the new version after refresh', async () => {
    const user = userEvent.setup()
    const original = { ...detailFrom(summary1), version: 1 }
    const latest = { ...original, place: '另一窗口的地点', version: 2 }
    const getObservation = vi.fn().mockResolvedValueOnce(original).mockResolvedValue(latest)
    const updateObservation = vi.fn()
      .mockRejectedValueOnce(new ApiError(409, 'stale version'))
      .mockResolvedValueOnce({ ...latest, version: 3 })
    renderPage(makeClient({ getObservation, updateObservation }))
    await user.click(await screen.findByRole('button', { name: '编辑记录' }))

    const dialog = screen.getByRole('dialog', { name: '编辑观察记录' })
    const place = within(dialog).getByLabelText<HTMLInputElement>('地点')
    await user.clear(place)
    await user.type(place, '未保存地点')
    const save = within(dialog).getByRole<HTMLButtonElement>('button', { name: '保存修改' })
    await user.click(save)
    await within(dialog).findByText('记录已更新，请刷新')
    expect(place.value).toBe('未保存地点')
    expect(save.disabled).toBe(true)
    expect(updateObservation).toHaveBeenCalledExactlyOnceWith(observationId1, expect.objectContaining({ version: 1 }))

    await user.click(within(dialog).getByRole('button', { name: '刷新记录' }))
    await waitFor(() => expect(screen.queryByRole('dialog', { name: '编辑观察记录' })).toBeNull())
    expect(getObservation).toHaveBeenCalledTimes(2)
    await user.click(await screen.findByRole('button', { name: '编辑记录' }))
    const freshDialog = screen.getByRole('dialog', { name: '编辑观察记录' })
    expect(within(freshDialog).getByLabelText<HTMLInputElement>('地点').value).toBe(latest.place)
    await user.click(within(freshDialog).getByRole('button', { name: '保存修改' }))
    await waitFor(() => expect(screen.queryByRole('dialog', { name: '编辑观察记录' })).toBeNull())
    expect(updateObservation).toHaveBeenLastCalledWith(observationId1, expect.objectContaining({ version: 2 }))
  })

  it('requires delete confirmation, retries failure, and blocks duplicate pending deletes', async () => {
    const user = userEvent.setup()
    const pendingDelete = deferred<void>()
    const deleteObservation = vi
      .fn()
      .mockRejectedValueOnce(new Error('删除暂时失败'))
      .mockReturnValueOnce(pendingDelete.promise)
    const listObservations = vi
      .fn()
      .mockResolvedValueOnce({ items: [summary1] })
      .mockResolvedValueOnce({ items: [] })
    const client = makeClient({ deleteObservation, listObservations })
    renderPage(client)
    await screen.findByRole('heading', { name: '家燕' })

    await user.click(screen.getByRole('button', { name: '删除记录' }))
    expect(deleteObservation).not.toHaveBeenCalled()
    const confirm = screen.getByRole('button', { name: '确认删除这条记录' })
    await user.click(confirm)
    await screen.findByText('删除暂时失败')
    await user.click(screen.getByRole('button', { name: '确认删除这条记录' }))
    await user.click(screen.getByRole('button', { name: '正在删除…' }))
    expect(deleteObservation).toHaveBeenCalledTimes(2)

    await act(async () => {
      pendingDelete.resolve()
      await pendingDelete.promise
      await new Promise((resolve) => window.setTimeout(resolve, 0))
    })
    await screen.findByText('记录已删除；关联照片和原始批次仍然保留。')
    expect(client.listObservations).toHaveBeenCalledTimes(2)
  })

  it('opens and closes the same detail panel for the mobile layout', async () => {
    mockMobile(true)
    const user = userEvent.setup()
    const client = makeClient()
    const { container } = renderPage(client)
    await user.click(await screen.findByRole('button', { name: /鸬鹚/ }))
    expect(container.querySelector('.detail-panel--mobile-open')).toBeTruthy()
    await user.click(screen.getByRole('button', { name: '关闭记录详情' }))
    expect(container.querySelector('.detail-panel--mobile-open')).toBeNull()
  })
})
