import { useEffect } from 'react'

interface ConfirmDialogProps {
  open: boolean
  title: string
  description: string
  confirmLabel: string
  pending: boolean
  error: string | null
  onCancel: () => void
  onConfirm: () => void
}

export function ConfirmDialog({
  open,
  title,
  description,
  confirmLabel,
  pending,
  error,
  onCancel,
  onConfirm,
}: ConfirmDialogProps) {
  useEffect(() => {
    if (!open) return undefined
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape' && !pending) onCancel()
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [onCancel, open, pending])

  if (!open) return null

  return (
    <div
      className="dialog-backdrop"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget && !pending) onCancel()
      }}
    >
      <section
        aria-describedby="confirm-description"
        aria-labelledby="confirm-title"
        aria-modal="true"
        className="dialog dialog--confirm"
        role="alertdialog"
      >
        <span className="dialog__mark" aria-hidden="true">!</span>
        <div>
          <p className="eyebrow">PLEASE CONFIRM</p>
          <h2 id="confirm-title">{title}</h2>
          <p id="confirm-description">{description}</p>
        </div>
        {error && (
          <div className="error-box" role="alert">
            <strong>删除失败</strong>
            <span>{error}</span>
          </div>
        )}
        <div className="dialog__actions">
          <button className="button button--secondary" disabled={pending} onClick={onCancel} type="button">
            取消
          </button>
          <button className="button button--danger" disabled={pending} onClick={onConfirm} type="button">
            {pending ? '正在删除…' : confirmLabel}
          </button>
        </div>
      </section>
    </div>
  )
}
