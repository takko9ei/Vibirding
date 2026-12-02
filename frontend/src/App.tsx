import { Navigate, Route, Routes } from 'react-router-dom'
import { AppShell } from './components/AppShell.tsx'
import { CapturePage } from './pages/CapturePage.tsx'
import { DialogueQueryPage } from './pages/DialogueQueryPage.tsx'
import { LifeListPage } from './pages/LifeListPage.tsx'
import { ObservationsPage } from './pages/ObservationsPage.tsx'
import { OutingsPage } from './pages/OutingsPage.tsx'

function App() {
  return (
    <Routes>
      <Route element={<AppShell />}>
        <Route index element={<CapturePage />} />
        <Route path="observations" element={<ObservationsPage />} />
        <Route path="life-list" element={<LifeListPage />} />
        <Route path="outings" element={<OutingsPage />} />
        <Route path="dialogue-query" element={<DialogueQueryPage />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  )
}

export default App
