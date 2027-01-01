// The watching side's frame, as the old Tubes app laid it out: a fixed top bar (menu button, the
// mark, a search box in the middle), a left rail (Home, Channels, Tags with its types beneath, then Admin) and the page. The menu button folds the rail to icons; on a phone it starts
// folded. The admin area has its own frame (screens/Layout.tsx) in Strata's look.
import { Home, Maximize, Menu, Minimize, Search, Settings, Tag, Tv } from 'lucide-react'
import { useState, type FormEvent, type ReactNode } from 'react'
import { Link, NavLink, Outlet, useLocation, useNavigate, useSearchParams } from 'react-router'
import { useLoad } from 'strata-react'
import { api, keys } from '../api'
import { canAppFull, setAppFull, useAppFull, useAway, usePointerKept, useWindowFocused } from './fullScreen'
import { useReconcile } from './missing'
import { FILTER_PARAMS } from './SearchScreen'
import { tagPath } from './TagsScreen'

export function Mark() {
  return (
    <Link to="/" className="flex items-center gap-1.5 px-1" aria-label="Tubes home">
      <span aria-hidden className="grid h-6 w-8 place-items-center rounded-tube-sm bg-tube-red text-tube-on-red"><Tv className="size-4" strokeWidth={2.5} /></span>
      <span className="text-tube-lg font-bold tracking-tight text-tube-ink">Tubes</span>
    </Link>
  )
}

export function SearchBox() {
  const [params] = useSearchParams()
  const [q, setQ] = useState(params.get('q') ?? '')
  const navigate = useNavigate()
  const onSubmit = (e: FormEvent) => {
    e.preventDefault()
    if (!q.trim()) return
    const next = new URLSearchParams({ q: q.trim() })                 // a new search on the search page keeps its filters
    for (const k of FILTER_PARAMS) if (params.get(k)) next.set(k, params.get(k)!)
    navigate(`/search?${next}`)
  }
  return (
    <form role="search" onSubmit={onSubmit} className="flex min-w-0 flex-1 justify-center">
      <div className="flex w-full max-w-xl">
        <input
          type="search" value={q} onChange={e => setQ(e.target.value)} placeholder="Search" aria-label="Search titles" autoComplete="off"
          className="h-10 min-w-0 flex-1 rounded-l-full border border-tube-field-line bg-tube-field px-4 text-tube-base text-tube-ink placeholder:text-tube-quiet focus:border-tube-focus focus:outline-none"
        />
        <button type="submit" aria-label="Search" className="grid h-10 w-16 place-items-center rounded-r-full border border-l-0 border-tube-field-line bg-tube-chip text-tube-ink hover:bg-tube-chip-hover">
          <Search className="size-5" strokeWidth={1.75} />
        </button>
      </div>
    </form>
  )
}

function RailLink({ to, icon, label, wide, end }: { to: string; icon: ReactNode; label: string; wide: boolean; end?: boolean }) {
  return (
    <NavLink
      to={to} end={end}
      className={({ isActive }) => `flex items-center rounded-tube-sm text-tube-ink hover:bg-tube-chip ${isActive ? 'bg-tube-chip font-medium' : ''} ${wide ? 'h-10 gap-6 px-3 text-tube-sm' : 'flex-col justify-center gap-1 py-4 text-tube-xs'}`}
    >
      {icon}<span className={wide ? 'truncate' : 'text-center'}>{label}</span>
    </NavLink>
  )
}

/** The types worth a place in the rail, in the order of their use; the rest are behind More. */
const USEFUL = ['franchise', 'activity', 'topic', 'studio', 'genre']

/** The tag types under the Tags link, each a link to its values, with a dot in the type's lozenge colour; only while the rail is wide. The useful
 * ones come first, in `USEFUL`'s order; the others wait behind More (open when one of them is the page, or when none is useful). */
function TagTypes() {
  const types = useLoad({ queryKey: keys.tagTypes, queryFn: api.tagTypes })
  const [more, setMore] = useState(false)
  const here = useLocation().pathname
  if (types.status !== 'ready' || types.data.length === 0) return null
  const useful = USEFUL.flatMap(slug => types.data.filter(t => t.type === slug))
  const rest = types.data.filter(t => !USEFUL.includes(t.type))
  const open = more || useful.length === 0 || rest.some(t => here === tagPath(t.type) || here.startsWith(`${tagPath(t.type)}/`))
  const shown = open ? [...useful, ...rest] : useful
  return (
    <ul aria-label="Tag types" className="mb-1 ml-9 grid gap-0.5">
      {shown.map(t => (
        <li key={t.type}>
          <NavLink to={tagPath(t.type)} className={({ isActive }) => `flex h-8 items-center gap-3 rounded-tube-sm px-3 text-tube-sm text-tube-ink hover:bg-tube-chip ${isActive ? 'bg-tube-chip font-medium' : ''}`}>
            <span aria-hidden className="size-2.5 shrink-0 rounded-pill" style={{ background: `var(--tag-${t.colour})` }} /><span className="truncate">{t.name}</span>
          </NavLink>
        </li>
      ))}
      {rest.length > 0 && useful.length > 0 && (
        <li>
          <button type="button" aria-expanded={open} onClick={() => setMore(!open)} className="flex h-8 w-full items-center rounded-tube-sm px-3 text-tube-sm text-tube-muted hover:bg-tube-chip">
            {open ? 'Less' : 'More'}
          </button>
        </li>
      )}
    </ul>
  )
}

function Rail({ wide, away }: { wide: boolean; away: boolean }) {
  const icon = 'size-6 shrink-0'
  return (
    <nav data-bar="rail" inert={away} aria-label="Main" className={`fixed top-14 bottom-0 left-0 overflow-y-auto bg-tube-page px-1 py-2 ${wide ? 'w-60 px-3' : 'w-18'}`}>
      <RailLink to="/" end icon={<Home className={icon} strokeWidth={1.75} />} label="Home" wide={wide} />
      <RailLink to="/channels" icon={<Tv className={icon} strokeWidth={1.75} />} label="Channels" wide={wide} />
      <RailLink to="/tags" icon={<Tag className={icon} strokeWidth={1.75} />} label="Tags" wide={wide} />
      {wide && <TagTypes />}
      <div className={wide ? 'mt-3 border-t border-tube-line pt-3' : ''}>
        <RailLink to="/admin" icon={<Settings className={icon} strokeWidth={1.75} />} label="Admin" wide={wide} />
      </div>
    </nav>
  )
}

// Folded on a phone-width screen; wide where the browser cannot say (jsdom has no matchMedia).
const startsWide = () => typeof window.matchMedia !== 'function' || !window.matchMedia('(max-width: 768px)').matches

export function Shell() {
  const [wide, setWide] = useState(startsWide)
  useReconcile()
  const full = useAppFull()
  const { pathname } = useLocation()
  const cinema = full && pathname.startsWith('/watch/')
  const away = useAway(cinema)
  const focused = useWindowFocused()
  const kept = usePointerKept()
  return (
    <div className="tube min-h-screen bg-tube-page font-tube text-tube-ink" data-cinema={cinema ? (wide ? 'wide' : 'folded') : undefined} data-away={away || undefined} data-hide-pointer={(away && focused && !kept) || undefined}>
      <header data-bar="top" inert={away} className="fixed inset-x-0 top-0 z-10 flex h-14 items-center gap-4 bg-tube-page px-4">
        <div className="flex shrink-0 items-center gap-2">
          <button type="button" onClick={() => setWide(w => !w)} aria-label={wide ? 'Fold the menu' : 'Open the menu'} aria-expanded={wide} className="grid size-10 place-items-center rounded-full hover:bg-tube-chip">
            <Menu className="size-6" strokeWidth={1.75} />
          </button>
          <Mark />
        </div>
        <SearchBox />
        <div className="flex shrink-0 justify-end md:w-32">
          {canAppFull() && (
            <button type="button" onClick={() => setAppFull(!full)} aria-label={full ? 'Leave full screen app' : 'Full screen app'} title={full ? 'Leave full screen' : 'Full screen'} className="grid size-10 place-items-center rounded-full hover:bg-tube-chip">
              {full ? <Minimize className="size-5" strokeWidth={1.75} /> : <Maximize className="size-5" strokeWidth={1.75} />}
            </button>
          )}
        </div>
      </header>
      <Rail wide={wide} away={away} />
      <main className={`pt-14 ${wide ? 'pl-60' : 'pl-18'}`}>
        <div className="px-6 py-6">
          <Outlet />
        </div>
      </main>
    </div>
  )
}
