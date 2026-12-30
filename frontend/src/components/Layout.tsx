import { NavLink, useNavigate } from 'react-router-dom'
import type { ReactNode } from 'react'
import {
  BarChart3,
  Bell,
  BookOpen,
  CalendarCheck,
  CalendarDays,
  ClipboardList,
  FlaskConical,
  Home,
  LayoutDashboard,
  ListChecks,
  LogOut,
  MessageSquare,
  PhoneCall,
  Server,
  Settings,
  UserRound,
  Users,
  PanelLeft,
  Menu,
  ChevronDown,
  X,
} from 'lucide-react'

import { api } from '../api/client'
import { useAuth } from '../auth/useAuth'
import { useEvents } from '../events/useEvents'
import { useApi } from '../hooks/useApi'
import { useEffect, useState, useRef } from 'react'

type NavItem = { to: string; label: string; icon: ReactNode; end?: boolean }

const customerNav: NavItem[] = [
  { to: '/app', label: 'Home', icon: <Home className="h-4 w-4" />, end: true },
  { to: '/app/assistant', label: 'Assistant', icon: <MessageSquare className="h-4 w-4" /> },
  { to: '/app/appointments', label: 'Bookings', icon: <CalendarDays className="h-4 w-4" /> },
  { to: '/app/waitlist', label: 'Waitlist', icon: <ListChecks className="h-4 w-4" /> },
  { to: '/app/notifications', label: 'Alerts', icon: <Bell className="h-4 w-4" /> },
  { to: '/app/profile', label: 'Profile', icon: <UserRound className="h-4 w-4" /> },
]

const techNav: NavItem[] = [
  { to: '/tech', label: 'Jobs', icon: <ClipboardList className="h-4 w-4" />, end: true },
  { to: '/tech/schedule', label: 'Schedule', icon: <CalendarCheck className="h-4 w-4" /> },
  { to: '/tech/notifications', label: 'Alerts', icon: <Bell size={16} /> },
  { to: '/tech/profile', label: 'Profile', icon: <UserRound className="h-4 w-4" /> },
]

const adminNav: NavItem[] = [
  { to: '/admin', label: 'Overview', icon: <LayoutDashboard className="h-4 w-4" />, end: true },
  { to: '/admin/appointments', label: 'Appointments', icon: <CalendarDays className="h-4 w-4" /> },
  { to: '/admin/handoffs', label: 'Escalations', icon: <PhoneCall className="h-4 w-4" /> },
  { to: '/admin/waitlist', label: 'Waitlist', icon: <ListChecks className="h-4 w-4" /> },
  { to: '/admin/calls', label: 'Calls & Chat', icon: <MessageSquare className="h-4 w-4" /> },
  { to: '/admin/technicians', label: 'Technicians', icon: <Users className="h-4 w-4" /> },
  { to: '/admin/notifications', label: 'Outbox', icon: <Bell className="h-4 w-4" /> },
  { to: '/admin/knowledge', label: 'Knowledge', icon: <BookOpen className="h-4 w-4" /> },
  { to: '/admin/scenarios', label: 'Scenarios', icon: <FlaskConical className="h-4 w-4" /> },
  { to: '/admin/analytics', label: 'Analytics', icon: <BarChart3 className="h-4 w-4" /> },
  { to: '/admin/system', label: 'System', icon: <Server className="h-4 w-4" /> },
  { to: '/admin/settings', label: 'Settings', icon: <Settings className="h-4 w-4" /> },
]

export function Layout({ children }: { children: ReactNode }) {
  const { user, logout } = useAuth()
  const { revision } = useEvents()
  const navigate = useNavigate()
  const role = user?.role ?? 'customer'
  const nav = role === 'admin' ? adminNav : role === 'technician' ? techNav : customerNav
  const unread = useApi<{ unread: number }>(() => api('/notifications/unread-count'), [revision, user?.id])

  const handleLogout = async () => {
    await logout()
    navigate('/login')
  }

  const [compact, setCompact] = useState(() => localStorage.getItem('rf-nav') === 'compact')
  const [online, setOnline] = useState(navigator.onLine)
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const sync = () => setOnline(navigator.onLine)
    window.addEventListener('online', sync)
    window.addEventListener('offline', sync)
    return () => {
      window.removeEventListener('online', sync)
      window.removeEventListener('offline', sync)
    }
  }, [])
  const links = nav.map((item, i) => (
    <div key={item.to}>
      {role === 'admin' && [0, 6, 10].includes(i) && (
        <small>{i === 0 ? 'Dispatch' : i === 6 ? 'Monitoring' : 'Workspace'}</small>
      )}
      <NavLink
        to={item.to}
        end={item.end}
        aria-label={item.label}
        title={item.label}
        onClick={() => dialog.current?.close()}
      >
        {item.icon}
        <span>{item.label}</span>
      </NavLink>
    </div>
  ))
  return (
    <div className={'workspace ' + (compact ? 'compact' : '')}>
      <aside>
        <Brand />
        <nav aria-label="Workspace">{links}</nav>
      </aside>
      <dialog ref={dialog} className="menu">
        <button
          className="icon float-right"
          aria-label="Close navigation"
          onClick={() => dialog.current?.close()}
        >
          <X />
        </button>
        <Brand />
        <nav>{links}</nav>
      </dialog>
      <div className="min-w-0">
        <header className="bar">
          <button
            className="icon desktop"
            aria-label="Toggle sidebar"
            onClick={() => {
              localStorage.setItem('rf-nav', compact ? 'full' : 'compact')
              setCompact(!compact)
            }}
          >
            <PanelLeft size={18} />
          </button>
          <button
            className="icon mobile"
            aria-label="Open navigation"
            onClick={() => dialog.current?.showModal()}
          >
            <Menu size={20} />
          </button>
          <span className="capitalize">
            {role === 'admin' ? 'Operations' : role === 'technician' ? 'Field service' : 'My repairs'}
          </span>
          <NavLink
            className="icon ml-auto"
            aria-label={'Notifications, ' + (unread.data?.unread ?? 0) + ' unread'}
            to={
              role === 'admin'
                ? '/admin/alerts'
                : role === 'customer'
                  ? '/app/notifications'
                  : '/tech/notifications'
            }
          >
            <Bell size={18} />
            {!!unread.data?.unread && <b>{unread.data.unread}</b>}
          </NavLink>
          <details className="account">
            <summary>
              <span className="avatar">
                {user?.full_name
                  .split(' ')
                  .map((s) => s[0])
                  .slice(0, 2)
                  .join('')}
              </span>
              <span className="desktop">{user?.full_name}</span>
              <ChevronDown size={15} />
            </summary>
            <div>
              <p>{user?.email}</p>
              <NavLink
                to={
                  role === 'admin'
                    ? '/admin/settings'
                    : role === 'technician'
                      ? '/tech/profile'
                      : '/app/profile'
                }
              >
                Account settings
              </NavLink>
              <button onClick={handleLogout}>
                <LogOut size={16} /> Sign out
              </button>
            </div>
          </details>
        </header>
        {!online && (
          <p role="alert" className="bg-amber-100 p-3">
            Offline. Reconnect before making changes.
          </p>
        )}
        <main className="content">{children}</main>
        {role !== 'admin' && (
          <nav className="bottom" aria-label="Quick access">
            {links.slice(0, 4)}
          </nav>
        )}
      </div>
    </div>
  )
}

export function Brand() {
  return (
    <NavLink className="brand" to="/">
      <svg width="32" height="32" viewBox="0 0 32 32" aria-hidden="true">
        <rect width="32" height="32" rx="8" fill="#245ae0" />
        <path d="M7 24V8h11a5 5 0 0 1 0 10H7m10 0 7 7M7 13h8" stroke="white" fill="none" strokeWidth="3.2" />
      </svg>
      <span>RepairFlow AI</span>
    </NavLink>
  )
}
