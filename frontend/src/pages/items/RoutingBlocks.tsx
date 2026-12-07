import { Button, Input, Select, Space, Tag, Typography } from 'antd'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import type { ItemDetail } from '../../api/master'
import type { GridRow } from '../../components/EditGrid'

/** 라우팅 블록 보기: 공정 블록을 끌어 순서를 바꾸고(10·20·30으로 다시 매김) 설비·표준시간을 붙인다. 표와 같은 줄을 고치므로 저장은 화면 아래 저장 띠가 한다 */
const filled = (r: GridRow) => !r.delete && [r.seq, r.process, r.equipment, r.std_minutes].some((v) => v != null && String(v).trim() !== '')

export default function RoutingBlocks({ d, rows, onChange, readOnly, errors, canDelete }: {
  d: ItemDetail; rows: GridRow[]; onChange: (rows: GridRow[]) => void; readOnly: boolean; errors: Record<string, string[]>; canDelete: boolean
}) {
  const [drag, setDrag] = useState<number | null>(null)
  const shown = rows.map((r, i) => ({ r, i })).filter(({ r }) => filled(r))
  const set = (i: number, key: string, v: string | number | null) => onChange(rows.map((r, j) => (j === i ? { ...r, [key]: v } : r)))
  // 보이는 블록 순서대로 10, 20, 30… 을 다시 매긴다. 지운 줄은 뒤에 그대로 둔다
  const renumber = (order: GridRow[]) => onChange([...order.map((r, k) => ({ ...r, seq: (k + 1) * 10 })), ...rows.filter((r) => !filled(r) && r.delete)])
  const move = (from: number, to: number) => {
    const order = shown.map((s) => s.r)
    const [x] = order.splice(from, 1)
    order.splice(to, 0, x)
    renumber(order)
  }
  const remove = (i: number) => onChange(rows[i].id === null ? rows.filter((_, j) => j !== i) : rows.map((r, j) => (j === i ? { ...r, delete: true } : r)))
  const add = () => {
    const max = Math.max(0, ...shown.map(({ r }) => Number(r.seq) || 0))
    onChange([...rows.filter((r) => filled(r) || r.delete), { _key: `n${Date.now()}`, id: null, seq: max + 10, process: null }])
  }
  const err = (i: number) => Object.entries(errors).filter(([k]) => k.startsWith(`routing.${i}.`)).flatMap(([, v]) => v)

  return (
    <div data-blocks style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'stretch', gap: 8, marginBottom: 8 }}>
      {shown.map(({ r, i }, k) => {
        const checks = d.checks[String(r.process)] ?? []
        const eqs = d.equipment_options.filter((e) => e.process == null || e.process === r.process || e.value === r.equipment)
        const bad = err(i)
        return (
          <div key={r._key} style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <div data-block draggable={!readOnly} aria-label={`공정 블록 ${r.seq ?? ''}`}
              onDragStart={(e) => { setDrag(k); e.dataTransfer.effectAllowed = 'move' }}
              onDragOver={(e) => { if (drag !== null) e.preventDefault() }}
              onDrop={(e) => { e.preventDefault(); if (drag !== null && drag !== k) move(drag, k); setDrag(null) }}
              onDragEnd={() => setDrag(null)}
              style={{ width: 230, padding: 10, borderRadius: 8, background: 'var(--ant-color-bg-container, #fff)', opacity: drag === k ? 0.5 : 1,
                border: `1px solid ${bad.length ? 'var(--ant-color-error, #ff4d4f)' : 'var(--ant-color-border, #d9d9d9)'}`, cursor: readOnly ? 'default' : 'grab' }}>
              <Space style={{ width: '100%', justifyContent: 'space-between', marginBottom: 6 }}>
                <Typography.Text strong>{!readOnly && <span aria-hidden style={{ marginRight: 6, opacity: 0.5 }}>⋮⋮</span>}{r.seq ?? ''}</Typography.Text>
                {!readOnly && (canDelete || r.id === null) && <Button size="small" type="text" danger aria-label={`${r.seq} 블록 빼기`} onClick={() => remove(i)}>빼기</Button>}
              </Space>
              <Space orientation="vertical" size={6} style={{ width: '100%' }}>
                <Select aria-label="공정" size="small" style={{ width: '100%' }} placeholder="공정" disabled={readOnly} showSearch={{ optionFilterProp: 'label' }}
                  options={d.process_options} value={r.process ?? undefined} onChange={(v) => set(i, 'process', v as number)} />
                <Select aria-label="설비" size="small" style={{ width: '100%' }} placeholder="설비 (선택)" disabled={readOnly} allowClear showSearch={{ optionFilterProp: 'label' }}
                  options={eqs} value={r.equipment ?? undefined} onChange={(v) => set(i, 'equipment', (v as number | undefined) ?? null)} />
                <Input aria-label="표준시간" size="small" placeholder="표준시간" suffix="분" readOnly={readOnly}
                  value={r.std_minutes == null ? '' : String(r.std_minutes)} onChange={(e) => set(i, 'std_minutes', e.target.value)} />
                <div>
                  {checks.length ? checks.map((c) => (
                    <Link key={`${c.plan}-${c.characteristic}`} to={`/plans/${c.plan}`}><Tag color={c.special ? 'red' : undefined} style={{ marginBottom: 4 }}>{c.characteristic}</Tag></Link>
                  )) : <Typography.Text type="secondary" style={{ fontSize: 12 }}>관리계획서 검사 항목 없음</Typography.Text>}
                </div>
                {bad.map((m) => <Typography.Text key={m} type="danger" style={{ fontSize: 12 }}>{m}</Typography.Text>)}
              </Space>
            </div>
            {k < shown.length - 1 && <span aria-hidden style={{ opacity: 0.5 }}>→</span>}
          </div>
        )
      })}
      {!readOnly && <Button style={{ alignSelf: 'center' }} onClick={add}>+ 공정</Button>}
      {readOnly && !shown.length && <Typography.Text type="secondary">라우팅이 없습니다.</Typography.Text>}
    </div>
  )
}
