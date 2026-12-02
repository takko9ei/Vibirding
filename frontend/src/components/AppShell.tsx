import { useState } from 'react'
import { NavLink, Outlet } from 'react-router-dom'
import { Modal } from './Modal.tsx'

function navClassName({ isActive }: { isActive: boolean }) {
  return isActive ? 'top-nav__link top-nav__link--active' : 'top-nav__link'
}

export function AppShell() {
  const [helpOpen, setHelpOpen] = useState(false)

  return (
    <div className="app-shell">
      <header className="site-header">
        <div className="topbar">
          <NavLink className="brand" to="/" aria-label="Vibirding 首页">
            <span className="brand__mark" aria-hidden="true">
              <svg width="28" height="28" viewBox="0 0 32 32" fill="currentColor" focusable="false">
                <path d="M4 10l8 5c2-1 4-3 5-5 1-3 3-5 6-5 3 0 5 2 6 4l3 2-4 1c-1 5-4 9-9 11l1 4h-2l-2-4h-3l-2 4H9l2-5c-3-1-5-3-6-6l-3-3 6 2z" />
                <circle cx="24" cy="9" r="1" />
              </svg>
            </span>
            <span className="brand__name">VIBIRDING</span>
          </NavLink>

          <nav className="top-nav" aria-label="主导航">
            <NavLink className={navClassName} end to="/">
              记一笔
            </NavLink>
            <NavLink className={navClassName} to="/observations">
              观察记录
            </NavLink>
            <NavLink className={navClassName} to="/life-list">
              生涯清单
            </NavLink>
            <NavLink className={navClassName} to="/outings">
              经历
            </NavLink>
            <NavLink className={navClassName} to="/dialogue-query">
              对话查询
            </NavLink>
          </nav>

          <button className="help-button" type="button" aria-haspopup="dialog" onClick={() => setHelpOpen(true)}>
            帮助
          </button>
        </div>
      </header>

      <main className="page-shell">
        <Outlet />
      </main>

      {helpOpen && (
        <Modal className="dialog dialog--help" labelledBy="project-help-title" onClose={() => setHelpOpen(false)}>
          <div className="dialog__heading">
            <h2 id="project-help-title">关于 Vibirding</h2>
            <button type="button" aria-label="关闭" onClick={() => setHelpOpen(false)} data-initial-focus>×</button>
          </div>
          <p>v2.0 · 个人观鸟记录本和媒体库。</p>
          <p>观测记录在确认后保存到 PostgreSQL。上传的照片保存在本地媒体库。</p>
          <p>整理时，笔记文本会发送给 DeepSeek 拆分，照片会发送给懂鸟鉴种。对话会把问题发送给 DeepSeek 解析查询条件或拟议的修改。</p>
        </Modal>
      )}
    </div>
  )
}
