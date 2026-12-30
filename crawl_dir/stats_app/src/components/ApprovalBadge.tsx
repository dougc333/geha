/** Says in words whether a person has approved something, for visitors to the read-only website. */
export function ApprovalBadge({ approved, what = '' }: { approved: boolean; what?: string }) {
  return (
    <span className={`rounded px-2 py-0.5 text-xs font-semibold whitespace-nowrap ${approved ? 'bg-emerald-100 text-emerald-800' : 'bg-amber-100 text-amber-900'}`}>
      {what && `${what}: `}{approved ? 'Approved' : 'Not approved'}
    </span>
  )
}
