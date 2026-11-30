import { Button, Empty, Select, Space, Table, Tag, Tooltip, Typography } from 'antd'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../../api/client'

interface DocLink { id: number; number: string; title: string; url: string }
interface ClauseRow {
  id: number; number: string; title: string; url: string; applicable: boolean; exclusion_reason: string
  owner_dept: string; documents: DocLink[]; evidences: number; open_findings: number; status: string
}
interface Matrix {
  standards: { id: number; code: string; name: string; kind: string }[]
  standard: number | null
  clauses: ClauseRow[]
  counts: Record<string, number>
  certificate: { id: number; cert_no: string; certifier: string; valid_until: string; days: number; url: string } | null
}

const ZIP = '/api/qms/clauses/evidence-zip/'
const inApp = (url: string) => url.replace(/^\/app/, '')
// qms/api/clauses.py STATUSES 순서. 빈칸·근거 부족·지적 있음이 심사 전에 메울 곳
const STATUS_COLOR: Record<string, string | undefined> = {
  빈칸: 'red', '근거 부족': 'orange', '지적 있음': 'volcano', 충족: 'green', '적용 제외': undefined,
}

// 심사 대응(C1): 규격 조항마다 근거 문서·증적·열린 지적. 「빈칸」은 문서가 없고, 「근거 부족」은 문서는 있으나 증적이 없다.
export default function ClauseMatrixPage() {
  const [std, setStd] = useState<number>()
  const [status, setStatus] = useState<string>()
  const { data, isLoading } = useQuery({
    queryKey: ['clause-matrix', std],
    queryFn: () => api<Matrix>(`/api/qms/clauses/matrix/${std ? `?standard=${std}` : ''}`),
  })
  const rows = (data?.clauses ?? []).filter((r) => !status || r.status === status)
  const picked = data?.standard
  const cert = data?.certificate
  const isCert = data?.standards.find((s) => s.id === picked)?.kind === 'CERT'
  return (
    <div>
      <h1 className="page-title">규격 조항 매트릭스</h1>
      <Typography.Paragraph type="secondary">
        심사 전 빈 곳 찾기: 규격 조항마다 근거 문서·증적·열린 지적을 세어 「빈칸」·「근거 부족」·「지적 있음」을 먼저 보입니다. 심사원이 조항을 물으면 여기서 문서와 기록으로 바로 답합니다.
      </Typography.Paragraph>
      <Space wrap style={{ marginBottom: 12 }}>
        <Select
          style={{ minWidth: 240 }}
          aria-label="규격"
          placeholder="규격"
          value={picked ?? undefined}
          onChange={(v) => { setStd(v); setStatus(undefined) }}
          options={(data?.standards ?? []).map((s) => ({ value: s.id, label: `${s.code} ${s.name}` }))}
        />
        {cert && (
          <Link to={inApp(cert.url)}>
            <Tag color={cert.days < 0 ? 'red' : cert.days <= 90 ? 'orange' : 'green'}>
              인증서 {cert.cert_no} · {cert.certifier} · {cert.valid_until} ({cert.days < 0 ? `만료 ${-cert.days}일` : `D-${cert.days}`})
            </Tag>
          </Link>
        )}
        {isCert && !cert && <Link to={`/r/qms/certificate/new?standard=${picked}`}><Button>인증서 등록</Button></Link>}
        {Object.entries(data?.counts ?? {}).map(([k, n]) => (
          <Tag.CheckableTag key={k} checked={status === k} onChange={(on) => setStatus(on ? k : undefined)}>
            {k} {n}
          </Tag.CheckableTag>
        ))}
        <Link to="/r/qms/standard/new"><Button>규격 추가</Button></Link>
        {picked && <Link to={`/r/qms/clause/new?standard=${picked}`}><Button>조항 추가</Button></Link>}
        <Link to="/r/qms/clausedocument/new"><Button>근거 문서 연결</Button></Link>
        {picked && <Tooltip title="조항 폴더마다 근거 문서 최신 승인본·증적 첨부, 인증서, 목록.csv"><Button href={`${ZIP}?standard=${picked}`}>증적 묶음 ZIP</Button></Tooltip>}
      </Space>
      {!isLoading && !data?.standards.length && <Empty description="등록된 규격이 없습니다. 「규격 추가」나 가져오기로 조항을 넣으세요." />}
      {!!data?.standards.length && (
        <Table<ClauseRow>
          size="small"
          rowKey="id"
          loading={isLoading}
          pagination={false}
          dataSource={rows}
          scroll={{ x: 900 }}
          columns={[
            { title: '조항', width: 90, render: (_, r) => <Link to={inApp(r.url)}><b>{r.number}</b></Link> },
            { title: '제목', render: (_, r) => r.applicable ? r.title : <Tooltip title={r.exclusion_reason}><span className="doc-hint">{r.title}</span></Tooltip> },
            { title: '주관 부서', width: 120, dataIndex: 'owner_dept' },
            {
              title: '근거 문서',
              render: (_, r) => r.documents.length
                ? <Space size={[4, 4]} wrap>{r.documents.map((d) => <Link key={d.id} to={inApp(d.url)}><Tag className="form-chip"><span className="form-chip-code">{d.number}</span> {d.title}</Tag></Link>)}</Space>
                : r.applicable ? <Link to={`/r/qms/clausedocument/new?clause=${r.id}`}>문서 연결</Link> : null,
            },
            { title: '증적', width: 70, align: 'right', render: (_, r) => r.applicable ? r.evidences : '' },
            { title: '열린 지적', width: 90, align: 'right', render: (_, r) => r.open_findings || '' },
            { title: '상태', width: 100, render: (_, r) => <Tag color={STATUS_COLOR[r.status]}>{r.status}</Tag> },
            { title: '', width: 60, render: (_, r) => r.applicable ? <a href={`${ZIP}?standard=${picked}&clause=${r.id}`}>ZIP</a> : null },
          ]}
        />
      )}
    </div>
  )
}
