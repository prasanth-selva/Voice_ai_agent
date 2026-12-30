export type Role = 'customer' | 'technician' | 'admin'

export type User = {
  id: string
  email: string
  full_name: string
  phone: string | null
  role: Role
  is_active: boolean
}

export type Appointment = {
  id: string
  reference: string
  status: string
  job_status: string | null
  availability_status: string | null
  tracking: { code: string; label: string; terminal: boolean }
  timeline: { code: string; label: string; done: boolean; current: boolean }[]
  slot_start: string
  slot_end: string
  date: string
  slot_label: string
  appliance: string
  appliance_label: string
  brand: string | null
  problem: string
  address: string
  landmark: string | null
  urgency: string
  language: string
  channel: string
  notes: string | null
  cancel_reason: string | null
  technician: { id: string; name: string; phone?: string } | null
  customer?: { id: string; name: string; phone: string | null; email: string | null; preferred_language: string }
  call_attempts: {
    id: string
    conversation_id: string
    mode: string
    provider: string
    status: string
    attempt_number: number
    outcome: string | null
    created_at: string
  }[]
  active_call?: {
    id: string
    conversation_id: string
    mode: string
    attempt_number: number
  } | null
  created_at: string | null
  confirmed_at: string | null
  completed_at: string | null
  status_history?: { from: string | null; to: string; actor: string; reason: string; at: string }[]
  feedback?: { rating: number; comment: string | null; created_at: string } | null
  waitlist_offers?: { id: string; status: string; expires_at: string; slot_label: string; date: string }[]
}

export type Paged<T> = { items: T[]; total: number; page: number; page_size: number }

export type Notification = {
  id: string
  title: string
  body: string
  type: string
  data: Record<string, unknown> | null
  read_at: string | null
  created_at: string
}

export type CallInvitation = {
  id: string
  appointment_id: string
  conversation_id: string
  mode: string
  status: string
  attempt_number: number
  reference: string | null
  date: string | null
  slot_label: string | null
  appliance_label: string | null
  greeting: string
}
