import { Navigate, Route, Routes, useLocation } from 'react-router-dom'
import type { ReactNode } from 'react'

import { AuthProvider } from './auth/AuthContext'
import { homeForRole, useAuth } from './auth/useAuth'
import { EventsProvider } from './events/EventsContext'
import { Layout } from './components/Layout'
import { Spinner } from './components/ui'
import type { Role } from './types'
import {
  Landing,
  Login,
  Register,
  CustomerHome,
  Assistant,
  Appointments,
  AppointmentDetail,
  Waitlist,
  Notifications,
  Profile,
  TechJobs,
  TechSchedule,
  TechProfile,
  AdminOverview,
  AdminAppointments,
  AdminHandoffs,
  AdminWaitlist,
  AdminCalls,
  AdminTechnicians,
  AdminNotifications,
  AdminKnowledge,
  AdminScenarios,
  AdminAnalytics,
  AdminSystem,
  AdminSettings,
} from './pages'

function RequireRole({ role, children }: { role: Role; children: ReactNode }) {
  const { user, loading } = useAuth()
  const location = useLocation()
  if (loading) return <Spinner label="Checking your session…" />
  if (!user) return <Navigate to="/login" state={{ from: location.pathname }} replace />
  if (user.role !== role) return <Navigate to={homeForRole(user.role)} replace />
  return <Layout>{children}</Layout>
}

function RoleHome() {
  const { user, loading } = useAuth()
  if (loading) return <Spinner />
  return <Navigate to={user ? homeForRole(user.role) : '/login'} replace />
}

function NotFound() {
  return (
    <div className="flex min-h-[60vh] flex-col items-center justify-center gap-3 px-4 text-center">
      <p className="text-5xl font-bold text-slate-900">404</p>
      <p className="text-slate-600">This page does not exist.</p>
      <a href="/" className="text-sm font-medium text-sky-700 underline">
        Go to RepairFlow AI
      </a>
    </div>
  )
}

export function App() {
  return (
    <AuthProvider>
      <EventsProvider>
        <Routes>
          <Route path="/" element={<Landing />} />
          <Route path="/login" element={<Login />} />
          <Route path="/register" element={<Register />} />
          <Route path="/start" element={<RoleHome />} />

          <Route
            path="/app"
            element={
              <RequireRole role="customer">
                <CustomerHome />
              </RequireRole>
            }
          />
          <Route
            path="/app/assistant"
            element={
              <RequireRole role="customer">
                <Assistant />
              </RequireRole>
            }
          />
          <Route
            path="/app/appointments"
            element={
              <RequireRole role="customer">
                <Appointments />
              </RequireRole>
            }
          />
          <Route
            path="/app/appointments/:appointmentId"
            element={
              <RequireRole role="customer">
                <AppointmentDetail />
              </RequireRole>
            }
          />
          <Route
            path="/app/waitlist"
            element={
              <RequireRole role="customer">
                <Waitlist />
              </RequireRole>
            }
          />
          <Route
            path="/app/notifications"
            element={
              <RequireRole role="customer">
                <Notifications />
              </RequireRole>
            }
          />
          <Route
            path="/app/profile"
            element={
              <RequireRole role="customer">
                <Profile />
              </RequireRole>
            }
          />

          <Route
            path="/tech/notifications"
            element={
              <RequireRole role="technician">
                <Notifications />
              </RequireRole>
            }
          />
          <Route
            path="/admin/alerts"
            element={
              <RequireRole role="admin">
                <Notifications />
              </RequireRole>
            }
          />
          <Route
            path="/tech"
            element={
              <RequireRole role="technician">
                <TechJobs />
              </RequireRole>
            }
          />
          <Route
            path="/tech/schedule"
            element={
              <RequireRole role="technician">
                <TechSchedule />
              </RequireRole>
            }
          />
          <Route
            path="/tech/profile"
            element={
              <RequireRole role="technician">
                <TechProfile />
              </RequireRole>
            }
          />

          <Route
            path="/admin"
            element={
              <RequireRole role="admin">
                <AdminOverview />
              </RequireRole>
            }
          />
          <Route
            path="/admin/appointments"
            element={
              <RequireRole role="admin">
                <AdminAppointments />
              </RequireRole>
            }
          />
          <Route
            path="/admin/handoffs"
            element={
              <RequireRole role="admin">
                <AdminHandoffs />
              </RequireRole>
            }
          />
          <Route
            path="/admin/waitlist"
            element={
              <RequireRole role="admin">
                <AdminWaitlist />
              </RequireRole>
            }
          />
          <Route
            path="/admin/calls"
            element={
              <RequireRole role="admin">
                <AdminCalls />
              </RequireRole>
            }
          />
          <Route
            path="/admin/technicians"
            element={
              <RequireRole role="admin">
                <AdminTechnicians />
              </RequireRole>
            }
          />
          <Route
            path="/admin/notifications"
            element={
              <RequireRole role="admin">
                <AdminNotifications />
              </RequireRole>
            }
          />
          <Route
            path="/admin/knowledge"
            element={
              <RequireRole role="admin">
                <AdminKnowledge />
              </RequireRole>
            }
          />
          <Route
            path="/admin/scenarios"
            element={
              <RequireRole role="admin">
                <AdminScenarios />
              </RequireRole>
            }
          />
          <Route
            path="/admin/analytics"
            element={
              <RequireRole role="admin">
                <AdminAnalytics />
              </RequireRole>
            }
          />
          <Route
            path="/admin/system"
            element={
              <RequireRole role="admin">
                <AdminSystem />
              </RequireRole>
            }
          />
          <Route
            path="/admin/settings"
            element={
              <RequireRole role="admin">
                <AdminSettings />
              </RequireRole>
            }
          />

          <Route path="*" element={<NotFound />} />
        </Routes>
      </EventsProvider>
    </AuthProvider>
  )
}
