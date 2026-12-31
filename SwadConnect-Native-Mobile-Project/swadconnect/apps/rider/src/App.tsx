import { lazy, Suspense } from 'react';
import { Navigate, Route, Routes } from 'react-router-dom';
const RiderTools = lazy(() => import('./pages/RiderTools'));
import Layout from './components/Layout';
import Home from './pages/Home';
const Deliveries = lazy(() => import('./pages/Deliveries'));
const Earnings = lazy(() => import('./pages/Earnings'));
const Incentives = lazy(() => import('./pages/Incentives'));
const Profile = lazy(() => import('./pages/Profile'));
const SupportCentre = lazy(() => import('./pages/SupportCentre'));
const Safety = lazy(() => import('./pages/Safety'));
const Help = lazy(() => import('./pages/Help'));

export default function App() {
  return (
    <Suspense fallback={<main className="card" style={{padding:"1rem"}} role="status">Loading screen…</main>}>
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<Home />} />
        <Route path="deliveries" element={<Deliveries />} />
        <Route path="earnings" element={<Earnings />} />
        <Route path="incentives" element={<Incentives />} />
        <Route path="profile" element={<Profile />} />
        <Route path="help" element={<Help />} />
        <Route path="safety" element={<Safety />} />
        <Route path="support-center" element={<SupportCentre />} />
        <Route path="tools" element={<RiderTools />} />
        <Route path="tools/:module" element={<RiderTools />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
    </Suspense>
  );
}
