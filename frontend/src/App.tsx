import EvidenceExport from './pages/EvidenceExport'
import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom'
import { useAuthStore } from './stores/auth'
import Layout from './components/Layout'
import LoginPage from './pages/LoginPage'
import Dashboard from './pages/Dashboard'
import YardList from './pages/YardList'
import StockInList from './pages/StockInList'
import StockOutList from './pages/StockOutList'
import StocktakeList from './pages/StocktakeList'
import TemperatureList from './pages/TemperatureList'
import BlendCompare from './pages/BlendCompare'

function PrivateRoute({ children }: { children: React.ReactNode }) {
  const token = useAuthStore((s) => s.token)
  return token ? <>{children}</> : <Navigate to="/login" replace />
}

export default function App() {
  return (
    <BrowserRouter>
      <Routes>
        <Route path="/login" element={<LoginPage />} />
        <Route
          path="/"
          element={
            <PrivateRoute>
              <Layout />
            </PrivateRoute>
          }
        >
          <Route path="evidence-export" element={<EvidenceExport />} />
              <Route index element={<Navigate to="/dashboard" replace />} />
          <Route path="dashboard" element={<Dashboard />} />
          <Route path="yards" element={<YardList />} />
          <Route path="stock-in" element={<StockInList />} />
          <Route path="stock-out" element={<StockOutList />} />
          <Route path="stocktake" element={<StocktakeList />} />
          <Route path="blend-compare" element={<BlendCompare />} />
          <Route path="temperature" element={<TemperatureList />} />
        </Route>
      </Routes>
    </BrowserRouter>
  )
}
