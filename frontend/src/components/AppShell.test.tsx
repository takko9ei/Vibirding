import { fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { expect, it } from 'vitest'
import { AppShell } from './AppShell.tsx'

it('shows the bird brand and opens project help without adding a route', async () => {
  // jsdom omits the native dialog methods.
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  HTMLDialogElement.prototype.close = function () { this.open = false }
  const user = userEvent.setup()
  const view = render(<MemoryRouter><AppShell /></MemoryRouter>)
  try {
    const brand = screen.getByRole('link', { name: 'Vibirding 首页' })
    expect(brand.querySelector('svg path')).not.toBeNull()
    expect(within(screen.getByRole('navigation', { name: '主导航' })).getAllByRole('link')
      .map((link) => link.getAttribute('href'))).toEqual(['/', '/observations', '/life-list', '/outings', '/dialogue-query'])

    const help = screen.getByRole('button', { name: '帮助' })
    await user.click(help)
    const dialog = screen.getByRole('dialog', { name: '关于 Vibirding' })
    expect(within(dialog).getByText(/v2\.0/)).toBeTruthy()
    expect(within(dialog).getByText(/PostgreSQL/)).toBeTruthy()
    expect(within(dialog).getByText(/DeepSeek.*懂鸟/)).toBeTruthy()
    expect(document.activeElement).toBe(within(dialog).getByRole('button', { name: '关闭' }))
    fireEvent(dialog, new Event('cancel', { cancelable: true }))
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(document.activeElement).toBe(help)
  } finally {
    view.unmount()
  }
})
