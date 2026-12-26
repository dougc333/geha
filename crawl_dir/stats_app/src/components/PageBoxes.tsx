import { useState } from 'react'
import type { ReactNode } from 'react'

export type Box = { type: string; bbox: [number, number, number, number]; text: string }
export type DoclingCell = {
  row: number
  column: number
  row_span: number
  column_span: number
  header: boolean
  text: string
  bbox: [number, number, number, number] | null
}
export type DoclingTable = { table: number; bbox: [number, number, number, number]; rows: number; columns: number; cells: DoclingCell[] }

const COLORS: Record<string, string> = {
  heading: '#7c3aed',
  paragraph: '#0369a1',
  'list item': '#047857',
  table: '#c2410c',
  'table cell': '#ea580c',
  image: '#be185d',
  footer: '#64748b',
  header: '#64748b',
  other: '#a16207',
}
/** Docling's names for things, in the words the harness specs use. */
const KIND: Record<string, string> = {
  title: 'heading',
  section_header: 'heading',
  text: 'paragraph',
  list_item: 'list item',
  picture: 'image',
  chart: 'image',
  page_header: 'header',
  page_footer: 'footer',
}
const kindOf = (type: string) => KIND[type] ?? (type in COLORS ? type : 'other')

/** The page image with its boxes drawn on top, and a key whose entries switch each kind on or off. */
export function PageBoxes({ image, size, boxes, tables, empty }: {
  image: ReactNode
  size: [number, number] | undefined
  boxes: Box[]
  tables: DoclingTable[]
  empty: string
}) {
  const [off, setOff] = useState<string[]>([])
  const cells = tables.flatMap((table) => table.cells.flatMap((cell) => (cell.bbox ? [{ type: 'table cell', bbox: cell.bbox, text: cell.text }] : [])))
  const all = [...boxes, ...cells].map((box) => ({ ...box, kind: kindOf(box.type) }))
  const kinds = Object.keys(COLORS).filter((kind) => all.some((box) => box.kind === kind))
  return (
    <>
      <div className="relative">
        {image}
        {size && (
          <svg viewBox={`0 0 ${size[0]} ${size[1]}`} preserveAspectRatio="none" className="absolute inset-0 h-full w-full" role="img" aria-label={`${all.length} bounding boxes`}>
            {all.filter((box) => !off.includes(box.kind)).map(({ kind, type, text, bbox: [x0, y0, x1, y1] }, index) => (
              <rect
                key={index} x={x0} y={y0} width={x1 - x0} height={y1 - y0} stroke={COLORS[kind]} fill={COLORS[kind]}
                fillOpacity={kind === 'table' ? 0 : 0.08} strokeWidth={kind === 'table' ? 2 : kind === 'table cell' ? 0.6 : 1}
              >
                <title>{text ? `${type.replaceAll('_', ' ')}: ${text}` : type.replaceAll('_', ' ')}</title>
              </rect>
            ))}
          </svg>
        )}
      </div>
      {all.length === 0 ? <p className="mt-2 text-sm text-slate-600">{empty}</p> : (
        <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-slate-700">
          {kinds.map((kind) => (
            <label key={kind} className="flex items-center gap-1.5">
              <input
                type="checkbox" checked={!off.includes(kind)}
                onChange={() => setOff(off.includes(kind) ? off.filter((other) => other !== kind) : [...off, kind])}
              />
              <span aria-hidden className="inline-block size-3 border-2" style={{ borderColor: COLORS[kind] }} />
              {kind} {all.filter((box) => box.kind === kind).length}
            </label>
          ))}
        </div>
      )}
    </>
  )
}

/** What Docling read in each table, laid out by its own rows and columns. */
export function DoclingTables({ tables }: { tables: DoclingTable[] }) {
  return tables.map((table) => (
    <div key={table.table} className="mt-3 overflow-x-auto">
      <h4 className="mb-1 text-xs font-semibold text-slate-500">Docling table {table.table}: {table.rows} rows, {table.columns} columns</h4>
      <table className="w-full border-collapse text-xs">
        <tbody>
          {Array.from({ length: table.rows }, (_, row) => (
            <tr key={row}>
              {table.cells.filter((cell) => cell.row === row).sort((a, b) => a.column - b.column).map((cell) => {
                const Tag = cell.header ? 'th' : 'td'
                return (
                  <Tag key={cell.column} rowSpan={cell.row_span} colSpan={cell.column_span} className={`border border-slate-300 px-2 py-1 text-left align-top ${cell.header ? 'bg-slate-100' : ''}`}>
                    {cell.text}
                  </Tag>
                )
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  ))
}
