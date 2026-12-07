import { useQuery } from '@tanstack/react-query'
import { Alert, Card, Empty, Segmented, Space, Spin, Tag, Typography } from 'antd'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../api/client'

/** 공정 현황(/app/process-monitor): 진행 중 작업지시 품목의 공정 순서별 실적과 공정 검사 특성의 SPC 상태. 계산은 서버(qms/process_monitor.py) */

type Status = 'alarm' | 'watch' | 'stable' | 'nodata'
interface Char {
  id: number; name: string; type: string; special: string; unit: string; lsl: number | null; usl: number | null
  status: Status; cpk: number | null; last: number | null; alarms: string[]; message?: string
  points: { v: number; alarm: boolean }[]; limits: { ucl: number; cl: number; lcl: number } | null
}
interface Step {
  seq: number; process: string; input: number; good: number; defect: number; defect_rate: number | null; chars: Char[]
  last: { lot: string; lot_id: number | null; at: string; operator: string } | null
}
interface Order { id: number; number: string; planned_qty: number; progress: number | null; due_date: string | null }
interface Item { id: number; code: string; name: string; steps: Step[]; other_chars: Char[]; orders: Order[] }

// 상태는 색만으로 구분하지 않는다: 글자 라벨을 함께 둔다
const STATUS: Record<Status, { label: string; color: string }> = {
  alarm: { label: '경보', color: 'error' },
  watch: { label: '주의(Cpk 부족)', color: 'warning' },
  stable: { label: '안정', color: 'success' },
  nodata: { label: '데이터 부족', color: 'default' },
}
const n = (v: number | null | undefined, d = 3) => (v == null ? '—' : v.toLocaleString('ko-KR', { maximumFractionDigits: d }))

function Spark({ c }: { c: Char }) {
  const W = 140, H = 34, P = 4
  if (!c.limits || c.points.length < 2) return <span style={{ width: W, display: 'inline-block' }} />
  const vals = [c.limits.lcl, c.limits.ucl, ...c.points.map((p) => p.v)]
  const lo = Math.min(...vals), hi = Math.max(...vals), span = hi - lo || 1
  const y = (v: number) => P + ((hi - v) / span) * (H - 2 * P)
  const x = (i: number) => P + (i * (W - 2 * P)) / (c.points.length - 1)
  return (
    <svg width={W} height={H} viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`${c.name} 관리도 추세`} style={{ flex: 'none' }}>
      {(['ucl', 'lcl'] as const).map((k) => (
        <line key={k} x1={P} x2={W - P} y1={y(c.limits![k])} y2={y(c.limits![k])} stroke="var(--ant-color-error, #d4380d)" strokeOpacity={0.5} strokeDasharray="3 3" />
      ))}
      <line x1={P} x2={W - P} y1={y(c.limits.cl)} y2={y(c.limits.cl)} stroke="var(--ant-color-text-quaternary, #bbb)" />
      <polyline fill="none" stroke="var(--ant-color-primary, #1677ff)" strokeWidth={1.5} points={c.points.map((p, i) => `${x(i)},${y(p.v)}`).join(' ')} />
      {c.points.map((p, i) => p.alarm && <circle key={i} cx={x(i)} cy={y(p.v)} r={3} fill="var(--ant-color-error, #d4380d)"><title>{`경보 ${n(p.v, 4)}`}</title></circle>)}
    </svg>
  )
}

function CharRow({ c }: { c: Char }) {
  const s = STATUS[c.status]
  return (
    <div data-char={c.name} style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '6px 0', borderTop: '1px solid var(--ant-color-split, #f0f0f0)', flexWrap: 'wrap' }}>
      <Tag color={s.color} style={{ marginInlineEnd: 0 }}>{s.label}</Tag>
      <Link to={`/spc/${c.id}`} style={{ minWidth: 72 }} title="SPC 관리도 열기">{c.name}</Link>
      {c.special && <Tag color="red" style={{ marginInlineEnd: 0 }}>{c.special}</Tag>}
      <Spark c={c} />
      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
        {c.status === 'nodata' ? (c.message ?? '측정값 없음') : `최근 ${n(c.last, 4)}${c.unit ? ' ' + c.unit : ''} · Cpk ${n(c.cpk, 2)}`}
      </Typography.Text>
      {c.alarms.length > 0 && <Typography.Text type="danger" style={{ fontSize: 12, width: '100%' }}>{c.alarms.join(', ')}</Typography.Text>}
    </div>
  )
}

function worst(chars: Char[]): Status | null {
  for (const s of ['alarm', 'watch', 'stable', 'nodata'] as Status[]) if (chars.some((c) => c.status === s)) return s
  return null
}

function StepCard({ s }: { s: Step }) {
  const w = worst(s.chars)
  const edge = w === 'alarm' ? 'var(--ant-color-error, #d4380d)' : w === 'watch' ? 'var(--ant-color-warning, #faad14)' : 'var(--ant-color-border, #d9d9d9)'
  return (
    <Card size="small" data-step={s.process} style={{ borderTop: `3px solid ${edge}` }}
      title={<span>{s.seq} · {s.process}</span>}>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 4, textAlign: 'center', marginBottom: 6 }}>
        <div><div style={{ fontSize: 12, opacity: 0.7 }}>투입</div><b>{n(s.input)}</b></div>
        <div><div style={{ fontSize: 12, opacity: 0.7 }}>양품</div><b>{n(s.good)}</b></div>
        <div><div style={{ fontSize: 12, opacity: 0.7 }}>불량률</div><b>{s.defect_rate == null ? '—' : `${n(s.defect_rate, 2)}%`}</b></div>
      </div>
      <div style={{ fontSize: 12, opacity: 0.8, marginBottom: 4 }}>
        {s.last ? <>최근 실적 {s.last.lot_id ? <Link to={`/r/core/lot/${s.last.lot_id}`}>{s.last.lot}</Link> : '—'} · {s.last.at.slice(5, 16).replace('T', ' ')}{s.last.operator && ` · ${s.last.operator}`}</> : '아직 실적 없음'}
      </div>
      {s.chars.length ? s.chars.map((c) => <CharRow key={c.id} c={c} />)
        : <Typography.Text type="secondary" style={{ fontSize: 12 }}>이 공정에 연결된 검사 특성 없음</Typography.Text>}
    </Card>
  )
}

export default function ProcessMonitor() {
  const [only, setOnly] = useState<'all' | 'issue'>('all')
  const q = useQuery({ queryKey: ['process-monitor'], queryFn: () => api<{ items: Item[] }>('/api/qms/process-monitor/'), refetchInterval: 60_000 })
  if (q.isPending) return <Spin />
  if (q.isError) return <Alert type="error" title={q.error.message} showIcon />
  const all = q.data.items.flatMap((i) => [...i.steps.flatMap((s) => s.chars), ...i.other_chars])
  const count = (st: Status) => all.filter((c) => c.status === st).length
  const issue = (i: Item) => [...i.steps.flatMap((s) => s.chars), ...i.other_chars].some((c) => c.status === 'alarm' || c.status === 'watch')
  const items = q.data.items.filter((i) => only === 'all' || issue(i))
  return (
    <div style={{ display: 'grid', gap: 16 }}>
      <Typography.Title level={3} style={{ margin: 0 }}>공정 현황</Typography.Title>
      <Typography.Text type="secondary">
        진행 중 작업지시 품목을 공정 순서대로 봅니다. 검사 특성은 관리계획서에서 정한 공정 아래에 붙고, 최근 5점 안에 경보가 있으면 「경보」, Cpk가 1.33보다 낮으면 「주의」입니다. 1분마다 새로 고칩니다.
      </Typography.Text>
      <Space wrap>
        {(['alarm', 'watch', 'stable', 'nodata'] as Status[]).map((st) => (
          <Tag key={st} color={STATUS[st].color} style={{ fontSize: 14, padding: '4px 10px' }}>{STATUS[st].label} {count(st)}</Tag>
        ))}
        <Segmented value={only} onChange={(v) => setOnly(v as 'all' | 'issue')} options={[{ value: 'all', label: '모두' }, { value: 'issue', label: '경보·주의 품목만' }]} />
      </Space>
      {items.length === 0 && <Empty description={q.data.items.length ? '경보·주의인 품목이 없습니다.' : '진행 중인 작업지시가 없습니다. 작업지시 상태가 「진행」이면 여기에 보입니다.'} />}
      {items.map((i) => (
        <section key={i.id} data-item={i.code} style={{ display: 'grid', gap: 8 }}>
          <Space wrap align="baseline">
            <Typography.Title level={4} style={{ margin: 0 }}>{i.code} {i.name}</Typography.Title>
            {i.orders.map((o) => (
              <Link key={o.id} to={`/r/core/workorder/${o.id}`}>
                <Tag>{o.number} · {o.progress == null ? '—' : `${n(o.progress, 0)}%`}{o.due_date && ` · 납기 ${o.due_date}`}</Tag>
              </Link>
            ))}
          </Space>
          {i.steps.length === 0 && <Alert type="info" showIcon title="이 품목에 공정 순서(라우팅)가 없습니다. 품목 화면에서 공정 순서를 정하면 공정별로 보입니다." />}
          <div style={{ display: 'grid', gap: 12, gridTemplateColumns: 'repeat(auto-fill, minmax(min(300px, 100%), 1fr))' }}>
            {i.steps.map((s) => <StepCard key={s.seq} s={s} />)}
          </div>
          {i.other_chars.length > 0 && (
            <Card size="small" title="공정 미지정 검사 특성(수입·출하검사 또는 관리계획서 공정 없음)">
              {i.other_chars.map((c) => <CharRow key={c.id} c={c} />)}
            </Card>
          )}
        </section>
      ))}
    </div>
  )
}
