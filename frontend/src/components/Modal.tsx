import { useLayoutEffect, useRef, type ReactNode } from 'react'

interface ModalProps {
  children: ReactNode
  className: string
  labelledBy: string
  describedBy?: string
  role?: 'dialog' | 'alertdialog'
  onClose: () => void
  pending?: boolean
}

export function Modal({
  children, className, labelledBy, describedBy, role = 'dialog', onClose, pending,
}: ModalProps) {
  const ref = useRef<HTMLDialogElement>(null)

  useLayoutEffect(() => {
    const dialog = ref.current!
    const opener = document.activeElement
    dialog.showModal()
    dialog.querySelector<HTMLElement>('[data-initial-focus]')?.focus()
    return () => {
      dialog.close()
      if (opener instanceof HTMLElement && opener.isConnected) opener.focus()
      // A successful deletion or a filter change can remove the opener during this commit.
      queueMicrotask(() => {
        if (document.activeElement === document.body) {
          document.querySelector<HTMLElement>('#observations-title')?.focus()
        }
      })
    }
  }, [])

  return (
    <dialog
      aria-describedby={describedBy}
      aria-labelledby={labelledBy}
      aria-modal="true"
      className={className}
      onCancel={(event) => {
        event.preventDefault()
        if (!pending) onClose()
      }}
      onKeyDown={(event) => {
        if (event.key !== 'Tab') return
        const controls = event.currentTarget.querySelectorAll<HTMLElement>(
          'button:enabled, input:enabled, textarea:enabled, select:enabled, a[href]',
        )
        const first = controls[0]
        const last = controls[controls.length - 1]
        if (!first || !last) {
          event.preventDefault()
        } else if (event.shiftKey && document.activeElement === first) {
          event.preventDefault()
          last.focus()
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault()
          first.focus()
        }
      }}
      onClick={(event) => {
        if (pending || event.target !== event.currentTarget) return
        const { left, right, top, bottom } = event.currentTarget.getBoundingClientRect()
        if (event.clientX < left || event.clientX > right || event.clientY < top || event.clientY > bottom) onClose()
      }}
      ref={ref}
      role={role}
    >
      {children}
    </dialog>
  )
}
