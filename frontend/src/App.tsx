import React, { Suspense, lazy } from 'react';
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';
import { StudentLayout } from '@/layouts/StudentLayout';
import { AttendantLayout } from '@/layouts/AttendantLayout';
import { AdminLayout } from '@/layouts/AdminLayout';
import { ProtectedRoute } from '@/routes/ProtectedRoute';
import { LoadingSpinner } from '@/components/common/LoadingSpinner';
import { NotFoundPage } from '@/pages/NotFoundPage';

const LandingPage = lazy(() => import('@/pages/LandingPage').then((m) => ({ default: m.LandingPage })));
const AuthPage = lazy(() => import('@/pages/auth/AuthPage').then((m) => ({ default: m.AuthPage })));
const VerificationPage = lazy(() => import('@/pages/auth/VerificationPage').then((m) => ({ default: m.VerificationPage })));
const StudentHomePage = lazy(() => import('@/pages/student/StudentHomePage').then((m) => ({ default: m.StudentHomePage })));
const QrScannerPage = lazy(() => import('@/pages/student/QrScannerPage').then((m) => ({ default: m.QrScannerPage })));
const PantryCataloguePage = lazy(() => import('@/pages/student/PantryCataloguePage').then((m) => ({ default: m.PantryCataloguePage })));
const CartPage = lazy(() => import('@/pages/student/CartPage').then((m) => ({ default: m.CartPage })));
const CheckoutPage = lazy(() => import('@/pages/student/CheckoutPage').then((m) => ({ default: m.CheckoutPage })));
const OrderReceiptPage = lazy(() => import('@/pages/student/OrderReceiptPage').then((m) => ({ default: m.OrderReceiptPage })));
const OrderHistoryPage = lazy(() => import('@/pages/student/OrderHistoryPage').then((m) => ({ default: m.OrderHistoryPage })));
const StudentProfilePage = lazy(() => import('@/pages/student/StudentProfilePage').then((m) => ({ default: m.StudentProfilePage })));
const AttendantOverviewPage = lazy(() => import('@/pages/attendant/AttendantOverviewPage').then((m) => ({ default: m.AttendantOverviewPage })));
const AttendantScanPage = lazy(() => import('@/pages/attendant/AttendantScanPage').then((m) => ({ default: m.AttendantScanPage })));
const AttendantHistoryPage = lazy(() => import('@/pages/attendant/AttendantHistoryPage').then((m) => ({ default: m.AttendantHistoryPage })));
const AdminOverviewPage = lazy(() => import('@/pages/admin/AdminOverviewPage').then((m) => ({ default: m.AdminOverviewPage })));
const AdminAnalyticsPage = lazy(() => import('@/pages/admin/AdminAnalyticsPage').then((m) => ({ default: m.AdminAnalyticsPage })));
const AdminProductsPage = lazy(() => import('@/pages/admin/AdminProductsPage').then((m) => ({ default: m.AdminProductsPage })));
const AdminInventoryPage = lazy(() => import('@/pages/admin/AdminInventoryPage').then((m) => ({ default: m.AdminInventoryPage })));
const AdminOrdersPage = lazy(() => import('@/pages/admin/AdminOrdersPage').then((m) => ({ default: m.AdminOrdersPage })));
const AdminPantriesPage = lazy(() => import('@/pages/admin/AdminPantriesPage').then((m) => ({ default: m.AdminPantriesPage })));
const AdminOffersPage = lazy(() => import('@/pages/admin/AdminOffersPage').then((m) => ({ default: m.AdminOffersPage })));
const AdminSettingsPage = lazy(() => import('@/pages/admin/AdminSettingsPage').then((m) => ({ default: m.AdminSettingsPage })));

export const App: React.FC = () => {
  return (
    <BrowserRouter>
      <Suspense fallback={<div className="grid min-h-screen place-items-center"><LoadingSpinner label="Loading Campus Pantry…" /></div>}>
      <Routes>
        <Route path="/" element={<LandingPage />} />
        <Route path="/auth" element={<AuthPage />} />

        {/* Student Experience */}
        <Route
          path="/student"
          element={
            <ProtectedRoute allowedRole="student">
              <StudentLayout />
            </ProtectedRoute>
          }
        >
          <Route index element={<Navigate to="/student/home" replace />} />
          <Route path="verification" element={<VerificationPage />} />
          <Route path="profile" element={<StudentProfilePage />} />

          {/* Verified-student gated shopping routes */}
          <Route
            path="home"
            element={
              <ProtectedRoute allowedRole="student" requireVerifiedStudent>
                <StudentHomePage />
              </ProtectedRoute>
            }
          />
          <Route
            path="scan"
            element={
              <ProtectedRoute allowedRole="student" requireVerifiedStudent>
                <QrScannerPage />
              </ProtectedRoute>
            }
          />
          <Route
            path="pantry"
            element={
              <ProtectedRoute allowedRole="student" requireVerifiedStudent>
                <PantryCataloguePage />
              </ProtectedRoute>
            }
          />
          <Route
            path="cart"
            element={
              <ProtectedRoute allowedRole="student" requireVerifiedStudent>
                <CartPage />
              </ProtectedRoute>
            }
          />
          <Route
            path="checkout"
            element={
              <ProtectedRoute allowedRole="student" requireVerifiedStudent>
                <CheckoutPage />
              </ProtectedRoute>
            }
          />
          <Route
            path="orders"
            element={
              <ProtectedRoute allowedRole="student" requireVerifiedStudent>
                <OrderHistoryPage />
              </ProtectedRoute>
            }
          />
          <Route
            path="orders/:orderId"
            element={
              <ProtectedRoute allowedRole="student" requireVerifiedStudent>
                <OrderReceiptPage />
              </ProtectedRoute>
            }
          />
        </Route>

        {/* Attendant Experience */}
        <Route
          path="/attendant"
          element={
            <ProtectedRoute allowedRole="attendant">
              <AttendantLayout />
            </ProtectedRoute>
          }
        >
          <Route index element={<Navigate to="/attendant/overview" replace />} />
          <Route path="overview" element={<AttendantOverviewPage />} />
          <Route path="scan" element={<AttendantScanPage />} />
          <Route path="history" element={<AttendantHistoryPage />} />
        </Route>

        {/* Admin & Pantry Manager Experience */}
        <Route
          path="/admin"
          element={
            <ProtectedRoute allowedRole="admin">
              <AdminLayout />
            </ProtectedRoute>
          }
        >
          <Route index element={<Navigate to="/admin/overview" replace />} />
          <Route path="overview" element={<AdminOverviewPage />} />
          <Route path="analytics" element={<AdminAnalyticsPage />} />
          <Route path="products" element={<AdminProductsPage />} />
          <Route path="inventory" element={<AdminInventoryPage />} />
          <Route path="orders" element={<AdminOrdersPage />} />
          <Route path="pickup" element={<AttendantScanPage />} />
          <Route path="pantries" element={<AdminPantriesPage />} />
          <Route path="offers" element={<AdminOffersPage />} />
          <Route path="settings" element={<AdminSettingsPage />} />
        </Route>

        <Route path="*" element={<NotFoundPage />} />
      </Routes>
      </Suspense>
    </BrowserRouter>
  );
};

export default App;
