import { Alert, AutoComplete, Button, Form, Input, Modal, Segmented, Select, Space, Switch, Table, Tag, type InputRef } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { ApiError } from '../../api/client'
import { fetchGuide, fetchQueue, fetchStock, lookupLot, receiveLot, type HeldLot, type LotResult, type Opt, type QueueRow, type StockLot } from '../../api/inspect'
import DataList from '../../components/DataList'
import { useLotOptions } from '../../components/lotOptions'

const TABS = [
  { key: 'INCOMING', label: '수입' },
  { key: 'PROCESS', label: '공정' },
  { key: 'OUTGOING', label: '출하' },
]

const COLUMNS: ColumnsType<QueueRow> = [
  { title: 'LOT', dataIndex: 'number' },
  { title: '품번', dataIndex: 'item_code' },
  { title: '품명', dataIndex: 'item_name' },
  { title: '공급자', dataIndex: 'supplier' },
  { title: '수량', dataIndex: 'qty', align: 'right' },
  { title: '생성일', dataIndex: 'created_at', render: (v: string) => v.slice(0, 10) },
]

const exportHref = (tab: string, q: string) => `/api/qms/inspect/queue/?tab=${tab}&q=${encodeURIComponent(q)}`

// 검사 대기까지 오는 길: 기준 승인 → LOT 생김 → 대기. 구분마다 LOT이 생기는 곳이 다르다.
const SOURCE: Record<string, ReactNode> = {
  INCOMING: <>공급사 자재가 오면 위 칸에 새 LOT 번호를 치고 Enter → 「입고 등록」 (발주는 <Link to="/r/core/purchaseorder">구매 발주</Link>)</>,
  PROCESS: <>반제품 LOT이 생기면(<Link to="/r/core/workorder">작업지시</Link> 실적) 공정검사 대기에 옵니다</>,
  OUTGOING: <>완제품 LOT이 생기면(작업지시 실적) 출하검사 대기에 옵니다</>,
}

function Guide({ tab }: { tab: string }) {
  const q = useQuery({ queryKey: ['inspect-guide'], queryFn: fetchGuide })
  const g = q.data?.tabs[tab]
  if (!g) return null
  return (
    <>
      <div className="inspect-guide" aria-label="검사 대기까지 오는 길">
        <div>① 검사기준 승인<br /><b>{g.spec_items}</b> 품목{g.draft_specs > 0 && <> · 초안 {g.draft_specs}건</>}<br /><Link to="/specs">검사기준 보기</Link></div>
        <div>② LOT 들어오기<br />{SOURCE[tab]}</div>
        <div>③ 검사 대기<br /><b>{g.waiting}</b> 건 · 아래 목록에서 골라 검사</div>
      </div>
      {g.no_spec_lots > 0 && (
        <Alert style={{ marginBottom: 12 }} type="warning" showIcon
          title={`승인된 검사기준이 없어 대기에 못 오는 LOT ${g.no_spec_lots}건`}
          description={<>기준을 만들고 승인하면 대기에 뜹니다: {g.no_spec_items.map((i) => <Link key={i.id} to={`/items/${i.id}`} style={{ marginRight: 8 }}>{i.code} {i.name}</Link>)}</>} />
      )}
    </>
  )
}

const STATE: Record<string, [string, string]> = {
  wait: ['blue', '대기'], nospec: ['orange', '기준 없음'], open: ['gold', '판정 전'], ng: ['red', '불합격'], done: ['green', '합격'],
}

const HELD = '보류'

/** 보류 LOT: 정상 검사 대기가 아니라 따로 본다. 사유는 그 LOT을 보류시킨 부적합. */
function HeldLots({ rows, onFind }: { rows: HeldLot[]; onFind: (number: string) => void }) {
  return (
    <Table<HeldLot> size="small" rowKey="id" dataSource={rows} pagination={{ pageSize: 10, hideOnSinglePage: true }}
      locale={{ emptyText: '보류된 재고 LOT이 없습니다.' }}
      onRow={(x) => ({ onClick: () => onFind(x.number), style: { cursor: 'pointer' } })}
      columns={[
        { title: 'LOT', dataIndex: 'number' },
        { title: '품목', render: (_, x) => `${x.item_code} ${x.item_name}` },
        { title: '공정', dataIndex: 'stage' },
        { title: '잔량', dataIndex: 'on_hand', align: 'right' },
        { title: '보류 사유', render: (_, x) => x.holds.map((h) => (
          <div key={h.nc_id}>
            <Link to={`/r/core/nonconformance/${h.nc_id}`} onClick={(e) => e.stopPropagation()}>{h.nc_number}</Link> {h.reason}
            <span className="palette-sub"> · {h.created_at.slice(0, 10)}</span>
          </div>)) },
      ]} />
  )
}

/** 재고 LOT 검사 현황: 번호를 몰라도 재고에서 골라 검사한다. 공정별로 나눠 보고, 할 일(대기·기준 없음)이 먼저. 보류 LOT은 따로. */
function StockLots({ onFind }: { onFind: (number: string) => void }) {
  const nav = useNavigate()
  const [q, setQ] = useState('')
  const [todo, setTodo] = useState(true)
  const [stage, setStage] = useState('')
  const r = useQuery({ queryKey: ['inspect-stock', q], queryFn: () => fetchStock(q) })
  const all = r.data?.rows ?? []
  const held = r.data?.held ?? []
  const rows = all.filter((x) => (!todo || x.todo) && (!stage || x.stage === stage))
  const count = (s: string) => all.filter((x) => (!todo || x.todo) && x.stage === s).length
  const wait = (x: StockLot) => x.checks.find((c) => c.state === 'wait')
  const open = (x: StockLot) => {
    const w = wait(x)
    if (w) nav(`/inspect/${x.id}/${w.spec_id}`)
    else onFind(x.number)
  }
  return (
    <>
      <Space wrap style={{ marginBottom: 8 }}>
        <Input.Search allowClear placeholder="LOT·품번·품명·공급자" onSearch={(v) => setQ(v.trim())} style={{ width: 260 }} />
        <span><Switch size="small" checked={todo} onChange={setTodo} aria-label="검사할 LOT만" /> 검사할 LOT만</span>
        <span className="palette-sub">재고 {r.data?.count ?? 0}건 · 새로 들어온 자재는 위 칸에 새 LOT 번호를 치고 Enter → 입고 등록</span>
      </Space>
      <Segmented style={{ marginBottom: 8, display: 'flex', width: 'fit-content', maxWidth: '100%', overflowX: 'auto' }} value={stage} onChange={(v) => setStage(String(v))}
        options={[{ value: '', label: `전체 ${all.filter((x) => !todo || x.todo).length}` },
          ...(r.data?.stages ?? []).map((s) => ({ value: s, label: `${s} ${count(s)}` })),
          { value: HELD, label: <span style={{ color: held.length ? 'var(--app-negative)' : undefined }}>{HELD} {held.length}</span> }]} />
      {stage === HELD ? <HeldLots rows={held} onFind={onFind} /> : <Table<StockLot> size="small" rowKey="id" loading={r.isLoading} dataSource={rows} pagination={{ pageSize: 10, hideOnSinglePage: true }}
        locale={{ emptyText: todo ? '검사할 재고 LOT이 없습니다.' : '재고 LOT이 없습니다.' }}
        onRow={(x) => ({ onClick: () => open(x), style: { cursor: 'pointer' } })}
        columns={[
          { title: 'LOT', dataIndex: 'number' },
          { title: '품목', render: (_, x) => `${x.item_code} ${x.item_name}` },
          { title: '공정', dataIndex: 'stage' },
          { title: '출처', render: (_, x) => (x.work_order ? '생산' : x.supplier || '구매') },
          { title: '잔량', dataIndex: 'on_hand', align: 'right' },
          { title: '검사', render: (_, x) => x.checks.map((c) => <Tag key={c.type} color={STATE[c.state][0]}>{c.type_display} {STATE[c.state][1]}</Tag>) },
          { title: '단계', dataIndex: 'next' },
          { title: '', width: 110, render: (_, x) => (wait(x)
            ? <Button size="small" type="primary" onClick={(e) => { e.stopPropagation(); open(x) }}>검사하기</Button>
            : x.checks.some((c) => c.state === 'nospec')
              ? <Link to={`/items/${x.item_id}`} onClick={(e) => e.stopPropagation()}>기준 만들기</Link>
              : null) },
        ]} />}
    </>
  )
}

interface Receive {
  number: string
  items: Opt[]
  suppliers: string[]
}

function ReceiveModal({ init, onClose, onDone }: { init: Receive | null; onClose: () => void; onDone: (r: LotResult) => void }) {
  const [err, setErr] = useState('')
  const [saving, setSaving] = useState(false)
  const [form] = Form.useForm()
  useEffect(() => {
    setErr('')
    setSaving(false)
  }, [init])

  const submit = async (v: { number?: string; supplier_lot?: string; item: number; qty: string; supplier?: string }) => {
    setErr('')
    setSaving(true)
    try {
      onDone(await receiveLot({ number: (v.number ?? '').trim(), supplier_lot: (v.supplier_lot ?? '').trim(), item: v.item,
        qty: v.qty.trim(), supplier: (v.supplier ?? '').trim() }))
    } catch (e) {
      setErr(e instanceof ApiError ? e.detail : '입고 등록에 실패했습니다.')
    } finally {
      setSaving(false)
    }
  }

  return (
    <Modal open={init !== null} onCancel={onClose} closable={!saving} maskClosable={!saving} keyboard={!saving} title="입고 등록" footer={null} destroyOnHidden>
      <Form key={init?.number} form={form} layout="vertical" initialValues={{ number: '', supplier_lot: init?.number, qty: '', supplier: '' }} onFinish={submit}>
        <Form.Item label="공급자 LOT" name="supplier_lot" extra="찍은 라벨 번호입니다. 공급자 LOT이 아니면 지우세요.">
          <Input />
        </Form.Item>
        <Form.Item label="LOT 번호" name="number" extra="우리 LOT 번호. 비우면 채번 규칙대로 자동으로 매깁니다.">
          <Input placeholder="자동" />
        </Form.Item>
        <Form.Item label="품목" name="item" rules={[{ required: true, message: '품목을 고르세요.' }]}>
          <Select
            showSearch
            optionFilterProp="label"
            options={init?.items ?? []}
            placeholder="품목 검색"
            notFoundContent="승인된 검사기준이 있는 품목이 없습니다"
          />
        </Form.Item>
        <Form.Item label="입고수량" name="qty" rules={[{ required: true, whitespace: true, message: '입고수량을 입력하세요.' }]}>
          <Input inputMode="decimal" />
        </Form.Item>
        <Form.Item label="공급자" name="supplier">
          <AutoComplete options={(init?.suppliers ?? []).map((s) => ({ value: s }))} filterOption />
        </Form.Item>
        {err && <Alert style={{ marginBottom: 12 }} type="error" message={err} />}
        <Space>
          <Button type="primary" htmlType="submit" loading={saving}>
            저장
          </Button>
          <Button onClick={onClose} disabled={saving}>취소</Button>
        </Space>
      </Form>
    </Modal>
  )
}

export default function InspectPage() {
  const nav = useNavigate()
  const scan = useRef<InputRef>(null)
  const busy = useRef(false)
  const [text, setText] = useState('')
  const [loading, setLoading] = useState(false)
  const [result, setResult] = useState<LotResult | null>(null)
  const [notice, setNotice] = useState('')
  const [err, setErr] = useState('')
  const [receive, setReceive] = useState<Receive | null>(null)
  const [tab, setTab] = useState('INCOMING')
  const [open, setOpen] = useState(false) // 조회 뒤 다시 포커스해도 목록이 저절로 열려 입고 창을 가리지 않게 직접 연다

  useEffect(() => scan.current?.focus(), [])
  const [params] = useSearchParams()
  const preset = params.get('lot') // LOT 이력의 「검사 입력」 단추가 ?lot= 로 연다

  const lotOptions = useLotOptions(text)

  const find = async (number = text.trim()) => {
    if (!number || busy.current) return
    setOpen(false)
    busy.current = true
    setLoading(true)
    setErr('')
    setNotice('')
    setResult(null)
    try {
      setResult(await lookupLot(number))
    } catch (e) {
      if (e instanceof ApiError && e.status === 404 && e.body.can_receive === true) {
        setReceive({ number, items: e.body.items ?? [], suppliers: e.body.suppliers ?? [] })
      } else if (e instanceof ApiError && e.status === 404) {
        setErr('등록되지 않은 LOT입니다. 입고 등록 권한이 있는 사람에게 요청하세요.')
      } else {
        setErr(e instanceof ApiError ? e.detail : 'LOT을 조회하지 못했습니다.')
      }
    } finally {
      busy.current = false
      setLoading(false)
      setText('')
      scan.current?.focus()
    }
  }

  useEffect(() => {
    if (preset) void find(preset)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [preset])

  const received = (r: LotResult) => {
    setReceive(null)
    setResult(r)
    setNotice(r.created === false ? '이미 등록된 LOT입니다. 기존 LOT으로 검사합니다.' : '')
  }

  return (
    <div>
      <h1 className="page-title">검사 입력</h1>
      {/* 스캐너는 그대로 번호 + Enter. 손으로 찾을 때는 번호·품번·품명·공급자 일부를 치고 목록에서 고른다. */}
      <AutoComplete
        style={{ width: '100%', maxWidth: 480 }}
        options={lotOptions}
        value={text}
        open={open && !receive}
        onOpenChange={setOpen}
        onChange={(v) => {
          setText(v)
          setOpen(true)
        }}
        onSelect={(v) => void find(v)}
        defaultActiveFirstOption={false}
      >
        <Input
          ref={scan}
          size="large"
          placeholder="LOT 번호를 스캔하거나 입력하고 Enter"
          onKeyDown={(e) => {
            if (e.key !== 'Enter' || e.nativeEvent.isComposing || e.keyCode === 229) return
            e.preventDefault()
            // 목록에서 화살표로 고른 뒤 Enter 면 고른 LOT(onSelect)이 먼저 조회되게 한 박자 늦춘다.
            setTimeout(() => void find(), 0)
          }}
        />
      </AutoComplete>
      <div className="palette-sub" style={{ marginTop: 4 }}>번호를 몰라도 품번·품명·공급자 일부를 치면 목록에서 고를 수 있습니다.</div>
      {err && <Alert style={{ marginTop: 12 }} type="error" message={err} role="alert" />}
      {notice && <Alert style={{ marginTop: 12 }} type="info" message={notice} />}
      {result && (
        <div style={{ margin: '12px 0 20px' }}>
          <p>
            <b>{result.lot.number}</b> · {result.lot.item_code} {result.lot.item_name} · {result.lot.supplier || '공급자 없음'}{result.lot.supplier_lot && ` (공급자 LOT ${result.lot.supplier_lot})`} · 수량 {result.lot.qty}
            {result.lot.on_hold && <Tag color="red" style={{ marginLeft: 8 }}>보류</Tag>}
          </p>
          {result.specs.length ? (
            <Space wrap>
              {result.specs.map((s) => (
                <Button key={s.id} type="primary" onClick={() => nav(`/inspect/${result.lot.id}/${s.id}`)}>
                  {s.inspection_type_display}
                  {s.done && ' (재검사)'}
                </Button>
              ))}
            </Space>
          ) : (
            <Alert type="warning" message="이 품번에는 승인된 검사기준이 없습니다." />
          )}
        </div>
      )}
      <h2 style={{ marginTop: 24 }}>재고 LOT 검사 현황</h2>
      <StockLots onFind={(n) => void find(n)} />
      <h2 style={{ marginTop: 24 }}>검사 대기</h2>
      <Guide tab={tab} />
      <DataList<QueueRow>
        columns={COLUMNS}
        tabs={TABS}
        onTab={setTab}
        fetchPage={fetchQueue}
        exportHref={exportHref}
        onOpen={(r) => nav(`/inspect/${r.id}/${r.spec_id}`)}
        rowKey={(r) => r.id}
        emptyText="검사 대기 중인 LOT이 없습니다. 위 ①②를 확인하세요."
      />
      <ReceiveModal init={receive} onClose={() => setReceive(null)} onDone={received} />
    </div>
  )
}
