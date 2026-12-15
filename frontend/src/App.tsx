import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'
import { Layout } from './components/Layout'
import { MissionControl } from './pages/MissionControl'
import { MemoryPage } from './pages/MemoryPage'
import { HandoffsPage } from './pages/HandoffsPage'
import { AutonomyRunsPage } from './pages/AutonomyRunsPage'
import { ApprovalCenter } from './pages/ApprovalCenter'
import { AIPlanningPage } from './pages/AIPlanningPage'
import { SystemHealthPage } from './pages/SystemHealthPage'

function App() {
  return (
    <BrowserRouter>
      <Routes>
        <Route element={<Layout />}>
          <Route path="/" element={<MissionControl />} />
          <Route path="/memory" element={<MemoryPage />} />
          <Route path="/handoffs" element={<HandoffsPage />} />
          <Route path="/runs" element={<AutonomyRunsPage />} />
          <Route path="/approvals" element={<ApprovalCenter />} />
          <Route path="/planning" element={<AIPlanningPage />} />
          <Route path="/health" element={<SystemHealthPage />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Route>
      </Routes>
    </BrowserRouter>
  )
}

export default App
