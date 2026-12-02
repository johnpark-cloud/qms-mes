import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { api } from '../api/client'

/** 첫 화면 KPI 그래프: 최근 12개월 고객 PPM·직행률·납기 준수·실패비용 추이(스파크라인, 목표선)와 올해 품질목표 달성 막대. 계산은 서버 KpiView */

type Num = number | null
export interface KpiTrend { month: string; ppm: Num; fpy: Num; otd: Num; copq: Num; d3_on_time: Num }
export interface Objective {
  id: number; title: string; metric: string; target: Num; direction: 'GE' | 'LE'; unit: string; status: string
  series: { month: string; actual: Num }[]; url: string
}
export interface KpiChartData { show: { quality: boolean }; rows: KpiTrend[]; objectives?: Objective[] }

// [행 키, 이름, 품질목표 지표 코드, 클수록 좋음, 소수 자리, 단위]
const TILES = [
  ['ppm', '고객 PPM', 'PPM', false, 0, ''],
  ['fpy', '직행률', 'FPY', true, 1, '%'],
  ['otd', '납기 준수(OTD)', 'OTD', true, 1, '%'],
  ['copq', '실패비용', 'COPQ', false, 0, '원'],
] as const

const fmt = (v: Num, d = 1) => (v == null ? '—' : v.toLocaleString('ko-KR', { maximumFractionDigits: d }))
const met = (o: Objective, v: Num) => v != null && o.target != null && (o.direction === 'GE' ? v >= o.target : v <= o.target)
const goal = (o: Objective, d: number) => `목표 ${o.direction === 'GE' ? '≥' : '≤'} ${fmt(o.target, d)}`

function Spark({ pts, target, label }: { pts: { month: string; v: number }[]; target: Num; label: string }) {
  const W = 200, H = 44, P = 5
  const vals = pts.map((p) => p.v).concat(target == null ? [] : [target])
  const lo = Math.min(...vals), hi = Math.max(...vals), span = hi - lo || 1
  const x = (i: number) => (pts.length < 2 ? W / 2 : P + (i * (W - 2 * P)) / (pts.length - 1))
  const y = (v: number) => H - P - ((v - lo) * (H - 2 * P)) / span
  const last = pts[pts.length - 1]
  return (
    <svg className="kpi-spark" viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" role="img" aria-label={`${label} 최근 ${pts.length}개월 추이`}>
      {target != null && <line className="kpi-target" x1={0} x2={W} y1={y(target)} y2={y(target)} />}
      <polyline className="kpi-line" points={pts.map((p, i) => `${x(i)},${y(p.v)}`).join(' ')} />
      {last && <circle className="kpi-dot" cx={x(pts.length - 1)} cy={y(last.v)} r={3} />}
      {pts.map((p, i) => <circle key={p.month} className="kpi-hit" cx={x(i)} cy={y(p.v)} r={8}><title>{`${p.month} · ${fmt(p.v)}`}</title></circle>)}
    </svg>
  )
}

export function KpiCharts({ data }: { data: KpiChartData }) {
  const objs = (data.objectives ?? []).filter((o) => o.target != null)
  const tiles = data.show.quality ? TILES : []
  if (!tiles.length && !objs.length) return null
  return (
    <section className="kpi-charts" aria-label="KPI 현황">
      {tiles.length > 0 && (
        <div className="kpi-tiles">
          {tiles.map(([key, name, code, up, d, unit]) => {
            const pts = data.rows.filter((r) => r[key] != null).map((r) => ({ month: r.month, v: r[key] as number }))
            const cur = pts[pts.length - 1], prev = pts[pts.length - 2]
            const o = objs.find((x) => x.metric === code)
            const delta = cur && prev ? cur.v - prev.v : null
            const better = delta == null || delta === 0 ? null : (delta > 0) === up
            return (
              <Link key={key} to="/kpi" className="kpi-tile">
                <div className="kpi-name">{name}{unit && <small> {unit}</small>}{cur && <small> · {cur.month}</small>}</div>
                <div className="kpi-value">{fmt(cur?.v ?? null, d)}</div>
                <div className="kpi-meta">
                  {delta != null && (
                    <span className={better == null ? '' : better ? 'kpi-good' : 'kpi-bad'}>
                      전월 {delta > 0 ? '▲' : delta < 0 ? '▼' : '−'} {fmt(Math.abs(delta), d)}{better == null ? '' : better ? ' 개선' : ' 악화'}
                    </span>
                  )}
                  {o && cur && <span className={`kpi-chip ${met(o, cur.v) ? 'kpi-met' : 'kpi-miss'}`}>{goal(o, d)} · {met(o, cur.v) ? '달성' : '미달'}</span>}
                </div>
                {pts.length > 0 ? <Spark pts={pts} target={o?.target ?? null} label={name} /> : <div className="kpi-empty">실적 없음</div>}
              </Link>
            )
          })}
        </div>
      )}
      {objs.length > 0 && (
        <div className="kpi-goals">
          <div className="kpi-name">올해 품질목표 <small>최근 월 실적 · 세로선이 목표</small></div>
          {objs.map((o) => {
            const last = [...o.series].reverse().find((s) => s.actual != null)
            const v = last?.actual ?? null
            const max = Math.max(o.target as number, v ?? 0) * 1.25 || 1
            const st = v == null ? 'kpi-none' : met(o, v) ? 'kpi-met' : 'kpi-miss'
            return (
              <div key={o.id} className="kpi-goal">
                <Link to={o.url.slice(4)} className="kpi-goal-title">{o.title}</Link>
                <div className="kpi-bullet" role="img" aria-label={`${o.title}: 실적 ${fmt(v)}, ${goal(o, 2)}, ${o.status}`}>
                  {v != null && <span className={`kpi-bar ${st}`} style={{ width: `${(Math.max(v, 0) / max) * 100}%` }} />}
                  <span className="kpi-tick" style={{ left: `${((o.target as number) / max) * 100}%` }} />
                </div>
                <small className="kpi-goal-text">
                  실적 {fmt(v, 2)}{o.unit} / {goal(o, 2)}{o.unit}{last ? ` (${last.month})` : ''} · <b className={st}>{o.status}</b>
                </small>
              </div>
            )
          })}
        </div>
      )}
    </section>
  )
}

/** 할 일 화면용: 직접 불러온다. KPI 보기 권한이 없으면(403) 아무것도 그리지 않는다. */
export default function KpiChartsAuto() {
  const q = useQuery({ queryKey: ['kpi', 12], queryFn: () => api<KpiChartData>('/api/qms/kpi/?months=12'), retry: false })
  return q.data ? <KpiCharts data={q.data} /> : null
}
