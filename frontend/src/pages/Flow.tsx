import { useQuery } from '@tanstack/react-query'
import { Alert, Empty, Spin, Switch, Tag } from 'antd'
import { Fragment, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { ApiError, api } from '../api/client'

/** 업무 흐름(/app/flow): 완제품마다 접힌 카드. 펼치면 수주 줄마다 수주 → 발주 → 입고·수입검사 → 작업지시 → 공정별 생산(인계 결재) → 출하검사 → 출하.
 * 수주 없는 사내 작업지시도 따로 보인다. 영업·생산·품질 공통 화면(홈 묶음). 계산은 core/flow.py */

type State = 'done' | 'active' | 'wait' | 'sign' | 'late' | 'ng' | 'none'
interface Item { label: string; sub: string; state: State; url: string | null }
interface Step { seq: number; process: string; owner: string; good: number; target: number; pending: number; state: State; url: string | null }
interface Stage { key: string; title: string; state: State; summary: string; items: Item[]; steps?: Step[] }
interface Row {
  key: string; id: number; line_no: number | null; item: string; qty: number; due: string | null; status: string
  order: { number: string; customer: string; customer_po_no: string; url: string } | null
  work_order?: { number: string; url: string }
  stages: Stage[]
}
interface Part { id: number; code: string; name: string; type: string; qty: string; depth: number; check: string
  lots: { total: number; pass: number; fail: number; wait: number }; rows: Row[] }
interface Product { id: number; code: string; name: string; type: string; state: State; stages: { key: string; title: string; state: State }[]
  rows: Row[]; parts: Part[] }

const LABEL: Record<State, string> = { done: '완료', active: '진행', wait: '대기', sign: '결재 대기', late: '지연', ng: '불합격·보류', none: '해당 없음' }

function Go({ url, children }: { url: string | null; children: React.ReactNode }) {
  if (!url) return <>{children}</>
  return url.startsWith('/app/') ? <Link to={url.slice(4)}>{children}</Link> : <a href={url}>{children}</a>
}

function StageNode({ s }: { s: Stage }) {
  return (
    <div className={`flow-node flow-${s.state}`}>
      <div className="flow-node-head"><b>{s.title}</b><span className="flow-badge">{LABEL[s.state]}</span></div>
      <div className="flow-sum">{s.summary}</div>
      {s.steps && s.steps.length > 0 && (
        <div className="flow-steps">
          {s.steps.map((st, i) => (
            <Fragment key={st.seq}>
              {i > 0 && <span className="flow-step-arrow" aria-hidden>›</span>}
              <Go url={st.url}>
                <span className={`flow-step flow-${st.state}`}
                  title={`${st.seq} ${st.process} · 양품 ${st.good}/${st.target}${st.owner ? ` · 담당 ${st.owner}` : ''} · ${LABEL[st.state]}`}>
                  {st.seq} {st.process}
                  <small>{st.good.toLocaleString('ko-KR')}/{st.target.toLocaleString('ko-KR')}{st.state === 'sign' ? ' · 결재' : ''}</small>
                </span>
              </Go>
            </Fragment>
          ))}
        </div>
      )}
      {s.items.length > 0 && (
        <ul className="flow-items">
          {s.items.slice(0, 4).map((it) => (
            <li key={it.label} className={`flow-${it.state}`}><Go url={it.url}>{it.label}</Go> <small>{it.sub}</small></li>
          ))}
          {s.items.length > 4 && <li><small>외 {s.items.length - 4}건</small></li>}
        </ul>
      )}
    </div>
  )
}

function Track({ r }: { r: Row }) {
  return (
    <section className="flow-row">
      <header>
        {r.order ? <>
          <Go url={r.order.url}><b>{r.order.number}-{r.line_no}</b></Go>
          <span>{r.order.customer}{r.order.customer_po_no && ` · 고객 발주 ${r.order.customer_po_no}`}</span>
        </> : r.work_order && <>
          <Go url={r.work_order.url}><b>{r.work_order.number}</b></Go>
          <span>사내 작업지시(수주 없음)</span>
        </>}
        <span>{r.item} · {r.qty.toLocaleString('ko-KR')}개{r.due && ` · 납기 ${r.due}`}</span>
        <Tag>{r.status}</Tag>
      </header>
      <div className="flow-track">
        {r.stages.map((s, i) => (
          <Fragment key={s.key}>
            {i > 0 && <span className={`flow-arrow flow-${r.stages[i - 1].state}`} aria-hidden />}
            <StageNode s={s} />
          </Fragment>
        ))}
      </div>
    </section>
  )
}

/** 완제품 카드: 접힌 상태는 단계별 가장 나쁜 상태 칩, 펼치면 수주 줄 흐름과 BOM 부품(부품 작업지시 흐름·LOT 검사 요약). */
function ProductCard({ p }: { p: Product }) {
  const [open, setOpen] = useState(false)
  const partRows = p.parts.reduce((n, x) => n + x.rows.length, 0)
  return (
    <section className={`flow-product flow-${p.state}`}>
      <button type="button" className="flow-product-head" aria-expanded={open} onClick={() => setOpen(!open)}>
        <span className="flow-caret" aria-hidden>{open ? '▾' : '▸'}</span>
        <b>{p.code} {p.name}</b>
        <span className="flow-sub">{p.type} · 수주 {p.rows.filter((r) => r.order).length}건{partRows > 0 && ` · 부품 작업지시 ${partRows}건`} · 부품 {p.parts.length}종</span>
        <span className="flow-badge">{LABEL[p.state]}</span>
        <span className="flow-mini">
          {p.stages.map((s) => <span key={s.key} className={`flow-chip flow-${s.state}`} title={LABEL[s.state]}>{s.title}</span>)}
        </span>
      </button>
      {open && (
        <div className="flow-product-body">
          {p.rows.map((r) => <Track key={r.key} r={r} />)}
          {p.parts.length > 0 && <>
            <h3>부품 (BOM)</h3>
            <ul className="flow-parts">
              {p.parts.map((x) => (
                <li key={`${x.depth}-${x.id}`} style={{ marginLeft: (x.depth - 1) * 20 }}>
                  <div className="flow-part-head">
                    <Link to={`/items/${x.id}`}><b>{x.code}</b> {x.name}</Link>
                    <small>{x.type} · 소요량 {x.qty}</small>
                    {x.lots.total > 0
                      ? <small>{x.check}: LOT {x.lots.total} · 합격 {x.lots.pass}{x.lots.wait > 0 && <b className="flow-warn"> · 대기 {x.lots.wait}</b>}{x.lots.fail > 0 && <b className="flow-bad"> · 불합격 {x.lots.fail}</b>}</small>
                      : <small>LOT 없음</small>}
                  </div>
                  {x.rows.map((r) => <Track key={r.key} r={r} />)}
                </li>
              ))}
            </ul>
          </>}
        </div>
      )}
    </section>
  )
}

export default function Flow() {
  const [sp, setSp] = useSearchParams()
  const all = sp.get('all') === '1'
  const q = useQuery({ queryKey: ['flow', all], queryFn: () => api<{ products: Product[] }>(`/api/core/flow/${all ? '?all=1' : ''}`) })
  return (
    <>
      <h1 className="page-title">업무 흐름</h1>
      <div className="flow-toolbar">
        <span>완제품마다 묶어 보입니다. 완제품을 누르면 수주별 흐름(수주→출하)과 부품별 상세(반제품 작업지시·자재 LOT 검사)가 펼쳐집니다. 단계나 공정을 누르면 그 기록으로 갑니다.</span>
        <label><Switch size="small" checked={all} onChange={(v) => setSp(v ? { all: '1' } : {}, { replace: true })} /> 완료된 수주 포함</label>
      </div>
      <div className="flow-legend">
        {(['done', 'active', 'wait', 'sign', 'late', 'ng'] as State[]).map((s) => <span key={s} className={`flow-chip flow-${s}`}>{LABEL[s]}</span>)}
      </div>
      {q.error && <Alert type="error" showIcon title={q.error instanceof ApiError ? q.error.detail : '불러오지 못했습니다.'} />}
      {q.isLoading && <Spin />}
      {q.data && q.data.products.length === 0 && <Empty description="진행 중인 수주·작업지시가 없습니다." />}
      {q.data?.products.map((p) => <ProductCard key={p.id} p={p} />)}
    </>
  )
}
