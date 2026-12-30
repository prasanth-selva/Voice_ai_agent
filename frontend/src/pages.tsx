import { useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import {
  ArrowRight,
  ArrowUpDown,
  CalendarDays,
  ChevronLeft,
  ChevronRight,
  X,
  WashingMachine,
  Refrigerator,
  AirVent,
  Tv,
  Microwave,
  Droplet,
  Plus,
  Mic,
  Phone,
  Clock3,
} from 'lucide-react'
import { Brand } from './components/Layout'
import { statusTone } from './components/status'
import { api, errorMessage, newKey } from './api/client'
import { homeForRole, useAuth } from './auth/useAuth'
import { Alert, Badge, Button, Card, Field, Input, Select, Spinner, Textarea } from './components/ui'
import { useEvents } from './events/useEvents'
import { useApi } from './hooks/useApi'
import type { Appointment } from './types'

type Row = Record<string, unknown>
const post = (path: string, body?: unknown) => api<Row>(path, { method: 'POST', body, idem: newKey() })
const rows = (value: unknown): Row[] => (Array.isArray(value) ? value : [])
const label = (value: unknown) => String(value ?? '—').replaceAll('_', ' ')

function Page({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="space-y-5">
      <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
      {children}
    </section>
  )
}

function Json({ value, title = 'Inspect details' }: { value: unknown; title?: string }) {
  return (
    <details className="rounded-lg bg-slate-100 p-3 text-sm">
      <summary className="cursor-pointer font-medium">{title}</summary>
      <pre tabIndex={0} className="mt-2 max-h-96 overflow-auto whitespace-pre-wrap break-all text-xs">
        {JSON.stringify(value, null, 2)}
      </pre>
    </details>
  )
}

function useData(path: string) {
  const { revision } = useEvents()
  return useApi(() => api<Row>(path), [path, revision])
}

function Data({
  state,
  children,
}: {
  state: ReturnType<typeof useData>
  children: (value: Row) => ReactNode
}) {
  if (state.error)
    return (
      <Alert>
        {state.error}{' '}
        <Button variant="secondary" onClick={state.reload}>
          Retry
        </Button>
      </Alert>
    )
  if (!state.data) return <Spinner />
  return children(state.data)
}

function Action({ title, run, done }: { title: string; run: () => Promise<unknown>; done?: () => void }) {
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState('')
  const [failed, setFailed] = useState(false)
  return (
    <div>
      <Button
        type="button"
        loading={busy}
        onClick={async () => {
          setBusy(true)
          setResult('')
          try {
            await run()
            setFailed(false)
            setResult('Saved')
            done?.()
          } catch (error) {
            setFailed(true)
            setResult(errorMessage(error))
          } finally {
            setBusy(false)
          }
        }}
      >
        {title}
      </Button>
      {result && (
        <p role={failed ? 'alert' : 'status'} className="mt-1 text-sm">
          {result}
        </p>
      )}
    </div>
  )
}

const object = (v: unknown) => (v ?? {}) as Row
const stamp = (v: unknown) =>
  new Date(String(v)).toLocaleString('en-IN', {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
const field = (key: string) =>
  label(
    (
      {
        appliance_label: 'Appliance',
        customer_name: 'Customer',
        technician_name: 'Technician',
        slot_label: 'Time',
        job_status: 'Progress',
        is_available: 'Available',
        max_daily_jobs: 'Capacity',
        appointment_reference: 'Visit',
        created_at: 'Created',
        updated_at: 'Updated',
        preferred_date: 'Date',
        preferred_slot: 'Time',
      } as Record<string, string>
    )[key] ?? key,
  )
function value(v: unknown) {
  if (typeof v === 'boolean') return v ? 'Yes' : 'No'
  if (Array.isArray(v)) return v.map(label).join(', ')
  if (typeof v === 'object' && v) return label(object(v).name)
  if (typeof v === 'string' && /^\d{4}-\d\d-\d\dT/.test(v)) return stamp(v)
  return label(v)
}
function Status({ status }: { status: unknown }) {
  return <Badge tone={status === 'urgent' ? 'red' : statusTone(String(status))}>{label(status)}</Badge>
}
function Facts({ data, fields }: { data: Row; fields: string[] }) {
  return (
    <dl className="facts">
      {fields
        .filter((k) => data[k] != null)
        .map((k) => (
          <div key={k}>
            <dt>{field(k)}</dt>
            <dd>{value(data[k])}</dd>
          </div>
        ))}
    </dl>
  )
}
function List({
  items,
  fields,
  action,
  empty = 'No records yet.',
  tools = true,
}: {
  items: Row[]
  fields: string[]
  action?: (row: Row) => ReactNode
  empty?: string
  tools?: boolean
}) {
  const [search, setSearch] = useState(''),
    [status, setStatus] = useState(''),
    [sort, setSort] = useState(''),
    [desc, setDesc] = useState(false),
    [page, setPage] = useState(0)
  const choices = [...new Set(items.map((r) => String(r.status ?? '')).filter(Boolean))]
  const matches = items.filter(
    (r) =>
      (!status || r.status === status) &&
      fields.some((k) => value(r[k]).toLowerCase().includes(search.trim().toLowerCase())),
  )
  if (sort)
    matches.sort(
      (a, b) =>
        String(a[sort] ?? '').localeCompare(String(b[sort] ?? ''), 'en', { numeric: true }) * (desc ? -1 : 1),
    )
  const start = Math.min(page, Math.max(0, Math.ceil(matches.length / 10) - 1)) * 10
  if (!items.length) return <p className="empty">{empty}</p>
  return (
    <div className="records">
      {tools && (
        <div className="toolbar">
          <Input
            type="search"
            aria-label="Search records"
            placeholder="Search records"
            value={search}
            onChange={(e) => {
              setPage(0)
              setSearch(e.target.value)
            }}
          />
          {(choices.length > 1 || status) && (
            <Select
              aria-label="Filter by status"
              value={status}
              onChange={(e) => {
                setPage(0)
                setStatus(e.target.value)
              }}
            >
              <option value="">All statuses</option>
              {choices.map((s) => (
                <option key={s} value={s}>
                  {label(s)}
                </option>
              ))}
            </Select>
          )}
          <span>
            {matches.length} {matches.length === 1 ? 'result' : 'results'}
          </span>
        </div>
      )}
      {!matches.length ? (
        <p className="empty">No matches. Change your search or status filter.</p>
      ) : (
        <table>
          <thead>
            <tr>
              {fields.map((k) => (
                <th key={k} aria-sort={sort === k ? (desc ? 'descending' : 'ascending') : 'none'}>
                  <button
                    onClick={() => {
                      setSort(k)
                      setDesc(sort === k && !desc)
                      setPage(0)
                    }}
                  >
                    {field(k)} <ArrowUpDown size={12} />
                  </button>
                </th>
              ))}
              {action && (
                <th>
                  <span className="sr-only">Actions</span>
                </th>
              )}
            </tr>
          </thead>
          <tbody>
            {matches.slice(start, start + 10).map((r, i) => (
              <tr
                key={String(r.id ?? r.reference ?? r.conversation_id ?? i)}
                className={r.severity === 'urgent' ? 'urgent' : ''}
              >
                {fields.map((k) => (
                  <td key={k} data-field={field(k)}>
                    {['status', 'job_status', 'severity'].includes(k) && r[k] ? (
                      <Status status={r[k]} />
                    ) : (
                      value(r[k])
                    )}
                  </td>
                ))}
                {action && <td className="actions">{action(r)}</td>}
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {matches.length > 10 && (
        <div className="toolbar">
          <Button variant="secondary" disabled={!start} onClick={() => setPage(start / 10 - 1)}>
            Previous
          </Button>
          {start + 1}–{Math.min(start + 10, matches.length)} of {matches.length}
          <Button
            variant="secondary"
            disabled={start + 10 >= matches.length}
            onClick={() => setPage(start / 10 + 1)}
          >
            Next
          </Button>
        </div>
      )}
    </div>
  )
}
function Drawer({ title, close, children }: { title: string; close: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    ref.current?.showModal()
  }, [])
  return (
    <dialog className="drawer" aria-label={title} ref={ref} onCancel={close}>
      <div className="stack">
        <div className="line">
          <h2>{title}</h2>
          <button className="icon" onClick={close} aria-label="Close details">
            <X size={18} />
          </button>
        </div>
        {children}
      </div>
    </dialog>
  )
}
function Records({
  title,
  path,
  fields,
  listKey = 'items',
  action,
}: {
  title: string
  path: string
  fields: string[]
  listKey?: string
  action?: (row: Row, reload: () => void) => ReactNode
}) {
  const { bump } = useEvents()
  const [page, setPage] = useState(1)
  const state = useData(path + '?page=' + page + '&page_size=100')
  return (
    <Page title={title}>
      <Data state={state}>
        {(data) => (
          <>
            <List
              key={page}
              items={rows(data[listKey])}
              fields={fields}
              action={action && ((row) => action(row, bump))}
            />
            {Number(data.total) > 100 && (
              <div className="line">
                <Button disabled={page === 1} onClick={() => setPage(page - 1)}>
                  Earlier records
                </Button>
                Group {page} of {Math.ceil(Number(data.total) / 100)}
                <Button disabled={page * 100 >= Number(data.total)} onClick={() => setPage(page + 1)}>
                  More records
                </Button>
              </div>
            )}
          </>
        )}
      </Data>
    </Page>
  )
}

export function Landing() {
  return (
    <main className="public">
      <header className="line">
        <Brand />
        <Link className="cta" to="/login">
          Sign in <ArrowRight size={16} />
        </Link>
      </header>
      <div className="hero">
        <div>
          <h1>Coordinate appliance repair visits</h1>
          <p>
            Describe the fault, choose a time and follow your repair from the first confirmation to the
            technician’s final note.
          </p>
          <Link className="cta" to="/register">
            Create customer account <ArrowRight size={18} />
          </Link>
        </div>
        <img
          src="/washer.svg"
          alt="Exploded drawing of a front-loading washing machine"
          width="550"
          height="450"
        />
      </div>
      <div className="steps">
        {[
          ['Request a repair', 'Describe your appliance problem in English or Hindi.'],
          ['Confirm a time', 'Check availability and choose a one-hour visit.'],
          ['Follow the job', 'See who is assigned and when they arrive.'],
        ].map(([title, body], i) => (
          <div key={title}>
            <span>0{i + 1}</span>
            <h2>{title}</h2>
            <p>{body}</p>
          </div>
        ))}
      </div>
    </main>
  )
}
function Account({ register = false }: { register?: boolean }) {
  const auth = useAuth()
  const navigate = useNavigate()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  return (
    <main className="mx-auto max-w-md p-5 pt-14">
      <Brand />
      <Card className="mt-5 p-6">
        <Page title={register ? 'Create customer account' : 'Sign in'}>
          <form
            className="space-y-4"
            onSubmit={async (event) => {
              event.preventDefault()
              const form = new FormData(event.currentTarget)
              const email = String(form.get('email')),
                password = String(form.get('password'))
              setBusy(true)
              setError('')
              try {
                const user = register
                  ? await auth.register({
                      email,
                      password,
                      full_name: String(form.get('name')),
                      preferred_language: 'en',
                    })
                  : await auth.login(email, password)
                navigate(homeForRole(user.role))
              } catch (err) {
                setError(errorMessage(err))
              } finally {
                setBusy(false)
              }
            }}
          >
            {register && (
              <Field label="Full name">
                <Input name="name" required minLength={2} />
              </Field>
            )}
            <Field label="Email">
              <Input name="email" type="email" autoComplete="email" required />
            </Field>
            <Field label="Password">
              <Input
                name="password"
                type="password"
                autoComplete={register ? 'new-password' : 'current-password'}
                required
                minLength={register ? 8 : 1}
              />
            </Field>
            {error && <Alert>{error}</Alert>}
            <Button loading={busy}>{register ? 'Create account' : 'Sign in'}</Button>
          </form>
          {!register && (
            <Link to="/register" className="text-sm text-sky-800 underline">
              Create customer account
            </Link>
          )}
        </Page>
      </Card>
    </main>
  )
}

export const Login = () => <Account />
export const Register = () => <Account register />

const appliances = [WashingMachine, Refrigerator, AirVent, Tv, Microwave, Droplet, Plus]
const visitFields = ['reference', 'appliance_label', 'date', 'slot_label', 'status']
const viewVisit = (row: Row) => (
  <Link className="link" to={`/app/appointments/${row.id}`}>
    Track visit
  </Link>
)
export function CustomerHome() {
  const state = useData('/customer/home')
  return (
    <Page title="My repairs">
      <Data state={state}>
        {(data) => {
          const invitation = object(data.pending_call_invitation)
          const upcoming = rows(data.upcoming_appointments)
          const active = rows(data.active_requests).filter((r) => !upcoming.some((a) => a.id === r.id))
          return (
            <>
              <div className="line">
                <h2>What needs repair?</h2>
                <Link className="cta" to="/app/assistant">
                  <Plus size={16} /> Request repair
                </Link>
              </div>
              <div className="categories">
                {(data.appliance_categories as string[]).map((a, i) => {
                  const Icon = appliances[i] ?? Plus
                  return (
                    <Link key={a} to={'/app/assistant?appliance=' + a}>
                      <Icon size={24} />
                      {label(a)}
                    </Link>
                  )
                })}
              </div>
              {invitation.appointment_id != null && (
                <Alert tone="sky">
                  <Link to={'/app/appointments/' + invitation.appointment_id} className="link">
                    Review confirmation invitation · {label(invitation.mode)}
                  </Link>
                </Alert>
              )}
              <h2>Upcoming appointments</h2>
              <List
                items={upcoming}
                fields={visitFields}
                tools={false}
                action={viewVisit}
                empty="No upcoming visits. Select an appliance to start a repair request."
              />
              {!!active.length && (
                <>
                  <h2>Other active requests</h2>
                  <List fields={visitFields} tools={false} items={active} action={viewVisit} />
                </>
              )}
              <div className="line">
                <h2>Recent history</h2>
                <Link className="link" to="/app/appointments">
                  All bookings
                </Link>
              </div>
              <List
                fields={visitFields}
                tools={false}
                items={rows(data.recent_history)}
                action={viewVisit}
                empty="Completed and cancelled visits will appear here."
              />
            </>
          )
        }}
      </Data>
    </Page>
  )
}
export const Appointments = () => (
  <Records
    title="My bookings"
    path="/appointments"
    fields={['reference', 'appliance_label', 'date', 'slot_label', 'status']}
    action={(row) => (
      <Link className="text-sky-800 underline" to={`/app/appointments/${row.id}`}>
        View appointment
      </Link>
    )}
  />
)

type AgentReply = Row & {
  reply?: string
  language?: string
  execution_status?: string
  call?: { status: string }
}
type SpeechSession = {
  onstart?: () => void
  lang: string
  start: () => void
  stop: () => void
  abort: () => void
  onend: (() => void) | null
  onerror: (() => void) | null
  onresult: ((e: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void) | null
}

function Conversation({ appointmentId, existingCall }: { appointmentId?: string; existingCall?: string }) {
  const [id, setId] = useState(existingCall ?? '')
  const [input, setInput] = useState('')
  const [turns, setTurns] = useState<{ input?: string; output: AgentReply; time: string }[]>([])
  const [busy, setBusy] = useState(false)
  const [closed, setClosed] = useState(false)
  const [error, setError] = useState('')
  const [language, setLanguage] = useState('en-IN')
  const [listening, setListening] = useState(false)
  const recognition = useRef<SpeechSession | null>(null)
  const { bump } = useEvents()
  const isCall = Boolean(appointmentId || existingCall)
  const speechWindow = window as Window & {
    SpeechRecognition?: new () => SpeechSession
    webkitSpeechRecognition?: new () => SpeechSession
  }
  const Recognition = speechWindow.SpeechRecognition ?? speechWindow.webkitSpeechRecognition
  useEffect(
    () => () => {
      recognition.current?.abort()
      window.speechSynthesis?.cancel()
    },
    [],
  )
  const last = turns.at(-1)?.output

  const { user } = useAuth()
  const [params] = useSearchParams()
  const category = params.get('appliance')
  const runtime = useApi(() => api<Row>('/health/live'), [])
  const [speaking, setSpeaking] = useState(false)
  const [permission, setPermission] = useState('')
  const [date, setDate] = useState('')
  const log = useRef<HTMLDivElement>(null)
  const [retry, setRetry] = useState<(() => void) | null>(null)
  useEffect(() => {
    if (log.current) log.current.scrollTop = log.current.scrollHeight
  }, [turns])
  async function perform(request: () => Promise<AgentReply>, message?: string) {
    setBusy(true)
    setError('')
    setRetry(() => () => void perform(request, message))
    try {
      const output = await request()
      setTurns((previous) => [
        ...previous,
        {
          input: message,
          output,
          time: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
        },
      ])
      if (
        ['completed', 'no_answer', 'failed', 'suppressed'].includes(output.call?.status ?? '') ||
        message === 'No answer'
      )
        setClosed(true)
      setInput('')
      if (isCall || output.booking) bump()
      if (output.stage === 'submitted') setClosed(true)
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  function start() {
    void perform(async () => {
      if (isCall) {
        const created = existingCall
          ? null
          : await post('/calls/confirmations', { appointment_id: appointmentId, mode: 'text_simulation' })
        const callId = existingCall || String(created?.id)
        setId(callId)
        if (created?.status === 'suppressed') {
          return {
            reply: 'Confirmation contact is blocked by this customer’s preferences.',
            call: { status: 'suppressed' },
          }
        }
        return post(`/calls/${callId}/answer`)
      }
      const session = await post('/chat/sessions', {
        channel: 'chat',
        initial_message: category ? label(category) : undefined,
      })
      setId(String(session.conversation_id))
      return object(session.reply)
    })
  }

  function send(message: string, type = 'text') {
    if (!message.trim() || busy || !id || closed) return
    void perform(
      () =>
        isCall
          ? post(`/calls/${id}/respond`, { input: message, input_type: type })
          : post(`/chat/sessions/${id}/messages`, { message }),
      message,
    )
  }

  function listen() {
    if (listening) {
      recognition.current?.stop()
      return
    }
    if (!Recognition) return
    const session = new Recognition()
    recognition.current = session
    session.lang = language
    setPermission('Requesting microphone permission')
    session.onstart = () => {
      setPermission('Microphone enabled')
      setListening(true)
    }
    session.onresult = (event) => setInput(event.results[0][0].transcript)
    session.onend = () => setListening(false)
    session.onerror = () => {
      setListening(false)
      setPermission('Microphone unavailable')
      setError('Speech input failed. Check microphone permissions or type your response.')
    }
    try {
      session.start()
    } catch {
      setError('The microphone could not start. You can type your response.')
    }
  }

  const booking = object(last?.booking),
    details = object(last?.collected)
  const mode = last?.ai_mode ?? runtime.data?.ai_mode
  const finish = () => {
    recognition.current?.abort()
    window.speechSynthesis?.cancel()
    setClosed(true)
  }
  const decline = () => void perform(() => post('/calls/' + id + '/no-answer'), 'No answer')
  return (
    <div className="chat stack">
      <div className="line">
        <h2>
          {isCall ? (
            <>
              <Phone size={17} /> Confirmation · text simulation
            </>
          ) : (
            'Service assistant'
          )}
        </h2>
        <Status
          status={
            mode === 'live'
              ? 'Live extraction'
              : mode === 'deterministic'
                ? 'Deterministic simulation'
                : 'Checking mode'
          }
        />
      </div>
      <p role="status" className="muted">
        {busy
          ? turns.length
            ? 'Processing reply…'
            : 'Connecting…'
          : closed
            ? 'Session ended'
            : speaking
              ? 'Speaking'
              : listening
                ? 'Listening'
                : turns.length
                  ? 'Connected · ready for your reply'
                  : isCall
                    ? 'Answer here using the keypad, text or browser speech.'
                    : 'Describe the issue or ask about service fees and opening hours.'}
      </p>
      {(!turns.length || closed) && !booking.appointment_id && !(closed && existingCall) && (
        <div className="flex flex-wrap gap-2">
          <Button
            loading={busy}
            onClick={() => {
              setClosed(false)
              setTurns([])
              start()
            }}
          >
            {isCall
              ? existingCall
                ? 'Accept invitation'
                : 'Start simulated call'
              : category
                ? 'Start ' + label(category) + ' request'
                : 'Start conversation'}
          </Button>
          {existingCall && !closed && (
            <Button variant="secondary" disabled={busy} onClick={decline}>
              Decline
            </Button>
          )}
        </div>
      )}
      {error && (
        <Alert>
          {error}{' '}
          {retry && (
            <Button variant="secondary" onClick={() => retry?.()}>
              Retry
            </Button>
          )}
        </Alert>
      )}
      {last?.model_error != null && (
        <Alert tone="amber">The model is unavailable. Local rules processed this reply.</Alert>
      )}
      <div ref={log} tabIndex={0} role="log" aria-label="Conversation" className="chatlog">
        {turns.map((t, i) => (
          <div key={i}>
            <small className="muted">{t.time}</small>
            {t.input && <p className="bubble mine">{t.input}</p>}
            {t.output.stage === 'review' && t.output.execution_status === 'awaiting_review' ? (
              <div className="bubble">
                <strong>Review your request</strong>
                {String(t.output.reply)
                  .split('\n')
                  .slice(1, -1)
                  .map((line) => (
                    <div key={line}>{line}</div>
                  ))}
                <p>Submit below or type a correction.</p>
              </div>
            ) : (
              t.output.reply && <p className="bubble">{t.output.reply}</p>
            )}
          </div>
        ))}
      </div>
      {booking.appointment_id != null && (
        <Link className="cta" to={'/app/appointments/' + booking.appointment_id}>
          Open {label(booking.reference)} <ArrowRight size={16} />
        </Link>
      )}
      {id && !closed && !!turns.length && (
        <>
          <div className="flex gap-2 flex-wrap">
            {isCall &&
              ['Confirm', 'Cancel', 'Reschedule'].map((s, i) => (
                <Button
                  key={s}
                  variant="secondary"
                  disabled={busy}
                  onClick={() => send(String(i + 1), 'dtmf')}
                >
                  {i + 1} · {s}
                </Button>
              ))}
            {!isCall &&
              ((!last?.expected_field && !last?.stage) || last?.expected_field === 'appliance') &&
              [
                'Washing machine',
                'Refrigerator',
                'Air conditioner',
                'Microwave',
                'Television',
                'Water purifier',
              ].map((s) => (
                <Button disabled={busy} key={s} variant="secondary" onClick={() => send(s)}>
                  {s}
                </Button>
              ))}
            {!details.landmark && last?.expected_field === 'preferred_date' && (
              <p className="muted">You can add a landmark first by typing “Near” followed by a place.</p>
            )}
            {last?.stage === 'review' && (
              <Button disabled={busy} onClick={() => send('yes')}>
                Submit repair request
              </Button>
            )}
            {last?.expected_field === 'preferred_date' && (
              <>
                <Input
                  aria-label="Visit date"
                  type="date"
                  value={date}
                  onChange={(e) => setDate(e.target.value)}
                />
                <Button disabled={!date || busy} onClick={() => send(date)}>
                  Choose date
                </Button>
              </>
            )}
            {last?.expected_field === 'preferred_slot' && details.preferred_date != null ? (
              <SlotPicker
                day={String(details.preferred_date)}
                appliance={String(details.appliance)}
                choose={send}
                busy={busy}
              />
            ) : (
              ((last?.available_slots ?? []) as string[]).map((s) => (
                <Button key={s} disabled={busy} variant="secondary" onClick={() => send(s)}>
                  {s}
                </Button>
              ))
            )}
          </div>
          <form
            className="composer"
            onSubmit={(e) => {
              e.preventDefault()
              send(input)
            }}
          >
            <Input
              aria-label="Customer response"
              placeholder="Type your reply…"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              required
              maxLength={2000}
              disabled={busy}
            />
            <Button
              variant="secondary"
              type="button"
              disabled={!Recognition || busy}
              onClick={listen}
              aria-label={listening ? 'Mute microphone' : 'Use microphone'}
            >
              <Mic size={17} />
              {listening ? 'Mute' : ''}
            </Button>
            <Button aria-label="Send response" loading={busy}>
              Send <ArrowRight size={16} />
            </Button>
          </form>
          <div className="flex flex-wrap items-center gap-2">
            <Select
              aria-label="Speech language"
              value={language}
              onChange={(e) => setLanguage(e.target.value)}
            >
              <option value="en-IN">English</option>
              <option value="hi-IN">Hindi</option>
            </Select>
            {window.speechSynthesis && last?.reply && (
              <Button
                variant="secondary"
                onClick={() => {
                  if (speaking) {
                    speechSynthesis.cancel()
                    setSpeaking(false)
                    return
                  }
                  const u = new SpeechSynthesisUtterance(last.reply)
                  u.lang = last.language === 'hi' ? 'hi-IN' : language
                  u.onstart = () => setSpeaking(true)
                  u.onend = () => setSpeaking(false)
                  u.onerror = () => {
                    setSpeaking(false)
                    setPermission('Playback unavailable')
                  }
                  speechSynthesis.speak(u)
                }}
              >
                {speaking ? 'Stop playback' : 'Play reply'}
              </Button>
            )}
            {isCall && user?.role === 'admin' && (
              <Button variant="secondary" disabled={busy} onClick={decline}>
                No answer
              </Button>
            )}
            <Button variant="ghost" disabled={busy} onClick={finish}>
              {isCall ? 'End simulation' : 'End chat'}
            </Button>
          </div>
          <p className="muted">
            {Recognition ? permission : 'Microphone unavailable.'} Browser speech may use an external service.
            Typing is always available.
          </p>
        </>
      )}
      {last && user?.role === 'admin' && <Json title="Execution events and extracted JSON" value={last} />}
    </div>
  )
}
function SlotPicker({
  day,
  appliance,
  choose,
  busy,
}: {
  day: string
  appliance: string
  choose: (s: string) => void
  busy: boolean
}) {
  const state = useData('/customer/slots?date=' + day + '&appliance=' + encodeURIComponent(appliance))
  return (
    <Data state={state}>
      {(d) => {
        const free = rows(d.slots).filter((s) => s.available)
        return free.length ? (
          free.map((s) => (
            <Button
              variant="secondary"
              key={String(s.slot)}
              disabled={busy}
              onClick={() => choose(String(s.slot))}
            >
              {String(s.slot)}
            </Button>
          ))
        ) : (
          <p>No slots available. Try a different date.</p>
        )
      }}
    </Data>
  )
}
export const Assistant = () => (
  <Page title="Repair assistant">
    <Conversation />
  </Page>
)
function History({ data }: { data: Row }) {
  return (
    <div>
      <h2>Status history</h2>
      <ol className="timeline">
        <li>
          Request submitted <span>{value(data.created_at)}</span>
        </li>
        {rows(data.status_history).map((h, i) => (
          <li key={i}>
            {label(h.to)} <span>{value(h.at)}</span>
          </li>
        ))}
      </ol>
    </div>
  )
}
function Reschedule({ path, done }: { path: string; done: () => void }) {
  const [day, setDay] = useState(''),
    [slot, setSlot] = useState('')
  return (
    <details className="disclose">
      <summary>Reschedule visit</summary>
      <div className="stack">
        <Field label="New date">
          <Input type="date" value={day} onChange={(e) => setDay(e.target.value)} />
        </Field>
        <Field label="Time range">
          <Select value={slot} onChange={(e) => setSlot(e.target.value)}>
            <option value="">Select one hour</option>
            {Array.from(
              { length: 9 },
              (_, i) => String(i + 9).padStart(2, '0') + ':00-' + (i + 10) + ':00',
            ).map((t) => (
              <option key={t}>{t}</option>
            ))}
          </Select>
        </Field>
        {day && slot && (
          <Action
            title="Check availability and move"
            done={done}
            run={() => post(path + '/reschedule', { new_date: day, new_slot: slot })}
          />
        )}
      </div>
    </details>
  )
}
function canChange(d: Row) {
  return (
    ['confirmed', 'pending_confirmation', 'rescheduling_required'].includes(String(d.status)) &&
    !['on_the_way', 'arrived', 'in_progress'].includes(String(d.job_status))
  )
}
export function AppointmentDetail() {
  const { appointmentId } = useParams(),
    path = '/appointments/' + appointmentId
  const state = useData(path)
  const [reason, setReason] = useState(''),
    [rating, setRating] = useState('')
  return (
    <Page title="Appointment details">
      <Data state={state}>
        {(data) => {
          const visit = data as unknown as Appointment
          return (
            <div className="split">
              <div className="stack">
                <div className="line">
                  <h2>
                    {visit.appliance_label} · {visit.reference}
                  </h2>
                  <Status status={visit.tracking.label} />
                </div>
                <Facts
                  data={data}
                  fields={[
                    'date',
                    'slot_label',
                    'technician',
                    'status',
                    'problem',
                    'address',
                    'landmark',
                    'cancel_reason',
                  ]}
                />
                {canChange(data) && (
                  <>
                    {visit.status === 'pending_confirmation' && (
                      <Action
                        title="Confirm in app"
                        run={() => post(path + '/confirm', {})}
                        done={state.reload}
                      />
                    )}
                    {visit.active_call?.mode === 'telephone' ? (
                      <p>Telephone confirmation requested. Check the visit status here.</p>
                    ) : (
                      <Conversation appointmentId={visit.id} existingCall={visit.active_call?.id} />
                    )}
                    <Reschedule path={path} done={state.reload} />
                    <details className="disclose">
                      <summary>Cancel appointment</summary>
                      <Field label="Reason for cancellation">
                        <Input maxLength={200} value={reason} onChange={(e) => setReason(e.target.value)} />
                      </Field>
                      {reason.trim() && (
                        <Action
                          title="Confirm cancellation"
                          run={() => post(path + '/cancel', { reason })}
                          done={state.reload}
                        />
                      )}
                    </details>
                  </>
                )}
                {visit.status === 'completed' &&
                  (visit.feedback ? (
                    <p>Your rating · {visit.feedback.rating}/5</p>
                  ) : (
                    <>
                      <Field label="Rate your repair">
                        <Select value={rating} onChange={(e) => setRating(e.target.value)}>
                          <option value="">Choose rating</option>
                          {[1, 2, 3, 4, 5].map((i) => (
                            <option key={i}>{i}</option>
                          ))}
                        </Select>
                      </Field>
                      {rating && (
                        <Action
                          title="Send feedback"
                          done={state.reload}
                          run={() => post(path + '/feedback', { rating: Number(rating) })}
                        />
                      )}
                    </>
                  ))}
              </div>
              <History data={data} />
            </div>
          )
        }}
      </Data>
    </Page>
  )
}
export const Waitlist = () => (
  <Records
    title="My waitlist offers"
    path="/waitlist/offers"
    listKey="offers"
    fields={['appliance', 'date', 'slot_label', 'status', 'expires_at']}
    action={(row, reload) =>
      row.status === 'offered' && (
        <div className="flex gap-2">
          {['accept', 'decline'].map((choice) => (
            <Action
              key={choice}
              title={choice === 'accept' ? 'Accept' : 'Decline'}
              run={() => post(`/waitlist/offers/${row.id}/${choice}`)}
              done={reload}
            />
          ))}
        </div>
      )
    }
  />
)
export const Notifications = () => (
  <Records
    title="Alerts"
    path="/notifications"
    fields={['title', 'body', 'created_at', 'read_at']}
    action={(row, reload) =>
      !row.read_at && (
        <Action title="Mark read" run={() => post(`/notifications/${row.id}/read`)} done={reload} />
      )
    }
  />
)

export function Profile() {
  const { user } = useAuth()
  const state = useData('/customer/preferences')
  return (
    <Page title="Contact preferences">
      <p>
        {user?.full_name} · {user?.email}
      </p>
      <Data state={state}>
        {(data) => (
          <Card className="space-y-3 p-4">
            <p>Preferred language · {value(data.preferred_language)}</p>
            <div className="flex gap-2">
              {['en', 'hi', 'mixed']
                .filter((l) => l !== data.preferred_language)
                .map((l) => (
                  <Action
                    key={l}
                    title={l === 'en' ? 'English' : l === 'hi' ? 'Hindi' : 'Hinglish'}
                    run={() =>
                      api('/customer/preferences', { method: 'PUT', body: { preferred_language: l } })
                    }
                    done={state.reload}
                  />
                ))}
            </div>
            <p>
              Confirmation calls:{' '}
              {data.do_not_call
                ? 'Opted out'
                : data.consent_confirmation_contact
                  ? 'Allowed'
                  : 'Consent required'}
            </p>
            <Action
              title={data.do_not_call ? 'Allow confirmation calls' : 'Opt out of confirmation calls'}
              run={() =>
                api('/customer/preferences', {
                  method: 'PUT',
                  body: {
                    do_not_call: !data.do_not_call,
                    consent_confirmation_contact: Boolean(data.do_not_call),
                  },
                })
              }
              done={state.reload}
            />
          </Card>
        )}
      </Data>
    </Page>
  )
}

function Job({ id, close, reload }: { id: string; close: () => void; reload: () => void }) {
  const state = useData('/jobs/' + id)
  const [note, setNote] = useState('')
  const names: Record<string, string> = {
    acknowledged: 'Acknowledge',
    on_the_way: 'Start travel',
    arrived: 'Mark arrived',
    in_progress: 'Start repair',
    completed: 'Complete repair',
    unable_to_complete: 'Report inability to complete',
  }
  return (
    <Drawer title="Job details" close={close}>
      <Data state={state}>
        {(d) => {
          const allowed = d.allowed_statuses as string[]
          const update = (s: string) => (
            <Action
              key={s}
              title={names[s]}
              run={() => post('/jobs/' + id + '/status', { status: s, note: note.trim() || undefined })}
              done={() => {
                setNote('')
                void state.reload()
                reload()
              }}
            />
          )
          return (
            <>
              <div className="line">
                <strong>{value(d.reference)}</strong>
                <Status status={d.status} />
              </div>
              <Facts
                data={{ ...d, phone: object(d.customer).phone }}
                fields={[
                  'date',
                  'slot_label',
                  'appliance_label',
                  'problem',
                  'customer',
                  'availability_status',
                  'address',
                  'landmark',
                  'phone',
                  'job_status',
                  'notes',
                ]}
              />
              {allowed.length > 0 && (
                <>
                  <Field label="Repair notes">
                    <Textarea value={note} maxLength={1000} onChange={(e) => setNote(e.target.value)} />
                  </Field>
                  {allowed.filter((s) => s !== 'unable_to_complete').map(update)}
                  {allowed.includes('unable_to_complete') && (
                    <details className="disclose">
                      <summary>Can’t complete this job?</summary>
                      {note.trim() ? update('unable_to_complete') : 'Enter the reason in repair notes first.'}
                    </details>
                  )}
                </>
              )}
              <History data={d} />
            </>
          )
        }}
      </Data>
    </Drawer>
  )
}
function DayControl({
  day,
  today,
  change,
  step = 1,
}: {
  day: string
  today: string
  change: (v: string) => void
  step?: number
}) {
  function shift(n: number) {
    const d = new Date(day + 'T00:00:00Z')
    d.setUTCDate(d.getUTCDate() + n * step)
    change(d.toISOString().slice(0, 10))
  }
  return (
    <div className="day">
      <button className="icon" aria-label="Previous date" onClick={() => shift(-1)}>
        <ChevronLeft size={16} />
      </button>
      <Input
        aria-label="Schedule date"
        type="date"
        value={day}
        onChange={(e) => {
          if (e.target.value) change(e.target.value)
        }}
      />
      <button className="icon" aria-label="Next date" onClick={() => shift(1)}>
        <ChevronRight size={16} />
      </button>
      <button className="link" onClick={() => change(today)}>
        Today
      </button>
    </div>
  )
}
function Work({ schedule = false }: { schedule?: boolean }) {
  const [day, setDay] = useState(''),
    [id, setId] = useState('')
  const state = useData('/technicians/me/' + (schedule ? 'schedule' + (day ? '?date=' + day : '') : 'jobs'))
  return (
    <Page title={schedule ? 'My schedule' : 'Assigned jobs'}>
      <Data state={state}>
        {(data) => {
          const jobs = schedule
            ? rows(data.slots).flatMap((s) => (s.job ? [object(s.job)] : []))
            : rows(data.items)
          const active = jobs.filter((j) => j.status === 'confirmed' && String(j.date) >= String(data.date))
          const next = active[0]
          return (
            <>
              {schedule ? (
                <DayControl day={String(data.date)} today={String(data.today)} change={setDay} />
              ) : (
                <>
                  <div className="metrics">
                    {[
                      ['Today', active.filter((j) => j.date === data.date).length],
                      ['Awaiting acknowledgement', active.filter((j) => j.job_status === 'assigned').length],
                      ['Completed', jobs.filter((j) => j.status === 'completed').length],
                    ].map(([k, v]) => (
                      <div key={k}>
                        {k}
                        <strong>{v}</strong>
                      </div>
                    ))}
                  </div>
                  {next && (
                    <div className="line focusJob">
                      <div>
                        <h2>
                          <Clock3 size={18} /> Next visit · {label(next.date)} · {label(next.slot_label)}
                        </h2>
                        <p>
                          {label(next.appliance_label)} · {label(next.problem)}
                        </p>
                      </div>
                      <Button onClick={() => setId(String(next.id))}>Open next job</Button>
                    </div>
                  )}
                </>
              )}
              <List
                items={jobs}
                fields={['reference', 'date', 'slot_label', 'appliance_label', 'status', 'job_status']}
                action={(r) => (
                  <button className="link" onClick={() => setId(String(r.id))}>
                    Job details
                  </button>
                )}
                empty="No jobs scheduled for this date."
              />
              {id && <Job id={id} close={() => setId('')} reload={state.reload} />}
            </>
          )
        }}
      </Data>
    </Page>
  )
}
export const TechJobs = () => <Work />
export const TechSchedule = () => <Work schedule />
export function TechProfile() {
  const state = useData('/technicians/me')
  const [command, setCommand] = useState<Row>()
  const path = '/technicians/me/telegram'
  return (
    <Page title="Technician profile">
      <Data state={state}>
        {(data) => {
          const tg = object(data.telegram)
          return (
            <div className="split">
              <Facts
                data={object(data.technician)}
                fields={[
                  'name',
                  'email',
                  'phone',
                  'service_area',
                  'skills',
                  'work_start',
                  'work_end',
                  'is_available',
                ]}
              />
              <div className="stack">
                <h2>Telegram notifications</h2>
                <p>
                  {tg.bot_configured
                    ? 'Bot configured · delivery unverified'
                    : 'Bot unavailable · in-app alerts only'}
                </p>
                {tg.linked ? (
                  <>
                    <p>Account linked {value(tg.linked_at)}</p>
                    <Action
                      title="Unlink Telegram"
                      run={() => api(path, { method: 'DELETE' })}
                      done={state.reload}
                    />
                  </>
                ) : (
                  !!tg.bot_configured && (
                    <>
                      <p>Generate a command and send it privately to the service bot within 15 minutes.</p>
                      <Action
                        title="Generate link command"
                        run={async () => setCommand(await post(path + '/link-token'))}
                      />
                      {command && <code>{String(command.command)}</code>}
                      <Button variant="secondary" onClick={state.reload}>
                        Refresh status
                      </Button>
                    </>
                  )
                )}
              </div>
            </div>
          )
        }}
      </Data>
    </Page>
  )
}
function BookingDrawer({ id, close, done }: { id: string; close: () => void; done: () => void }) {
  const path = '/admin/appointments/' + id
  const state = useData(path)
  return (
    <Drawer title="Visit details" close={close}>
      <Data state={state}>
        {(d) => (
          <>
            <Facts
              data={d}
              fields={[
                'reference',
                'status',
                'date',
                'slot_label',
                'customer',
                'technician',
                'appliance_label',
                'problem',
                'address',
                'landmark',
                'notes',
                'cancel_reason',
              ]}
            />
            {canChange(d) && (
              <Reschedule
                path={path}
                done={() => {
                  done()
                  close()
                }}
              />
            )}
            <History data={d} />
          </>
        )}
      </Data>
    </Drawer>
  )
}
export function AdminOverview() {
  const [day, setDay] = useState(''),
    [id, setId] = useState('')
  const state = useData('/admin/overview' + (day ? '?date=' + day : ''))
  return (
    <Page title="Operations overview">
      <Data state={state}>
        {(d) => {
          const m = object(d.metrics)
          return (
            <>
              <div className="line">
                <DayControl day={String(d.date)} today={String(d.today)} change={setDay} />
                <Link className="cta" to={'/admin/appointments?date=' + d.date}>
                  <CalendarDays size={17} /> Open schedule
                </Link>
              </div>
              <div className="metrics">
                {Object.entries({
                  scheduled: 'Scheduled visits',
                  confirmed_appointments: 'Confirmed',
                  pending_confirmations: 'Pending',
                  available_technicians: 'Available techs',
                  waiting_list_count: 'Waitlist · live',
                  human_escalation_count: 'Escalations · live',
                }).map(([k, s]) => (
                  <div key={k}>
                    {s}
                    <strong>{label(m[k])}</strong>
                  </div>
                ))}
              </div>
              <div className="split">
                <div className="stack">
                  <h2>Visits for {label(d.date)}</h2>
                  <List
                    items={rows(d.upcoming_appointments)}
                    fields={['slot_label', 'customer_name', 'appliance', 'technician_name', 'status']}
                    tools={false}
                    action={(r) => (
                      <button
                        aria-label={'View ' + r.reference}
                        className="icon"
                        onClick={() => setId(String(r.id))}
                      >
                        <ChevronRight size={16} />
                      </button>
                    )}
                    empty="No visits on this date."
                  />
                  <h2>Recent activity</h2>
                  <List
                    tools={false}
                    items={rows(d.recent_activity)}
                    fields={['action', 'actor_role', 'at']}
                  />
                </div>
                <div className="stack">
                  <h2>Technician workload</h2>
                  <div className="panel">
                    {rows(d.technician_workload).map((t) => (
                      <div key={String(t.name)}>
                        <div className="line">
                          <span>
                            {label(t.name)} {!t.is_available && '· Off duty'}
                          </span>
                          <strong>
                            {value(t.jobs)} / {value(t.max_daily_jobs)}
                          </strong>
                        </div>
                        <progress
                          aria-label={String(t.name)}
                          value={Number(t.jobs)}
                          max={Number(t.max_daily_jobs)}
                        />
                      </div>
                    ))}
                  </div>
                  <div className="line">
                    <h2>Priority queue</h2>
                    <Link className="link" to="/admin/handoffs">
                      Review
                    </Link>
                  </div>
                  <div className="panel">
                    {rows(d.escalation_queue).map((r) => (
                      <div key={String(r.id)}>
                        <Status status={r.severity} /> {value(r.reference)}
                        <p>{value(r.reason)}</p>
                      </div>
                    ))}
                    {!rows(d.escalation_queue).length && 'No open escalations.'}
                  </div>
                  <h2>Call outcomes · all dates</h2>
                  <div className="panel">
                    {rows(d.confirmation_outcomes).map((o) => (
                      <div key={String(o.outcome)} className="line">
                        <Status status={o.outcome} />
                        <strong>{value(o.count)}</strong>
                      </div>
                    ))}
                    {!rows(d.confirmation_outcomes).length && 'No completed calls yet.'}
                  </div>
                </div>
              </div>
              {id && <BookingDrawer id={id} close={() => setId('')} done={state.reload} />}
            </>
          )
        }}
      </Data>
    </Page>
  )
}
export function AdminAppointments() {
  const [params] = useSearchParams()
  const [day, setDay] = useState(params.get('date') ?? ''),
    [week, setWeek] = useState(false),
    [id, setId] = useState('')
  const state = useData('/admin/schedule?view=' + (week ? 'week' : 'day') + (day ? '&date=' + day : ''))
  const visits = useData('/admin/appointments?page_size=100')
  return (
    <Page title="Technician schedule">
      <Data state={state}>
        {(d) => (
          <>
            <div className="line">
              <DayControl
                day={String(d.date ?? d.from)}
                today={String(d.today)}
                step={week ? 7 : 1}
                change={setDay}
              />
              <div className="flex gap-2">
                {['Day', 'Week'].map((v, i) => (
                  <Button
                    key={v}
                    variant={week === !!i ? 'primary' : 'secondary'}
                    onClick={() => setWeek(!!i)}
                  >
                    {v}
                  </Button>
                ))}
              </div>
            </div>
            {!!rows(d.conflicts).length && (
              <Alert>Scheduling conflicts detected. Review affected visits before dispatch.</Alert>
            )}
            {d.view === 'week' ? (
              <div className="panel">
                {rows(d.days).map((r) => (
                  <button
                    className="line w-full"
                    key={String(r.date)}
                    onClick={() => {
                      setDay(String(r.date))
                      setWeek(false)
                    }}
                  >
                    <strong>
                      {label(r.weekday)} {label(r.date)}
                    </strong>
                    {rows(r.by_technician).map((t) => (
                      <span key={String(t.name)}>
                        {label(t.name)} · {value(t.jobs)}
                      </span>
                    ))}
                    <span>{value(r.total)} visits</span>
                  </button>
                ))}
              </div>
            ) : (
              <>
                <div className="schedule">
                  {rows(d.technicians).map((t) => (
                    <div key={String(t.name)}>
                      <h2>{label(t.name)}</h2>
                      <p className="muted">
                        {value(t.job_count)} of {value(t.max_daily_jobs)} jobs ·{' '}
                        {t.is_available ? 'On duty' : 'Unavailable'}
                      </p>
                      {rows(t.slots).map((s) => {
                        const j = object(s.job)
                        return s.job ? (
                          <button key={String(s.slot)} onClick={() => setId(String(j.appointment_id))}>
                            <strong>
                              {value(s.slot)} · {value(j.customer_name)}
                            </strong>
                            <span>
                              {value(j.appliance)} · {value(j.status)}
                            </span>
                          </button>
                        ) : (
                          <div key={String(s.slot)}>
                            {value(s.slot)} · {s.available ? 'Open' : 'Unavailable'}
                          </div>
                        )
                      })}
                    </div>
                  ))}
                </div>
                {!!rows(d.unassigned).length && (
                  <>
                    <h2>Unassigned</h2>
                    <List
                      items={rows(d.unassigned)}
                      fields={['reference', 'slot', 'status']}
                      action={(r) => (
                        <button className="link" onClick={() => setId(String(r.appointment_id))}>
                          Review
                        </button>
                      )}
                    />
                  </>
                )}
              </>
            )}
          </>
        )}
      </Data>
      <h2>Customer bookings · all dates</h2>
      <Data state={visits}>
        {(d) => (
          <List
            items={rows(d.items)}
            fields={visitFields}
            action={(r) => (
              <button className="link" onClick={() => setId(String(r.id))}>
                View booking
              </button>
            )}
          />
        )}
      </Data>
      {id && (
        <BookingDrawer
          id={id}
          close={() => setId('')}
          done={() => {
            void state.reload()
            void visits.reload()
          }}
        />
      )}
    </Page>
  )
}
export function AdminHandoffs() {
  const state = useData('/admin/handoffs?page_size=100')
  const [id, setId] = useState(''),
    [note, setNote] = useState('')
  return (
    <Page title="Human handoffs">
      <Data state={state}>
        {(data) => {
          const items = rows(data.items),
            r = items.find((item) => item.id === id)
          const update = (title: string, path: string) => (
            <Action
              title={title}
              run={() => post('/admin/handoffs/' + id + '/' + path, { resolution_note: note.trim() })}
              done={() => {
                setNote('')
                void state.reload()
              }}
            />
          )
          return (
            <>
              <List
                items={items}
                fields={['severity', 'reference', 'customer_name', 'reason', 'owner', 'status']}
                action={(item) => (
                  <button
                    className="link"
                    onClick={() => {
                      setId(String(item.id))
                      setNote('')
                    }}
                  >
                    Review
                  </button>
                )}
                empty="No cases need review."
              />
              {r && (
                <Drawer title={label(r.reference)} close={() => setId('')}>
                  <Status status={r.severity} />
                  <Facts
                    data={r}
                    fields={[
                      'reason',
                      'customer_name',
                      'appointment_reference',
                      'created_at',
                      'status',
                      'owner',
                      'resolution_note',
                    ]}
                  />
                  {r.conversation_id != null && (
                    <Link className="link" to={'/admin/calls?conversation=' + r.conversation_id}>
                      Open transcript
                    </Link>
                  )}
                  <Json title="Context and notes" value={r.context} />
                  {r.status === 'open' && update('Claim case', 'claim')}
                  <Field label="Case note">
                    <Textarea maxLength={1000} value={note} onChange={(e) => setNote(e.target.value)} />
                  </Field>
                  {note.trim().length >= 2 &&
                    (r.status === 'resolved' ? (
                      update('Reopen case', 'notes?reopen=true')
                    ) : (
                      <div className="line">
                        {update('Add note', 'notes')}
                        {update('Resolve case', 'resolve')}
                      </div>
                    ))}
                </Drawer>
              )}
            </>
          )
        }}
      </Data>
    </Page>
  )
}
export function AdminWaitlist() {
  const state = useData('/admin/waiting-list')
  return (
    <Page title="Waiting list">
      <Data state={state}>
        {(d) => (
          <>
            <List
              items={rows(d.entries)}
              fields={['customer_name', 'appliance', 'urgency', 'preferred_date', 'preferred_slot', 'status']}
            />
            <h2>Allocation offers</h2>
            <List items={rows(d.offers)} fields={['customer_name', 'date', 'slot', 'status', 'expires_at']} />
          </>
        )}
      </Data>
    </Page>
  )
}
export function AdminCalls() {
  const list = useData('/admin/conversations')
  const visits = useData('/admin/appointments?page_size=100')
  const [appointment, setAppointment] = useState('')
  const [params] = useSearchParams()
  const [selected, setSelected] = useState(params.get('conversation') ?? '')
  const calls = useData('/admin/calls?page_size=100')
  const detail = useApi(
    () => (selected ? api<Row>(`/admin/conversations/${selected}`) : Promise.resolve(null)),
    [selected],
  )
  return (
    <Page title="Calls and agent workflow">
      <Data state={visits}>
        {(data) => (
          <div className="max-w-lg">
            <Field label="Appointment to simulate">
              <Select value={appointment} onChange={(event) => setAppointment(event.target.value)}>
                <option value="">Select an appointment</option>
                {rows(data.items)
                  .filter(
                    (row) => !['cancelled', 'completed', 'unable_to_complete'].includes(String(row.status)),
                  )
                  .map((row) => (
                    <option key={String(row.id)} value={String(row.id)}>
                      {label(row.reference)} · {label((row.customer as Row | undefined)?.name)} ·{' '}
                      {label(row.slot_label)}
                    </option>
                  ))}
              </Select>
            </Field>
          </div>
        )}
      </Data>
      {appointment && <Conversation key={appointment} appointmentId={appointment} />}
      <Data state={list}>
        {(data) => (
          <List
            items={rows(data.items)}
            fields={['updated_at', 'channel', 'language', 'message_count', 'status']}
            action={(row) => (
              <Button variant="secondary" onClick={() => setSelected(String(row.conversation_id))}>
                Inspect conversation
              </Button>
            )}
          />
        )}
      </Data>
      <h2>Call attempts</h2>
      <Data state={calls}>
        {(d) => (
          <List
            items={rows(d.items)}
            fields={['appointment_reference', 'mode', 'attempt_number', 'status', 'outcome']}
          />
        )}
      </Data>
      {selected && (
        <Drawer title="Conversation" close={() => setSelected('')}>
          <Data state={detail}>
            {(data) => (
              <>
                <h2 className="text-lg font-semibold">Saved conversation and graph runs</h2>
                {rows(object(data.conversation).messages).map((m, i) => (
                  <p key={i} className="bubble">
                    <strong>
                      {value(m.role)} · {value(m.at)}
                    </strong>
                    <br />
                    {String(m.content)}
                  </p>
                ))}
                {rows(data.runs).map((run) => (
                  <Card key={String(run.run_id)} className="p-4">
                    <h3 className="font-semibold">{label(run.execution_status ?? run.scenario)}</h3>
                    <Facts
                      data={run}
                      fields={['ai_mode', 'duration_ms', 'handoff_reason', 'model_error', 'rag_sources']}
                    />
                    <Json title="Extracted details" value={run.extracted} />
                    <ol aria-label="Executed nodes in order" className="mt-3 flex flex-wrap gap-2">
                      {rows(run.nodes).map((node, index) => (
                        <li key={index}>
                          <Badge tone="sky">
                            {index + 1}. {label(node.node)}
                          </Badge>
                        </li>
                      ))}
                    </ol>
                    {run.decision_reason != null && (
                      <p className="mt-2 text-sm">{String(run.decision_reason)}</p>
                    )}
                  </Card>
                ))}
                <Json title="MongoDB document and executed nodes" value={data} />
              </>
            )}
          </Data>
        </Drawer>
      )}
    </Page>
  )
}
export const AdminTechnicians = () => (
  <Records
    title="Technicians"
    path="/admin/technicians"
    fields={['name', 'tomorrow_jobs', 'service_area', 'is_available', 'max_daily_jobs']}
    action={(row, reload) => (
      <Action
        title={row.is_available ? 'Mark unavailable' : 'Mark available'}
        done={reload}
        run={() =>
          api(`/admin/technicians/${row.id ?? row.technician_id}/availability`, {
            method: 'PATCH',
            query: { is_available: !row.is_available },
          })
        }
      />
    )}
  />
)
export const AdminNotifications = () => (
  <Records
    title="Notification outbox"
    path="/admin/notifications"
    fields={['event_type', 'created_at', 'attempts', 'status', 'last_error']}
    action={(r, reload) => (
      <>
        {r.status === 'failed' && (
          <Action
            title="Retry"
            done={reload}
            run={() => post('/admin/notifications/outbox/' + r.id + '/retry')}
          />
        )}{' '}
        {r.delivery_result != null && <Json title="Delivery" value={r.delivery_result} />}
      </>
    )}
  />
)
function Inspection({ title, path }: { title: string; path: string }) {
  const state = useData(path)
  return (
    <Page title={title}>
      <Data state={state}>
        {(d) => (
          <>
            <Facts data={d} fields={Object.keys(d).filter((k) => typeof d[k] !== 'object')} />
            <div className="grid gap-5 lg:grid-cols-2">
              {Object.entries(d)
                .filter(([, v]) => v && typeof v === 'object')
                .map(([k, v]) => (
                  <div className="stack" key={k}>
                    <h2 className="capitalize">{label(k)}</h2>
                    {Array.isArray(v) ? (
                      typeof v[0] === 'string' ? (
                        value(v)
                      ) : (
                        <List tools={false} items={rows(v)} fields={Object.keys(v[0] ?? {})} />
                      )
                    ) : (
                      <>
                        <Facts
                          data={object(v)}
                          fields={Object.keys(object(v)).filter((f) => typeof object(v)[f] !== 'object')}
                        />
                        {Object.entries(object(v))
                          .filter(([, x]) => x && typeof x === 'object')
                          .map(([f, x]) => (
                            <div key={f}>
                              <h3>{label(f)}</h3>
                              <Facts data={object(x)} fields={Object.keys(object(x))} />
                            </div>
                          ))}
                      </>
                    )}
                    {k === 'integrations' && (
                      <p className="muted">
                        Configuration only. Delivery and connectivity require separate verification.
                      </p>
                    )}
                  </div>
                ))}
            </div>
          </>
        )}
      </Data>
    </Page>
  )
}
export function AdminKnowledge() {
  const [query, setQuery] = useState('')
  const [result, setResult] = useState<Row | null>(null)
  const state = useData('/admin/knowledge')
  return (
    <Page title="Service knowledge base">
      <Card className="mt-5 space-y-3 p-4">
        <h2 className="font-semibold">Try FAQ retrieval</h2>
        <Field label="Service question">
          <Input
            value={query}
            maxLength={2000}
            onChange={(event) => {
              setResult(null)
              setQuery(event.target.value)
            }}
          />
        </Field>
        {query.trim() && (
          <Action
            title="Search knowledge base"
            run={async () => setResult(await post('/admin/knowledge/query', { message: query.trim() }))}
          />
        )}
        {result && (
          <>
            <p role="status" className="whitespace-pre-wrap text-sm">
              {String(result.answer)}
            </p>
            <Json title="Retrieved sources" value={result} />
          </>
        )}
      </Card>
      <Data state={state}>
        {(d) => <List items={rows(d.chunks)} fields={['title', 'heading', 'preview']} />}
      </Data>
    </Page>
  )
}
export const AdminAnalytics = () => <Inspection title="Operations analytics" path="/admin/analytics" />
export const AdminSystem = () => <Inspection title="System status" path="/admin/system" />
export const AdminSettings = () => <Inspection title="Runtime settings" path="/admin/settings" />

function Scenario({ item }: { item: Row }) {
  const [result, setResult] = useState<Row | null>(null)
  return (
    <Card className="space-y-3 p-4">
      <h2 className="font-semibold">{String(item.title)}</h2>
      <Json
        title="Customer input and expected behavior"
        value={{ input: item.input, expected: item.expected }}
      />
      <Action
        title="Run scenario"
        run={async () => setResult(await post(`/admin/scenarios/${item.id}/run`))}
      />
      {result && (
        <>
          <Badge tone={result.passed ? 'green' : 'red'}>{result.passed ? 'Passed' : 'Failed'}</Badge>
          <Json title="Actual result, execution path, and database evidence" value={result} />
        </>
      )}
    </Card>
  )
}

export function AdminScenarios() {
  const state = useData('/admin/scenarios')
  return (
    <Page title="Test scenario lab">
      <p className="text-sm text-slate-600">Each run adds synthetic test records to the demo databases.</p>
      <Data state={state}>
        {(data) => (
          <div className="grid gap-4 md:grid-cols-2">
            {rows(data.scenarios).map((item) => (
              <Scenario key={String(item.id)} item={item} />
            ))}
          </div>
        )}
      </Data>
    </Page>
  )
}
