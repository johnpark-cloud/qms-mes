import { useQuery } from '@tanstack/react-query'
import { Alert, Tag } from 'antd'
import { Link } from 'react-router-dom'
import { ApiError } from '../api/client'
import { fetchFlow, type FlowNode } from '../api/inspect'

const STATE = { approved: ['green', '기준 승인'], draft: ['orange', '기준 초안'], none: ['red', '기준 없음'] } as const

function Node({ n }: { n: FlowNode }) {
  return (
    <li>
      <div className="iflow-node">
        <Link to={`/items/${n.id}`}><b>{n.code}</b> {n.name}</Link>
        <span className="flow-sub">{n.type}{n.qty && ` · 소요량 ${n.qty}`}</span>
        {n.cycle ? <Tag>BOM 순환 — 위와 같은 품목</Tag> : (
          <>
            {n.routing.length > 0 && <span className="flow-sub">공정 {n.routing.map((r) => `${r.seq} ${r.process}`).join(' → ')}</span>}
            {n.checks.map((c) => (
              <Link key={c.type} to={c.spec_id ? `/specs/${c.spec_id}` : '/specs'}>
                <Tag color={STATE[c.state][0]}>{c.type_display}: {STATE[c.state][1]}{c.state === 'approved' && ` · 대기 ${c.waiting}`}</Tag>
              </Link>
            ))}
          </>
        )}
      </div>
      {n.children.length > 0 && <ul>{n.children.map((c) => <Node key={c.id} n={c} />)}</ul>}
    </li>
  )
}

/** 품목 공정 흐름: BOM을 따라 내려가며 품목마다 공정 순서와 걸리는 검사(수입·공정·출하)·기준 상태를 보인다. */
export default function ItemFlow({ id }: { id: number }) {
  const q = useQuery({ queryKey: ['item-flow', id], queryFn: () => fetchFlow(id) })
  if (q.error) return <Alert type="info" title={q.error instanceof ApiError && q.error.status === 403 ? '검사 흐름을 볼 권한이 없습니다.' : '불러오지 못했습니다.'} />
  if (!q.data) return null
  return (
    <>
      <div className="flow-sub" style={{ marginBottom: 6 }}>
        아래 부품부터 위 완제품 쪽으로 흐릅니다. 사 온 부품은 수입검사, 공정이 있는 품목은 공정검사, 완제품은 출하검사를 거칩니다.
        「기준 없음·초안」이면 그 검사는 검사 대기에 뜨지 않으니 검사기준을 만들고 승인하세요.
      </div>
      <ul className="iflow"><Node n={q.data} /></ul>
    </>
  )
}
