import { useQuery } from '@tanstack/react-query'
import { Alert, Card, Drawer, Empty, Segmented, Space, Spin, Table, Tag, Typography } from 'antd'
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
interface Detail {
  seq: number; process: string; item: { id: number; code: string; name: string }
  results: { id: number; wo: string; wo_id: number; lot: string; lot_id: number | null; input: number; good: number; defect: number
    operator: string; equipment: string; shift: string; started_at: string; ended_at: string | null }[]
  chars: (Char & { recent: { inspection_id: number; lot: string; lot_id: number; at: string; values: number[] }[] })[] | null
  inspections: { id: number; at: string; lot: string; lot_id: number; type: string; result: string; inspector: string; nc_id: number | null }[] | null
  ncs: { id: number; number: string; at: string; lot: string; lot_id: number; description: string; disposition: string }[] | null
}

// 상태는 색만으로 구분하지 않는다: 글자 라벨을 함께 둔다
const STATUS: Record<Status, { label: string; color: string }> = {
  alarm: { label: '경보', color: 'error' },
  watch: { label: '주의(Cpk 부족)', color: 'warning' },
  stable: { label: '안정', color: 'success' },
  nodata: { label: '데이터 부족', color: 'default' },
}
const n = (v: number | null | undefined, d = 3) => (v == null ? '—' : v.toLocaleString('ko-KR', { maximumFractionDigits: d }))

function Spark({ c, W = 140, H = 34 }: { c: Char; W?: number; H?: number }) {
  const P = 4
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

const at = (v: string | null) => (v ? v.slice(5, 16).replace('T', ' ') : '—')

/** 공정 카드 상세: 최근 실적·특성별 관리도와 측정값·검사·부적합. 15초마다 새로 고친다(qms/process_monitor.py step_detail) */
function StepDrawer({ itemId, step, onClose }: { itemId: number; step: Step; onClose: () => void }) {
  const q = useQuery({
    queryKey: ['process-step', itemId, step.seq], refetchInterval: 15_000,
    queryFn: () => api<Detail>(`/api/qms/process-monitor/${itemId}/${step.seq}/`),
  })
  const d = q.data
  return (
    <Drawer open onClose={onClose} size="large" title={`${step.seq} · ${step.process}${d ? ` — ${d.item.code} ${d.item.name}` : ''}`}>
      {q.isPending ? <Spin /> : q.isError ? <Alert type="error" showIcon title={q.error.message} /> : d && (
        <div style={{ display: 'grid', gap: 20 }}>
          <Typography.Text type="secondary">15초마다 새로 고칩니다. 진행 중 작업지시 합계: 투입 {n(step.input)} · 양품 {n(step.good)} · 불량률 {step.defect_rate == null ? '—' : `${n(step.defect_rate, 2)}%`}</Typography.Text>
          <section>
            <Typography.Title level={5}>최근 실적</Typography.Title>
            <Table size="small" rowKey="id" pagination={false} scroll={{ x: true }} dataSource={d.results} locale={{ emptyText: '아직 실적이 없습니다.' }}
              columns={[
                { title: '시작', dataIndex: 'started_at', render: at },
                { title: '종료', dataIndex: 'ended_at', render: at },
                { title: '작업지시', dataIndex: 'wo', render: (v: string, r) => <Link to={`/r/core/workorder/${r.wo_id}`}>{v}</Link> },
                { title: 'LOT', dataIndex: 'lot', render: (v: string, r) => (r.lot_id ? <Link to={`/r/core/lot/${r.lot_id}`}>{v}</Link> : '—') },
                { title: '투입', dataIndex: 'input', align: 'right', render: (v: number) => n(v) },
                { title: '양품', dataIndex: 'good', align: 'right', render: (v: number) => n(v) },
                { title: '불량', dataIndex: 'defect', align: 'right', render: (v: number) => (v ? <Typography.Text type="danger">{n(v)}</Typography.Text> : 0) },
                { title: '작업자', dataIndex: 'operator' },
                { title: '설비', dataIndex: 'equipment' },
                { title: '근무조', dataIndex: 'shift' },
              ]} />
          </section>
          {d.chars && (
            <section>
              <Typography.Title level={5}>검사 특성</Typography.Title>
              {d.chars.length === 0 && <Typography.Text type="secondary">이 공정에 연결된 검사 특성이 없습니다. 관리계획서 줄의 공정을 정하면 여기에 붙습니다.</Typography.Text>}
              {d.chars.map((c) => (
                <Card key={c.id} size="small" style={{ marginBottom: 12 }}
                  title={<Space><Tag color={STATUS[c.status].color}>{STATUS[c.status].label}</Tag><Link to={`/spc/${c.id}`}>{c.name}</Link>{c.special && <Tag color="red">{c.special}</Tag>}</Space>}
                  extra={<Typography.Text type="secondary">규격 {n(c.lsl, 4)} ~ {n(c.usl, 4)}{c.unit && ` ${c.unit}`} · Cpk {n(c.cpk, 2)}</Typography.Text>}>
                  <Spark c={c} W={560} H={110} />
                  {c.alarms.length > 0 && <div><Typography.Text type="danger">{c.alarms.join(', ')}</Typography.Text></div>}
                  {c.status === 'nodata' && <Typography.Text type="secondary">{c.message}</Typography.Text>}
                  <Table size="small" rowKey="inspection_id" pagination={false} style={{ marginTop: 8 }} dataSource={c.recent} locale={{ emptyText: '측정값 없음' }}
                    columns={[
                      { title: '검사 일시', dataIndex: 'at', render: (v: string, r) => <Link to={`/inspections/${r.inspection_id}`}>{at(v)}</Link> },
                      { title: 'LOT', dataIndex: 'lot', render: (v: string, r) => <Link to={`/r/core/lot/${r.lot_id}`}>{v}</Link> },
                      { title: '측정값', dataIndex: 'values', render: (v: number[]) => v.map((x, k) => {
                        const out = (c.lsl != null && x < c.lsl) || (c.usl != null && x > c.usl)
                        return <Tag key={k} color={out ? 'error' : undefined}>{n(x, 4)}{out && ' 규격 밖'}</Tag>
                      }) },
                    ]} />
                </Card>
              ))}
            </section>
          )}
          {d.inspections && (
            <section>
              <Typography.Title level={5}>이 공정을 거친 LOT의 검사</Typography.Title>
              <Table size="small" rowKey="id" pagination={false} dataSource={d.inspections} locale={{ emptyText: '검사 기록이 없습니다.' }}
                columns={[
                  { title: '일시', dataIndex: 'at', render: (v: string, r) => <Link to={`/inspections/${r.id}`}>{at(v)}</Link> },
                  { title: '구분', dataIndex: 'type' },
                  { title: 'LOT', dataIndex: 'lot', render: (v: string, r) => <Link to={`/r/core/lot/${r.lot_id}`}>{v}</Link> },
                  { title: '판정', dataIndex: 'result', render: (v: string, r) => <><Tag color={v === '합격' ? 'success' : v === '불합격' ? 'error' : undefined}>{v}</Tag>{r.nc_id && <Link to={`/r/core/nonconformance/${r.nc_id}`}>부적합</Link>}</> },
                  { title: '검사원', dataIndex: 'inspector' },
                ]} />
            </section>
          )}
          {d.ncs && (
            <section>
              <Typography.Title level={5}>부적합 (이 공정 발견 또는 이 공정을 거친 LOT)</Typography.Title>
              <Table size="small" rowKey="id" pagination={false} dataSource={d.ncs} locale={{ emptyText: '부적합이 없습니다.' }}
                columns={[
                  { title: '번호', dataIndex: 'number', render: (v: string, r) => <Link to={`/r/core/nonconformance/${r.id}`}>{v}</Link> },
                  { title: '발견', dataIndex: 'at', render: at },
                  { title: 'LOT', dataIndex: 'lot', render: (v: string, r) => <Link to={`/r/core/lot/${r.lot_id}`}>{v}</Link> },
                  { title: '내용', dataIndex: 'description' },
                  { title: '처분', dataIndex: 'disposition', render: (v: string) => <Tag color={v === '처분 전' ? 'warning' : undefined}>{v}</Tag> },
                ]} />
            </section>
          )}
        </div>
      )}
    </Drawer>
  )
}

function StepCard({ s, onOpen }: { s: Step; onOpen: () => void }) {
  const w = worst(s.chars)
  const edge = w === 'alarm' ? 'var(--ant-color-error, #d4380d)' : w === 'watch' ? 'var(--ant-color-warning, #faad14)' : 'var(--ant-color-border, #d9d9d9)'
  return (
    <Card size="small" data-step={s.process} hoverable onClick={(e) => { if (!(e.target as HTMLElement).closest('a')) onOpen() }}
      style={{ borderTop: `3px solid ${edge}`, cursor: 'pointer' }}
      title={<span>{s.seq} · {s.process}</span>} extra={<Typography.Link onClick={onOpen}>상세 보기</Typography.Link>}>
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
  const [open, setOpen] = useState<{ itemId: number; step: Step } | null>(null)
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
        진행 중 작업지시 품목을 공정 순서대로 봅니다. 검사 특성은 관리계획서에서 정한 공정 아래에 붙고, 최근 5점 안에 경보가 있으면 「경보」, Cpk가 1.33보다 낮으면 「주의」입니다. 1분마다 새로 고칩니다. 공정 카드를 누르면 그 공정의 최근 실적·측정값·검사·부적합을 자세히 봅니다.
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
            {i.steps.map((s) => <StepCard key={s.seq} s={s} onOpen={() => setOpen({ itemId: i.id, step: s })} />)}
          </div>
          {i.other_chars.length > 0 && (
            <Card size="small" title="공정 미지정 검사 특성(수입·출하검사 또는 관리계획서 공정 없음)">
              {i.other_chars.map((c) => <CharRow key={c.id} c={c} />)}
            </Card>
          )}
        </section>
      ))}
      {open && <StepDrawer itemId={open.itemId} step={open.step} onClose={() => setOpen(null)} />}
    </div>
  )
}
