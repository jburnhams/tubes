// The one question: "Which of these do I want?" A row of the choices most searches use (channel, group, order) and a
// "More filters" panel for the rest, every choice held in the URL (?channel=&sort=…) so a narrowed search can be linked.
// Stand-in for a strata-react `FilterBar` (the same props: fields with a `param`, options, and `more` to put in the panel,
// switches for on/off ones): kept small and generic so it can move there as it is, then this file goes.
import { SlidersHorizontal } from 'lucide-react'
import { useSearchParams } from 'react-router'
import { Button, Field, NativeSelect, Popover, Switch } from 'strata-react'

export interface SelectField { param: string; label: string; any: string; options: { value: string; label: string }[]; more?: boolean }
export interface SwitchField { param: string; label: string }

/** The choices the URL holds right now, each only if it is one of its options (a stale or typed value is ignored, as if unset; while the options are still loading, any). */
export function chosen(params: URLSearchParams, fields: SelectField[], switches: SwitchField[] = []): Record<string, string> {
  const out: Record<string, string> = {}
  for (const f of fields) {
    const v = params.get(f.param)
    if (v && (f.options.length === 0 || f.options.some(o => o.value === v))) out[f.param] = v   // options not loaded yet: take the link's word, so the first read is already narrowed
  }
  for (const s of switches) if (params.get(s.param) === '1') out[s.param] = '1'
  return out
}

export function FilterBar({ label, fields, switches = [] }: { label: string; fields: SelectField[]; switches?: SwitchField[] }) {
  const [params, setParams] = useSearchParams()
  const now = chosen(params, fields, switches)
  const change = (changes: Record<string, string | null>) => setParams(prev => {        // one update for all: router's updates in one tick do not build on each other
    const next = new URLSearchParams(prev)
    for (const [param, value] of Object.entries(changes)) { if (value) next.set(param, value); else next.delete(param) }
    return next
  }, { replace: true })
  const set = (param: string, value: string | null) => change({ [param]: value })
  const select = (f: SelectField, compact: boolean) => (
    <Field key={f.param} label={f.label} className={compact ? undefined : 'min-w-36'}>
      <NativeSelect size="sm" value={now[f.param] ?? ''} onChange={e => set(f.param, e.target.value || null)}>
        <option value="">{f.any}</option>
        {f.options.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}
      </NativeSelect>
    </Field>
  )
  const main = fields.filter(f => !f.more)
  const more = fields.filter(f => f.more)
  const active = [...more.map(f => f.param), ...switches.map(s => s.param)].filter(p => now[p]).length
  return (
    <div role="group" aria-label={label} className="mb-4 flex flex-wrap items-end gap-3">
      {main.map(f => select(f, false))}
      {(more.length > 0 || switches.length > 0) && (
        <Popover label="More filters" trigger={<Button variant="outline" size="sm"><SlidersHorizontal className="size-4" aria-hidden />{active ? `More filters (${active})` : 'More filters'}</Button>}>
          <div className="grid gap-3">
            {more.map(f => select(f, true))}
            {switches.map(s => <Switch key={s.param} label={s.label} on={now[s.param] === '1'} onChange={on => set(s.param, on ? '1' : null)} />)}
            {active > 0 && <Button variant="ghost" size="sm" onPress={() => change(Object.fromEntries([...more.map(f => f.param), ...switches.map(s => s.param)].map(p => [p, null])))}>Clear these</Button>}
          </div>
        </Popover>
      )}
    </div>
  )
}
