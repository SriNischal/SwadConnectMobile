import { lazy, Suspense } from 'react';
import { Navigate, Route, Routes } from 'react-router-dom';
const Services = lazy(() => import('./pages/Services'));
import Layout from './components/Layout';
import Home from './pages/Home';
const RestaurantPage = lazy(() => import('./pages/Restaurant'));
const Search = lazy(() => import('./pages/Search'));
const Checkout = lazy(() => import('./pages/Checkout'));
const Track = lazy(() => import('./pages/Track'));
const Orders = lazy(() => import('./pages/Orders'));
const Account = lazy(() => import('./pages/Account'));
const SupportCentre = lazy(() => import('./pages/SupportCentre'));
const Safety = lazy(() => import('./pages/Safety'));
const Help = lazy(() => import('./pages/Help'));

export default function App() {
  return (
    <Suspense fallback={<main className="card" style={{padding:"1rem"}} role="status">Loading screen…</main>}>
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<Home />} />
        <Route path="r/:id" element={<RestaurantPage />} />
        <Route path="search" element={<Search />} />
        <Route path="checkout" element={<Checkout />} />
        <Route path="orders" element={<Orders />} />
        <Route path="orders/:id" element={<Track />} />
        <Route path="account" element={<Account />} />
        <Route path="help" element={<Help />} />
        <Route path="safety" element={<Safety />} />
        <Route path="support-center" element={<SupportCentre />} />
        <Route path="account/services" element={<Services />} />
        <Route path="account/services/:module" element={<Services />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
    </Suspense>
  );
}
