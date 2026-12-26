export const field = 'rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm'
export const primary =
  'rounded-lg bg-sky-700 px-3.5 py-2 text-sm font-semibold text-white hover:bg-sky-800 disabled:opacity-40'
export const secondary =
  'rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-40'
export const card = 'grid gap-4 rounded-xl border border-slate-200 bg-white p-4'
export const errorBox = 'rounded-xl border border-rose-200 bg-rose-50 p-3 text-sm text-rose-800'
export const okBox = 'rounded-xl border border-emerald-200 bg-emerald-50 p-3 text-sm text-emerald-800'

export type Label = 'public' | 'internal' | 'contains_pii'
export const LABEL_TEXT: Record<Label, string> = {
  public: 'Public',
  internal: 'Internal',
  contains_pii: 'Contains PII',
}
export const labelStyle = (label: Label | null) =>
  label === 'public'
    ? 'bg-emerald-100 text-emerald-800'
    : label === 'internal'
      ? 'bg-sky-100 text-sky-800'
      : label === 'contains_pii'
        ? 'bg-rose-100 text-rose-800'
        : 'bg-amber-100 text-amber-900'
