import { lazy, Suspense } from 'react';
import { Navigate, Route, Routes } from 'react-router-dom';
const BusinessTools = lazy(() => import('./pages/BusinessTools'));
import Layout from './components/Layout';
const StaffAccess = lazy(() => import('./pages/StaffAccess'));
import Overview from './pages/Overview';
const Orders = lazy(() => import('./pages/Orders'));
const Reviews = lazy(() => import('./pages/Reviews'));
const Menu = lazy(() => import('./pages/Menu'));
const Insights = lazy(() => import('./pages/Insights'));
const Payouts = lazy(() => import('./pages/Payouts'));
const Offers = lazy(() => import('./pages/Offers'));
const Ads = lazy(() => import('./pages/Ads'));
const Staff = lazy(() => import('./pages/Staff'));
const SupportCentre = lazy(() => import('./pages/SupportCentre'));
const Safety = lazy(() => import('./pages/Safety'));
const Help = lazy(() => import('./pages/Help'));
const Profile = lazy(() => import('./pages/Profile'));

export default function App() {
  return (
    <Suspense fallback={<main className="card" style={{padding:"1rem"}} role="status">Loading screen…</main>}>
    <Routes>
      <Route element={<Layout />}>
        <Route path="staff-access" element={<StaffAccess />} />
        <Route index element={<Overview />} />
        <Route path="orders" element={<Orders />} />
        <Route path="reviews" element={<Reviews />} />
        <Route path="menu" element={<Menu />} />
        <Route path="insights" element={<Insights />} />
        <Route path="payouts" element={<Payouts />} />
        <Route path="offers" element={<Offers />} />
        <Route path="ads" element={<Ads />} />
        <Route path="staff" element={<Staff />} />
        <Route path="help" element={<Help />} />
        <Route path="safety" element={<Safety />} />
        <Route path="support-center" element={<SupportCentre />} />
        <Route path="profile" element={<Profile />} />
        <Route path="tools" element={<BusinessTools />} />
        <Route path="tools/:module" element={<BusinessTools />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
    </Suspense>
  );
}
