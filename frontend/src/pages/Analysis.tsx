import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, Button, Card, Popconfirm, Select, Space, Spin, Table, Tag, message } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import { ApiError, api } from '../api/client'

/** 분석 화면: 품질 KPI(/app/kpi)·공급자 평가(/app/suppliers)·고객 평가(/app/customers)·SPC 관리도(/app/spc/:id). 계산은 서버(qms/kpi.py·spc.py) */

const n = (v: number | null | undefined, d = 1) => (v == null ? '—' : v.toLocaleString('ko-KR', { maximumFractionDigits: d }))

function Months({ value, onChange }: { value: number; onChange: (v: number) => void }) {
  return (
    <Select value={value} onChange={onChange} style={{ width: 120 }}
      options={[3, 6, 12, 24].map((m) => ({ value: m, label: `최근 ${m}개월` }))} />
  )
}

function useMonths(): [number, (v: number) => void] {
  const [sp, setSp] = useSearchParams()
  return [Number(sp.get('months')) || 6, (v) => setSp({ months: String(v) }, { replace: true })]
}

function Err({ e }: { e: unknown }) {
  return e ? <Alert type="error" showIcon title={e instanceof ApiError ? e.detail : '불러오지 못했습니다.'} style={{ marginBottom: 16 }} /> : null
}

interface KpiRow { month: string; shipped: number | null; claims: number; ppm: number | null; fpy: number | null; d3_on_time: number | null; otd: number | null; copq: number | null }
interface Pareto { defect_type: string; n: number; qty: number | null; share: number; cum: number }
interface Yield { process: string; n: number; input: number | null; good: number | null; defect: number | null; yield: number | null }
interface Cost { month: string; prevention: number; appraisal: number; internal_nc: number; internal: number; claim: number; freight: number; external: number; total: number; failure_share: number | null }
interface KpiData { months: number; show: { quality: boolean; yield: boolean }; rows: KpiRow[]; costs: Cost[]; pareto: Pareto[]; yields: Yield[] }

export function Kpi() {
  const [months, setMonths] = useMonths()
  const q = useQuery({ queryKey: ['kpi', months], queryFn: () => api<KpiData>(`/api/qms/kpi/?months=${months}`) })
  const d = q.data
  const cur = d?.rows[d.rows.length - 1]
  const cols: ColumnsType<KpiRow> = [
    { title: '월', dataIndex: 'month' },
    { title: '출하 수량', dataIndex: 'shipped', align: 'right', render: (v) => n(v, 0) },
    { title: '클레임', dataIndex: 'claims', align: 'right' },
    { title: '고객 PPM', dataIndex: 'ppm', align: 'right', render: (v) => n(v, 0) },
    { title: '직행률(%)', dataIndex: 'fpy', align: 'right', render: (v) => n(v) },
    { title: '8D 봉쇄 기한 준수(%)', dataIndex: 'd3_on_time', align: 'right', render: (v) => n(v) },
    { title: '납기 준수(OTD %)', dataIndex: 'otd', align: 'right', render: (v) => n(v) },
    { title: '실패비용(원)', dataIndex: 'copq', align: 'right', render: (v) => n(v, 0) },
  ]
  return (
    <>
      <h1 className="page-title">품질 KPI</h1>
      <Space style={{ marginBottom: 16 }} wrap>
        <Months value={months} onChange={setMonths} />
        <Link to="/suppliers"><Button>공급자 평가</Button></Link>
        <Link to="/customers"><Button>고객 평가</Button></Link>
      </Space>
      <Err e={q.error} />
      {q.isLoading && <Spin />}
      {d && !d.show.quality && !d.show.yield && <Alert type="info" showIcon title="소속 부서의 KPI가 없습니다." />}
      {d?.show.quality && (
        <>
          {cur && (
            <div className="hub-grid" style={{ marginBottom: 16 }}>
              {([['고객 PPM', n(cur.ppm, 0)], ['직행률 %', n(cur.fpy)], ['8D 봉쇄 기한 준수 %', n(cur.d3_on_time)], ['실패비용 원', n(cur.copq, 0)]] as const)
                .map(([t, v]) => <Card key={t} size="small" title={`${t} · ${cur.month}`}><span style={{ fontSize: 24 }}>{v}</span></Card>)}
            </div>
          )}
          <h2>월별 추이</h2>
          <Table rowKey="month" size="small" columns={cols} dataSource={d.rows} pagination={false} scroll={{ x: true }} />
          <h2>품질비용(COPQ) <small>예방·평가·실패, 내부 실패에 부적합 실패비용 포함 · 「품질비용(COPQ)」 탭에서 적음</small></h2>
          <Table rowKey="month" size="small" pagination={false} dataSource={d.costs} scroll={{ x: true }} columns={[
            { title: '월', dataIndex: 'month' },
            { title: '예방', dataIndex: 'prevention', align: 'right', render: (v) => n(v, 0) },
            { title: '평가', dataIndex: 'appraisal', align: 'right', render: (v) => n(v, 0) },
            { title: '내부 실패', dataIndex: 'internal', align: 'right', render: (v, r) => <span title={`부적합 ${n(r.internal_nc, 0)}원 포함`}>{n(v, 0)}</span> },
            { title: '클레임 보상', dataIndex: 'claim', align: 'right', render: (v) => n(v, 0) },
            { title: '특별 운송', dataIndex: 'freight', align: 'right', render: (v) => n(v, 0) },
            { title: '외부 실패 계', dataIndex: 'external', align: 'right', render: (v) => n(v, 0) },
            { title: '합계(원)', dataIndex: 'total', align: 'right', render: (v) => <b>{n(v, 0)}</b> },
            { title: '실패 비율(%)', dataIndex: 'failure_share', align: 'right', render: (v) => n(v) },
          ]} />
          <h2>부적합 유형 파레토 <small>기간 전체</small></h2>
          <Table rowKey="defect_type" size="small" pagination={false} dataSource={d.pareto} scroll={{ x: true }} columns={[
            { title: '부적합 유형', dataIndex: 'defect_type' },
            { title: '건수', dataIndex: 'n', align: 'right' },
            { title: '수량', dataIndex: 'qty', align: 'right', render: (v) => n(v, 0) },
            { title: '비율(%)', dataIndex: 'share', align: 'right', render: (v) => n(v) },
            { title: '누적(%)', dataIndex: 'cum', align: 'right', render: (v) => n(v) },
          ]} />
        </>
      )}
      {d?.show.yield && (
        <>
          <h2>공정별 수율 <small>작업 실적, 기간 전체</small></h2>
          <Table rowKey="process" size="small" pagination={false} dataSource={d.yields} scroll={{ x: true }} columns={[
            { title: '공정', dataIndex: 'process' },
            { title: '실적', dataIndex: 'n', align: 'right' },
            { title: '투입', dataIndex: 'input', align: 'right', render: (v) => n(v, 0) },
            { title: '양품', dataIndex: 'good', align: 'right', render: (v) => n(v, 0) },
            { title: '불량', dataIndex: 'defect', align: 'right', render: (v) => n(v, 0) },
            { title: '수율(%)', dataIndex: 'yield', align: 'right', render: (v) => n(v) },
          ]} />
        </>
      )}
    </>
  )
}

interface SupRow {
  name: string; lots: number; received: number | null; inspections: number; fail_rate: number | null; ppm: number | null; scars: number; scar_on_time: number | null
  otd: number | null; otd_n: number; po_late: number // 발주 납기 준수율·판정 줄 수·지금 납기 지난 미입고 줄
  audit_on: string | null; audit_open: number // 최근 공급자 심사 실시일·종결 안 된 심사의 CAPA 없는 중·경부적합
  partner: number | null; grade: string; status: string; suggested: string | null // 거래처 등급·상태, 성적으로 낸 제안 등급
}

export function Suppliers() {
  const [months, setMonths] = useMonths()
  const q = useQuery({ queryKey: ['suppliers', months], queryFn: () => api<{ rows: SupRow[]; can_grade: boolean }>(`/api/qms/suppliers/?months=${months}`) })
  const qc = useQueryClient()
  const apply = async (r: SupRow) => {
    try {
      await api(`/api/qms/suppliers/grade/`, { method: 'POST', body: JSON.stringify({ partner: r.partner, grade: r.suggested }) })
      message.success(`${r.name} 등급을 ${r.suggested}(으)로 반영했습니다.`)
      await qc.invalidateQueries({ queryKey: ['suppliers'] })
    } catch (e) {
      message.error(e instanceof ApiError ? e.detail : '등급을 반영하지 못했습니다.')
    }
  }
  return (
    <>
      <h1 className="page-title">공급자 평가</h1>
      <Space style={{ marginBottom: 16 }} wrap>
        <Months value={months} onChange={setMonths} />
        <Link to="/r/qms/scar"><Button>SCAR 목록</Button></Link>
        <Link to="/r/core/purchaseorder"><Button>발주 목록</Button></Link>
      </Space>
      <Err e={q.error} />
      <Table rowKey="name" size="small" loading={q.isLoading} pagination={false} dataSource={q.data?.rows} scroll={{ x: true }} columns={[
        { title: '공급자', dataIndex: 'name' },
        { title: '입고 LOT', dataIndex: 'lots', align: 'right' },
        { title: '입고 수량', dataIndex: 'received', align: 'right', render: (v) => n(v, 0) },
        { title: '수입검사', dataIndex: 'inspections', align: 'right' },
        { title: '불합격률(%)', dataIndex: 'fail_rate', align: 'right', render: (v) => n(v), sorter: (a, b) => (a.fail_rate ?? -1) - (b.fail_rate ?? -1) },
        { title: '부적합 PPM', dataIndex: 'ppm', align: 'right', render: (v) => n(v, 0) },
        { title: 'SCAR', dataIndex: 'scars', align: 'right' },
        { title: 'SCAR 회신 준수(%)', dataIndex: 'scar_on_time', align: 'right', render: (v) => n(v) },
        { title: '납기 준수(%)', dataIndex: 'otd', align: 'right', render: (v, r) => r.otd_n ? <span title={`판정 발주 줄 ${r.otd_n}개`}>{n(v)}</span> : '-',
          sorter: (a, b) => (a.otd ?? 101) - (b.otd ?? 101) },
        { title: '납기 지연 미입고', dataIndex: 'po_late', align: 'right', render: (v) => v ? <Tag color="red">{v}</Tag> : 0 },
        { title: '최근 공급자 심사', dataIndex: 'audit_on', align: 'center', render: (v, r) => <>{v || '-'}{r.audit_open > 0 && <Tag color="red" style={{ marginLeft: 6 }} title="종결 안 된 심사의 CAPA 없는 중·경부적합">미조치 {r.audit_open}</Tag>}</> },
        { title: '거래처 등급', dataIndex: 'grade', align: 'center', render: (v, r) => r.partner ? <>{v || '-'}{r.status && <Tag style={{ marginLeft: 6 }}>{r.status}</Tag>}</> : <Tag>거래처 미등록</Tag> },
        { title: '제안 등급', dataIndex: 'suggested', align: 'center', render: (v, r) => !v ? '-' : (
          <Space size={6}>
            {v}
            {q.data?.can_grade && r.partner && v !== r.grade && (
              <Popconfirm title={`${r.name} 등급을 ${v}(으)로 바꿀까요?`} okText="반영" cancelText="취소" onConfirm={() => apply(r)}>
                <Button size="small">등급 반영</Button>
              </Popconfirm>
            )}
          </Space>
        ) },
      ]} />
      <p style={{ marginTop: 8, color: 'var(--sapContent_LabelColor, #556b82)' }}>
        제안 등급: A 불합격률 1% 이하·PPM 100 이하·SCAR 회신 90% 이상·납기 준수 95% 이상, B 3%·500·80%·90%, C 10%·2000·-·80%, 그 밖은 D. 납기 준수 = 기간 안 납기인 발주 줄 중 납기일까지 다 받은 비율(납기 지난 미입고 줄은 지연). 공급자 심사는 심사 관리에서 구분 「공급자 심사(2자)」로 등록합니다(등급 제안에는 넣지 않음). 등급 C·D나 조건부 승인·거래 중지 공급자의 LOT은 수입검사 화면에 강화 검사 안내가 뜹니다.
      </p>
    </>
  )
}

interface CusRow {
  name: string; partner: number | null; shipments: number; shipped: number | null; otd: number | null; otd_n: number
  premium: number; claims: number; ppm: number | null; satisfaction: number | null; surveyed_on: string | null
}

export function Customers() {
  const [months, setMonths] = useMonths()
  const q = useQuery({ queryKey: ['customers', months], queryFn: () => api<{ rows: CusRow[] }>(`/api/qms/customers/?months=${months}`) })
  const warn = (bad: boolean, text: string) => (bad ? <Tag color="error">{text}</Tag> : text)
  return (
    <>
      <h1 className="page-title">고객 평가</h1>
      <Space style={{ marginBottom: 16 }} wrap>
        <Months value={months} onChange={setMonths} />
        <Link to="/r/qms/customersatisfaction/new"><Button type="primary">만족도 평가 등록</Button></Link>
        <Link to="/r/core/shipment"><Button>출하 목록</Button></Link>
      </Space>
      <Err e={q.error} />
      <Table rowKey="name" size="small" loading={q.isLoading} pagination={false} dataSource={q.data?.rows} scroll={{ x: true }} columns={[
        { title: '고객사', dataIndex: 'name', render: (v, r) => r.partner ? <Link to={`/r/core/partner/${r.partner}`}>{v}</Link> : <>{v} <Tag>거래처 미등록</Tag></> },
        { title: '출하', dataIndex: 'shipments', align: 'right' },
        { title: '출하 수량', dataIndex: 'shipped', align: 'right', render: (v) => n(v, 0) },
        { title: '납기 준수(OTD %)', dataIndex: 'otd', align: 'right', sorter: (a, b) => (a.otd ?? 101) - (b.otd ?? 101),
          render: (v, r) => v == null ? '—' : <>{warn(v < 95, n(v))} <span style={{ color: "var(--sapContent_LabelColor, #556b82)" }}>({r.otd_n}건)</span></> },
        { title: '특별 운송', dataIndex: 'premium', align: 'right', render: (v) => warn(v > 0, String(v)) },
        { title: '클레임', dataIndex: 'claims', align: 'right' },
        { title: '고객 PPM', dataIndex: 'ppm', align: 'right', render: (v) => n(v, 0) },
        { title: '최근 만족도', dataIndex: 'satisfaction', align: 'right',
          render: (v, r) => v == null ? '—' : <>{warn(v < 70, n(v))} <span style={{ color: "var(--sapContent_LabelColor, #556b82)" }}>{r.surveyed_on}</span></> },
      ]} />
      <p style={{ marginTop: 8, color: 'var(--sapContent_LabelColor, #556b82)' }}>
        납기 준수 = 출하일이 약속 납기(비우면 작업지시 납기) 이하인 출하 비율. 납기를 모르는 출하는 빼고 셉니다. 빨간 표시: OTD 95% 미만, 특별 운송 있음, 만족도 70점 미만.
      </p>
    </>
  )
}

interface SpcPoint { inspection: number; lot: string; lot_id: number; inspected_at: string | null; xbar: number; r: number | null; alarms: string[]; nc_url: string | null }
interface SpcData {
  title: string; lsl: number | null; usl: number | null; unit: string; special: string; error?: string
  kind?: string; n?: number; sigma?: number; cpk?: number | null; limits?: Record<string, number>; points?: SpcPoint[]
}

function Chart({ pts, lim }: { pts: SpcPoint[]; lim: Record<string, number> }) {
  const W = 1080, H = 260, P = 30
  const vals = [lim.lcl, lim.ucl, ...pts.map((p) => p.xbar)]
  const lo = Math.min(...vals), hi = Math.max(...vals), span = hi - lo || 1
  const y = (v: number) => P + ((hi - v) / span) * (H - 2 * P)
  const x = (i: number) => P + (i * (W - 2 * P)) / Math.max(pts.length - 1, 1)
  return (
    <svg viewBox={`0 0 ${W} ${H}`} style={{ width: '100%', maxWidth: W, display: 'block' }} role="img" aria-label="관리도">
      {(['ucl', 'cl', 'lcl'] as const).map((k) => (
        <g key={k}>
          <line x1={P} x2={W - P} y1={y(lim[k])} y2={y(lim[k])} stroke={k === 'cl' ? 'var(--ant-color-text-tertiary, #888)' : 'var(--ant-color-error, #d4380d)'} strokeDasharray={k === 'cl' ? '' : '4 3'} />
          <text x={W - P + 2} y={y(lim[k]) + 4} fontSize="11" fill="currentColor">{k.toUpperCase()}</text>
        </g>
      ))}
      <polyline fill="none" stroke="var(--ant-color-primary, #1677ff)" strokeWidth="1.5" points={pts.map((p, i) => `${x(i)},${y(p.xbar)}`).join(' ')} />
      {pts.map((p, i) => (
        <circle key={p.inspection} cx={x(i)} cy={y(p.xbar)} r={p.alarms.length ? 5 : 3} fill={p.alarms.length ? 'var(--ant-color-error, #d4380d)' : 'var(--ant-color-primary, #1677ff)'}>
          <title>{`${p.lot} · ${p.xbar}${p.alarms.length ? ' · ' + p.alarms.join(', ') : ''}`}</title>
        </circle>
      ))}
    </svg>
  )
}

export function Spc() {
  const { id = '' } = useParams()
  const q = useQuery({ queryKey: ['spc', id], queryFn: () => api<SpcData>(`/api/qms/spc/${id}/`) })
  const d = q.data
  const one = d?.n === 1
  return (
    <>
      <h1 className="page-title">{d?.title ?? 'SPC 관리도'}</h1>
      <Err e={q.error} />
      {q.isLoading && <Spin />}
      {d?.error && <Alert type="info" showIcon title={d.error} />}
      {d?.points && d.limits && (
        <>
          <Space wrap style={{ marginBottom: 12 }}>
            <Tag>{d.kind}</Tag>
            {d.special && <Tag color="red">특별특성 {d.special}</Tag>}
            <span>규격 {n(d.lsl, 4)} ~ {n(d.usl, 4)} {d.unit}</span>
            <span>σ {n(d.sigma, 4)}</span>
            <span>Cpk {n(d.cpk, 2)}</span>
            <span>UCL {n(d.limits.ucl, 4)} · CL {n(d.limits.cl, 4)} · LCL {n(d.limits.lcl, 4)}</span>
          </Space>
          <Card size="small" style={{ marginBottom: 16 }}><Chart pts={d.points} lim={d.limits} /></Card>
          <Table rowKey="inspection" size="small" pagination={false} dataSource={[...d.points].reverse()} scroll={{ x: true }} columns={[
            { title: '검사(LOT)', render: (_, p) => <Link to={`/inspections/${p.inspection}`}>{p.lot}</Link> },
            { title: '검사일', dataIndex: 'inspected_at', render: (v) => (v ? String(v).slice(0, 16).replace('T', ' ') : '—') },
            { title: one ? 'X' : 'X̄', dataIndex: 'xbar', align: 'right', render: (v) => n(v, 4) },
            { title: one ? 'MR' : 'R', dataIndex: 'r', align: 'right', render: (v) => n(v, 4) },
            { title: '경보', render: (_, p) => (p.alarms.length ? (
              <Space wrap>{p.alarms.map((a) => <Tag key={a} color="red">{a}</Tag>)}
                {p.nc_url && <Link to={p.nc_url.slice(4)}>부적합 등록</Link>}</Space>) : '') },
          ]} />
        </>
      )}
    </>
  )
}

interface StockLot { id: number; number: string; on_hand: number; on_hold: boolean; created_at: string }
interface StockRow { id: number; code: string; name: string; type: string; lots: number; on_hand: number; held: number; available: number; short: number; lot_rows: StockLot[] }

export function Inventory() {
  const q = useQuery({ queryKey: ['inventory'], queryFn: () => api<{ rows: StockRow[] }>('/api/core/inventory/') })
  return (
    <>
      <h1 className="page-title">재고 현황</h1>
      <Space style={{ marginBottom: 16 }} wrap>
        <Link to="/r/core/stockadjustment/new"><Button type="primary">재고 조정 등록</Button></Link>
        <Link to="/r/core/stockadjustment"><Button>재고 조정 목록</Button></Link>
        <Link to="/r/core/lot?tab=hold"><Button>보류 LOT</Button></Link>
      </Space>
      <Err e={q.error} />
      <Table rowKey="id" size="small" loading={q.isLoading} pagination={false} dataSource={q.data?.rows} scroll={{ x: true }}
        expandable={{ expandedRowRender: (r) => (
          <Table rowKey="id" size="small" pagination={false} dataSource={r.lot_rows} columns={[
            { title: 'LOT', dataIndex: 'number', render: (v, l) => <Link to={`/r/core/lot/${l.id}`}>{v}</Link> },
            { title: '잔량', dataIndex: 'on_hand', align: 'right', render: (v) => v < 0 ? <Tag color="error">{n(v, 3)}</Tag> : n(v, 3) },
            { title: '상태', dataIndex: 'on_hold', render: (v) => v ? <Tag color="warning">보류</Tag> : '' },
            { title: '입고·생성', dataIndex: 'created_at', render: (v) => v?.slice(0, 10) },
          ]} />
        ) }}
        columns={[
          { title: '품번', dataIndex: 'code' },
          { title: '품명', dataIndex: 'name' },
          { title: '구분', dataIndex: 'type' },
          { title: 'LOT', dataIndex: 'lots', align: 'right' },
          { title: '재고', dataIndex: 'on_hand', align: 'right', render: (v) => n(v, 3) },
          { title: '보류', dataIndex: 'held', align: 'right', render: (v) => v ? <Tag color="warning">{n(v, 3)}</Tag> : 0 },
          { title: '가용', dataIndex: 'available', align: 'right', render: (v) => <b>{n(v, 3)}</b> },
          { title: '재고 부족 LOT', dataIndex: 'short', align: 'right', render: (v) => v ? <Tag color="error" title="투입·출하가 LOT 수량보다 많음">{v}</Tag> : '' },
        ]} />
      <p style={{ marginTop: 8, color: 'var(--sapContent_LabelColor, #556b82)' }}>
        LOT 잔량 = LOT 수량 − 투입(계보) − 출하 + 재고 조정. 잔량 0인 LOT은 숨깁니다. 보류 LOT 잔량은 가용에서 뺍니다.
        재고 부족(빨간 표시)은 투입·출하가 LOT 수량보다 많다는 경고이며 막지는 않습니다. 실사 차이·폐기·반품은 「재고 조정」으로 맞춥니다.
      </p>
    </>
  )
}
