import { lazy, Suspense } from 'react';
import { Navigate, Route, Routes } from 'react-router-dom';
const PlatformTools = lazy(() => import('./pages/PlatformTools'));
import Layout from './components/Layout';
const StaffAccess = lazy(() => import('./pages/StaffAccess'));
import Dashboard from './pages/Dashboard';
const Orders = lazy(() => import('./pages/Orders'));
const Restaurants = lazy(() => import('./pages/Restaurants'));
const Riders = lazy(() => import('./pages/Riders'));
const Customers = lazy(() => import('./pages/Customers'));
const Payouts = lazy(() => import('./pages/Payouts'));
const SupportCentre = lazy(() => import('./pages/SupportCentre'));
const Fraud = lazy(() => import('./pages/Fraud'));
const Support = lazy(() => import('./pages/Support'));
const Settings = lazy(() => import('./pages/Settings'));

export default function App() {
  return (
    <Suspense fallback={<main className="card" style={{padding:"1rem"}} role="status">Loading screen…</main>}>
    <Routes>
      <Route element={<Layout />}>
        <Route path="staff-access" element={<StaffAccess />} />
        <Route index element={<Dashboard />} />
        <Route path="orders" element={<Orders />} />
        <Route path="restaurants" element={<Restaurants />} />
        <Route path="riders" element={<Riders />} />
        <Route path="customers" element={<Customers />} />
        <Route path="payouts" element={<Payouts />} />
        <Route path="support" element={<Support />} />
        <Route path="fraud" element={<Fraud />} />
        <Route path="support-center" element={<SupportCentre />} />
        <Route path="settings" element={<Settings />} />
        <Route path="tools" element={<PlatformTools />} />
        <Route path="tools/:module" element={<PlatformTools />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
    </Suspense>
  );
}
