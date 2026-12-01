import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { ApiClient } from '../api/client.ts'
import type { DraftObservation, ObservationSummary, ParseResult, QuickMemoParseResult } from '../api/types.ts'
import { CapturePage } from './CapturePage.tsx'

const mediaId = '00000000-0000-0000-0000-000000000101'
const secondMediaId = '00000000-0000-0000-0000-000000000102'

const draft: DraftObservation = {
  client_draft_id: 'draft-1',
  place: '井之头公园',
  obs_date: '2026-09-07',
  time_of_day: '傍晚',
  count: 3,
  behavior: '贴水飞行',
  raw_note: '看到三只家燕',
  species_label: '家燕',
  species_id: '00000000-0000-0000-0000-000000000201',
  confidence: null,
  source: 'user',
  flags: [],
  photo_ids: [],
  needs_confirmation: false,
}

const parsed: ParseResult = {
  draft_observations: [draft],
  unmatched_photos: [],
  warnings: [],
  job_status: 'completed',
}

function photo(name = 'bird.jpg'): File {
  return new File([new Uint8Array([0xff, 0xd8, 0xff, 0xd9])], name, {
    type: 'image/jpeg',
  })
}

function makeClient(overrides: Partial<ApiClient> = {}): ApiClient {
  return {
    uploadMedia: vi.fn().mockResolvedValue({ media_id: mediaId, hash: 'abc', url: '/media/abc.jpg' }),
    parse: vi.fn().mockResolvedValue(parsed),
    createObservations: vi.fn().mockResolvedValue({
      session_id: '00000000-0000-0000-0000-000000000301',
      created: [],
      failed: [],
    }),
    listObservations: vi.fn(),
    getObservation: vi.fn(),
    updateObservation: vi.fn(),
    deleteObservation: vi.fn(),
    searchSpecies: vi.fn(),
    ...overrides,
  } as ApiClient
}

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((done) => {
    resolve = done
  })
  return { promise, resolve }
}

beforeEach(() => {
  vi.spyOn(URL, 'createObjectURL').mockImplementation((file) => `blob:${(file as File).name}`)
  vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => undefined)
})

afterEach(() => {
  cleanup()
  localStorage.clear()
  vi.restoreAllMocks()
})

describe('CapturePage', () => {
  it('recovers an unparsed quick memo and its trip attachments after reload', async () => {
    const user = userEvent.setup()
    const text = '  1129 登户 早8-12\n一只家燕\n '
    const trip = {
      place: '登户', obs_date: '2026-11-29', time_of_day: '08:00–12:00',
      timezone: 'Asia/Tokyo', reference_date: '2026-11-30',
    } as const
    const quickMemo: QuickMemoParseResult = {
      ...parsed, raw_text: text, trip, media_ids: [mediaId], memo_status: 'unparsed',
      draft_observations: [], warnings: ['原文已保留，可以修改或重新整理。'],
    }
    const client = makeClient({
      parse: vi.fn().mockResolvedValueOnce(quickMemo).mockResolvedValueOnce({
        ...quickMemo, memo_status: 'parsed', warnings: [], draft_observations: [draft],
      }),
    })
    const page = render(<CapturePage client={client} />)
    fireEvent.change(screen.getByLabelText('观察笔记'), { target: { value: text } })
    await user.upload(screen.getByLabelText('选择照片'), photo())
    await screen.findByText('已上传')
    await user.click(screen.getByRole('button', { name: '整理快速备忘' }))
    await screen.findByText('原文已保留，可以修改或重新整理。')
    expect(client.parse).toHaveBeenCalledWith({
      mode: 'quick_memo', text, media_ids: [mediaId], reference_date: expect.stringMatching(/^\d{4}-\d{2}-\d{2}$/),
    })
    expect(screen.queryByRole('button', { name: /确认写入/ })).toBeNull()
    page.unmount()

    render(<CapturePage client={client} />)
    expect(screen.getByLabelText<HTMLTextAreaElement>('观察笔记').value).toBe(text)
    expect(screen.getByRole('img', { name: 'bird.jpg' }).getAttribute('src')).toBe('/media/abc.jpg')
    await user.click(screen.getByRole('button', { name: '重新整理快速备忘' }))
    expect(vi.mocked(client.parse).mock.calls[1]).toEqual(vi.mocked(client.parse).mock.calls[0])
    await screen.findByRole('button', { name: '确认写入 1 条' })
    expect(screen.queryByLabelText('照片归属')).toBeNull()
    await user.click(screen.getByRole('button', { name: '撤销整理' }))
    expect(screen.getByLabelText<HTMLTextAreaElement>('观察笔记').value).toBe(text)
    expect(screen.queryByRole('button', { name: /确认写入/ })).toBeNull()
    expect(client.createObservations).not.toHaveBeenCalled()
  })

  it('replays the same edited quick memo confirmation after reload', async () => {
    const user = userEvent.setup()
    const trip = {
      place: draft.place, obs_date: draft.obs_date, time_of_day: draft.time_of_day,
      timezone: 'Asia/Tokyo', reference_date: '2026-11-30',
    } as const
    const client = makeClient({
      parse: vi.fn().mockResolvedValue({
        ...parsed, trip, memo_status: 'parsed', raw_text: '家燕和鹗', media_ids: [],
        draft_observations: [draft, { ...draft, client_draft_id: 'draft-2', species_label: '鹗' }],
      }),
      createObservations: vi.fn()
        .mockRejectedValueOnce(new DOMException('Timed out', 'TimeoutError'))
        .mockResolvedValueOnce({ session_id: mediaId, created: [], failed: [] }),
    })
    const page = render(<CapturePage client={client} />)
    await user.type(screen.getByLabelText('观察笔记'), '家燕和鹗')
    await user.click(screen.getByRole('button', { name: '整理快速备忘' }))
    const confirm = await screen.findByRole('button', { name: '确认写入 2 条' })
    const [firstPlace, secondPlace] = screen.getAllByLabelText<HTMLInputElement>('地点')
    fireEvent.change(firstPlace, { target: { value: '登户' } })
    expect(secondPlace.value).toBe('登户')
    await user.click(confirm)
    await screen.findByRole('button', { name: '重试确认写入' })
    page.unmount()

    render(<CapturePage client={client} />)
    expect(screen.getByLabelText<HTMLTextAreaElement>('观察笔记').disabled).toBe(true)
    expect(screen.getByText(/2026-09-07 · 登户 · 傍晚 · Asia\/Tokyo/)).toBeTruthy()
    await user.click(screen.getByRole('button', { name: '重试确认写入' }))
    await screen.findByText('这批记录未能写入')
    expect(vi.mocked(client.createObservations).mock.calls[1]).toEqual(vi.mocked(client.createObservations).mock.calls[0])
  })

  it('starts a fresh capture after clearing both the quick memo and its attachment', async () => {
    const user = userEvent.setup()
    const client = makeClient({ parse: vi.fn().mockRejectedValue(new Error('模型超时')) })
    const page = render(<CapturePage client={client} />)
    const note = screen.getByLabelText('观察笔记')
    fireEvent.change(note, { target: { value: '一只家燕' } })
    await user.upload(screen.getByLabelText('选择照片'), photo())
    await screen.findByText('已上传')
    await user.click(screen.getByRole('button', { name: '整理快速备忘' }))
    await screen.findByText('模型超时')

    await user.clear(note)
    expect(screen.getByRole('button', { name: '重新整理快速备忘' })).toBeTruthy()
    await user.click(screen.getByRole('button', { name: '移除' }))
    expect(screen.getByRole('button', { name: '整理观察笔记' })).toBeTruthy()
    expect(screen.queryByRole('button', { name: '重新整理快速备忘' })).toBeNull()
    page.unmount()
    render(<CapturePage client={client} />)
    expect(screen.getByLabelText<HTMLTextAreaElement>('观察笔记').value).toBe('')
    expect(screen.queryByRole('img', { name: 'bird.jpg' })).toBeNull()
  })

  it.each(['最近 10 条', '最近10条记录'])('shows a read-only list for %s', async (query) => {
    const user = userEvent.setup()
    const item: ObservationSummary = {
      observation_id: 'obs-1', timestamp: '2026-09-07T08:00:00Z',
      count: 3, obs_date: '2026-09-07', place: '井之头公园', time_of_day: null,
      species_label: '家燕', species_id: null, thumbnail_url: null, photo_count: 0,
    }
    const listObservations = vi.fn().mockResolvedValue({ items: [item] })
    const client = makeClient({ listObservations })
    render(<CapturePage client={client} />)
    await user.type(screen.getByLabelText('观察笔记'), query)
    await user.click(screen.getByRole('button', { name: '查询最近记录' }))
    await screen.findByText('家燕')
    expect(listObservations).toHaveBeenCalledExactlyOnceWith({ limit: 10 })
    expect(client.parse).not.toHaveBeenCalled()
    expect(client.createObservations).not.toHaveBeenCalled()
    expect(screen.queryByRole('button', { name: /确认写入/ })).toBeNull()
  })

  it('shows a recoverable list error and empty result', async () => {
    const user = userEvent.setup()
    const listObservations = vi.fn()
      .mockRejectedValueOnce(new Error('读取超时'))
      .mockResolvedValueOnce({ items: [] })
    const client = makeClient({ listObservations })
    render(<CapturePage client={client} />)
    await user.type(screen.getByLabelText('观察笔记'), '最近1条')
    const query = screen.getByRole('button', { name: '查询最近记录' })
    await user.click(query)
    await screen.findByRole('alert')
    await user.click(query)
    await screen.findByText('还没有观察记录')
    expect(listObservations).toHaveBeenCalledTimes(2)
    expect(client.parse).not.toHaveBeenCalled()
  })

  it.each([
    { text: '最近 101 条', withPhoto: false },
    { text: '最近10条，今天看见家燕', withPhoto: false },
    { text: '最近10条', withPhoto: true },
  ])('keeps ambiguous input on the parse path ($text, photo: $withPhoto)', async ({ text, withPhoto }) => {
    const user = userEvent.setup()
    const client = makeClient()
    render(<CapturePage client={client} />)
    await user.type(screen.getByLabelText('观察笔记'), text)
    if (withPhoto) {
      await user.upload(screen.getByLabelText('选择照片'), photo())
      await screen.findByText('已上传')
    }
    await user.click(screen.getByRole('button', { name: '整理观察笔记' }))
    expect(client.parse).toHaveBeenCalledExactlyOnceWith({ text, media_ids: withPhoto ? [mediaId] : [] })
    expect(client.listObservations).not.toHaveBeenCalled()
  })

  it('parses text-only input without writing before confirmation', async () => {
    const user = userEvent.setup()
    const client = makeClient()
    render(<CapturePage client={client} />)

    await user.type(screen.getByLabelText('观察笔记'), '看到三只家燕')
    await user.click(screen.getByRole('button', { name: /整理观察笔记/ }))

    await waitFor(() =>
      expect((screen.getByLabelText('地点') as HTMLInputElement).value).toBe('井之头公园'),
    )
    expect(client.parse).toHaveBeenCalledWith({ text: '看到三只家燕', media_ids: [] })
    expect(client.createObservations).not.toHaveBeenCalled()
  })

  it('uploads and parses photo-only input', async () => {
    const user = userEvent.setup()
    const client = makeClient()
    render(<CapturePage client={client} />)

    await user.upload(screen.getByLabelText('选择照片'), photo())
    await screen.findByText('已上传')
    await user.click(screen.getByRole('button', { name: /整理观察笔记/ }))

    await waitFor(() => expect(client.parse).toHaveBeenCalledWith({ text: '', media_ids: [mediaId] }))
  })

  it('sends text and successful media IDs for mixed input', async () => {
    const user = userEvent.setup()
    const client = makeClient()
    render(<CapturePage client={client} />)

    await user.type(screen.getByLabelText('观察笔记'), '湖边一只鸬鹚')
    await user.upload(screen.getByLabelText('选择照片'), photo('cormorant.jpeg'))
    await screen.findByText('已上传')
    await user.click(screen.getByRole('button', { name: /整理观察笔记/ }))

    await waitFor(() =>
      expect(client.parse).toHaveBeenCalledWith({
        text: '湖边一只鸬鹚',
        media_ids: [mediaId],
      }),
    )
  })

  it('isolates an upload failure and allows an explicit retry', async () => {
    const user = userEvent.setup()
    const uploadMedia = vi
      .fn()
      .mockRejectedValueOnce(new Error('上传服务暂不可用'))
      .mockResolvedValueOnce({ media_id: mediaId, hash: 'abc', url: '/media/abc.jpg' })
    const client = makeClient({ uploadMedia })
    render(<CapturePage client={client} />)

    await user.upload(screen.getByLabelText('选择照片'), photo())
    await screen.findByText(/失败：上传服务暂不可用/)
    await user.click(screen.getByRole('button', { name: '重试' }))

    await screen.findByText('已上传')
    expect(uploadMedia).toHaveBeenCalledTimes(2)
  })

  it('requires a new preview after retrying a failed upload', async () => {
    const user = userEvent.setup()
    const retry = deferred<Awaited<ReturnType<ApiClient['uploadMedia']>>>()
    const uploadMedia = vi.fn()
      .mockRejectedValueOnce(new Error('上传服务暂不可用'))
      .mockReturnValueOnce(retry.promise)
    const client = makeClient({ uploadMedia })
    render(<CapturePage client={client} />)

    await user.upload(screen.getByLabelText('选择照片'), photo())
    await screen.findByText(/失败：上传服务暂不可用/)
    await user.type(screen.getByLabelText('观察笔记'), '看到三只家燕')
    await user.click(screen.getByRole('button', { name: /整理观察笔记/ }))
    const confirm = await screen.findByRole('button', { name: '确认写入 1 条' })
    expect(client.parse).toHaveBeenLastCalledWith({ text: '看到三只家燕', media_ids: [] })

    await user.click(screen.getByRole('button', { name: '重试' }))
    expect((confirm as HTMLButtonElement).disabled).toBe(true)
    retry.resolve({ media_id: mediaId, hash: 'abc', url: '/media/abc.jpg' })
    await screen.findByText('已上传')
    await user.click(confirm)
    expect(client.createObservations).not.toHaveBeenCalled()

    await user.click(screen.getByRole('button', { name: /重新整理观察笔记/ }))
    await waitFor(() => expect((confirm as HTMLButtonElement).disabled).toBe(false))
    expect(client.parse).toHaveBeenLastCalledWith({ text: '看到三只家燕', media_ids: [mediaId] })
    await user.click(confirm)
    expect(client.createObservations).toHaveBeenCalledWith(
      expect.objectContaining({ media_ids: [mediaId], confirmed: true }),
    )
  })

  it('preserves source input and retries a failed parse', async () => {
    const user = userEvent.setup()
    const parse = vi.fn().mockRejectedValueOnce(new Error('模型超时')).mockResolvedValueOnce(parsed)
    const client = makeClient({ parse })
    render(<CapturePage client={client} />)

    const note = screen.getByLabelText('观察笔记')
    await user.type(note, '看到三只家燕')
    await user.click(screen.getByRole('button', { name: /整理观察笔记/ }))
    await screen.findByText('模型超时')
    expect((note as HTMLTextAreaElement).value).toBe('看到三只家燕')

    await user.click(screen.getByRole('button', { name: /整理观察笔记/ }))
    await screen.findByRole('button', { name: '确认写入 1 条' })
    expect(parse).toHaveBeenCalledTimes(2)
  })

  it('edits a draft, reassigns a photo, confirms explicitly, and shows partial success', async () => {
    const user = userEvent.setup()
    const parseResult: ParseResult = {
      ...parsed,
      draft_observations: [
        { ...draft, photo_ids: [mediaId] },
        {
          ...draft,
          client_draft_id: 'draft-2',
          species_label: '鸬鹚',
          species_id: '00000000-0000-0000-0000-000000000202',
          raw_note: '又看到一只鸬鹚',
        },
      ],
    }
    const createObservations = vi.fn().mockResolvedValue({
      session_id: '00000000-0000-0000-0000-000000000301',
      created: [
        {
          client_draft_id: 'draft-1',
          observation_id: '00000000-0000-0000-0000-000000000401',
        },
      ],
      failed: [{ client_draft_id: 'draft-2', reason: '物种引用无效' }],
    })
    const client = makeClient({
      parse: vi.fn().mockResolvedValue(parseResult),
      createObservations,
    })
    render(<CapturePage client={client} />)

    await user.type(screen.getByLabelText('观察笔记'), '家燕和鸬鹚')
    await user.upload(screen.getByLabelText('选择照片'), photo())
    await screen.findByText('已上传')
    await user.click(screen.getByRole('button', { name: /整理观察笔记/ }))
    await screen.findByRole('button', { name: '确认写入 2 条' })

    const speciesInputs = screen.getAllByLabelText('物种')
    await user.clear(speciesInputs[0])
    await user.type(speciesInputs[0], '普通楼燕')
    await user.selectOptions(screen.getByLabelText('照片归属'), 'draft-2')
    expect(createObservations).not.toHaveBeenCalled()
    await user.click(screen.getByRole('button', { name: '确认写入 2 条' }))

    await screen.findByText('部分记录已写入')
    expect(screen.getByText('物种引用无效')).toBeTruthy()
    expect(createObservations).toHaveBeenCalledWith(
      expect.objectContaining({
        confirmed: true,
        media_ids: [mediaId],
        observations: [
          expect.objectContaining({
            client_draft_id: 'draft-1',
            species_label: '普通楼燕',
            species_id: null,
            needs_confirmation: true,
            photo_ids: [],
          }),
          expect.objectContaining({ client_draft_id: 'draft-2', photo_ids: [mediaId] }),
        ],
      }),
    )
  })

  it('retries an interrupted confirmation with the same token and request', async () => {
    const user = userEvent.setup()
    const createObservations = vi.fn()
      .mockRejectedValueOnce(new DOMException('Timed out', 'TimeoutError'))
      .mockResolvedValueOnce({ session_id: secondMediaId, created: [], failed: [] })
    render(<CapturePage client={makeClient({ createObservations })} />)

    const note = screen.getByLabelText<HTMLInputElement>('观察笔记')
    await user.type(note, '一只家燕')
    await user.click(screen.getByRole('button', { name: '整理观察笔记' }))
    await user.click(await screen.findByRole('button', { name: '确认写入 1 条' }))
    const retry = await screen.findByRole('button', { name: '重试确认写入' })
    expect(screen.getByRole('alert').textContent).toContain('可能已提交')
    expect(note.disabled).toBe(true)
    await user.click(retry)
    await screen.findByText('这批记录未能写入')
    expect(createObservations).toHaveBeenCalledTimes(2)
    expect(createObservations.mock.calls[0][0].client_token).toMatch(/^[a-f0-9-]{36}$/)
    expect(createObservations.mock.calls[1][0]).toEqual(createObservations.mock.calls[0][0])
  })

  it('blocks duplicate parse and confirm requests while each request is pending', async () => {
    const user = userEvent.setup()
    const parsePending = deferred<ParseResult>()
    const confirmPending = deferred<{
      session_id: string
      created: never[]
      failed: never[]
    }>()
    const parse = vi.fn().mockReturnValue(parsePending.promise)
    const createObservations = vi.fn().mockReturnValue(confirmPending.promise)
    const client = makeClient({ parse, createObservations })
    render(<CapturePage client={client} />)

    await user.type(screen.getByLabelText('观察笔记'), '一只家燕')
    const parseButton = screen.getByRole('button', { name: /整理观察笔记/ })
    await user.click(parseButton)
    await user.click(parseButton)
    expect(parse).toHaveBeenCalledTimes(1)

    parsePending.resolve(parsed)
    const confirmButton = await screen.findByRole('button', { name: '确认写入 1 条' })
    await user.click(confirmButton)
    await user.click(confirmButton)
    expect(createObservations).toHaveBeenCalledTimes(1)

    confirmPending.resolve({
      session_id: secondMediaId,
      created: [],
      failed: [],
    })
    await screen.findByText('这批记录未能写入')
  })
})
