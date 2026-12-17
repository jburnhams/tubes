// The admin area's frame: Strata's AppShell (product name, side nav, main region) around the
// screens that run the server (Library, Suggestions, Plex, Viewing, History, Cache, YouTube quota, System, Settings), in Strata's look. The watching side has
// its own frame (watch/Shell.tsx) in the old Tubes look; the first nav item goes back to it.
import { ChartLine, Clapperboard, Eye, Gauge, HardDrive, History, Library, Server, Settings, Tag, Tv } from 'lucide-react'
import { Outlet } from 'react-router'
import { AppShell, type NavItem } from 'strata-react'

export const nav: NavItem[] = [
  { to: '/', label: 'Back to watching', icon: Tv, end: true },
  { to: '/admin/library', label: 'Library', icon: Library },
  { to: '/admin/suggestions', label: 'Suggestions', icon: History },
  { to: '/admin/plex', label: 'Plex', icon: Clapperboard },
  { to: '/admin/viewing', label: 'Viewing', icon: Eye },
  { to: '/admin/history', label: 'History', icon: ChartLine },
  { to: '/admin/cache', label: 'Cache', icon: HardDrive },
  { to: '/admin/quota', label: 'YouTube quota', icon: Gauge },
  { to: '/admin/tags', label: 'Tags', icon: Tag },
  { to: '/admin/system', label: 'System', icon: Server },
  { to: '/admin/settings', label: 'Settings', icon: Settings },
]

export const product = 'Tubes admin'

export function Layout() {
  return (
    <AppShell product={product} nav={nav}>
      <div className="grid max-w-6xl gap-8 pb-16">
        <Outlet />
      </div>
    </AppShell>
  )
}
