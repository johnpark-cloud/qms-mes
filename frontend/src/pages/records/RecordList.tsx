import { useQuery } from '@tanstack/react-query'
import { Alert, Button, Modal, Select, Space, Spin, message } from 'antd'
import { useCallback, useState } from 'react'
import { useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { api } from '../../api/client'
import DataList, { type ListFilter } from '../../components/DataList'

// core/api/records.py RecordListView 응답
export interface Row { id: number; url: string | null; status: string | null; cells: Record<string, string> }
export interface ListPage {
  title: string; tabs: { key: string; label: string }[]; columns: { key: string; label: string; sortable: boolean }[]; filters: ListFilter[]
  count: number; page: number; has_more: boolean; results: Row[]; can_add: boolean; new_url: string | null
  overdue?: { tab: string; count: number } // 기한 지난 미완료 건(설명서 overdue가 있는 기록만)
  default_columns: string[]; all_columns: { key: string; label: string }[] // 열 설정: 기본 열, 고를 수 있는 열
}

// 열 설정: 고른 순서가 열 순서. 사용자마다 따로 저장한다
function ColumnPicker({ base, h, onSaved }: { base: string; h: ListPage; onSaved: () => void }) {
  const [open, setOpen] = useState(false)
  const [cols, setCols] = useState<string[]>([])
  const save = async (columns: string[]) => {
    try {
      await api(`${base}columns/`, { method: 'POST', body: JSON.stringify({ columns }) })
      setOpen(false)
      onSaved()
    } catch (e) {
      message.error((e as Error).message)
    }
  }
  return (
    <>
      <Button onClick={() => { setCols(h.columns.map((c) => c.key)); setOpen(true) }}>열 설정</Button>
      <Modal title="열 설정" open={open} onCancel={() => setOpen(false)}
        footer={<Space>
          <Button onClick={() => save([])}>기본으로</Button>
          <Button type="primary" disabled={!cols.length} onClick={() => save(cols)}>저장</Button>
        </Space>}>
        <p className="doc-hint">보고 싶은 열을 고르세요. 고른 순서대로 왼쪽부터 보입니다. 이 설정은 나에게만 적용됩니다.</p>
        <Select mode="multiple" style={{ width: '100%' }} value={cols} onChange={setCols} aria-label="보일 열"
          options={h.all_columns.map((c) => ({ value: c.key, label: c.label }))} />
      </Modal>
    </>
  )
}

export default function RecordList() {
  const { app, model } = useParams()
  const label = `${app}.${model}`
  const base = `/api/records/${label}/`
  const nav = useNavigate()
  const [sp, setSp] = useSearchParams()
  // 탭·열 모양은 첫 쪽 응답에서 얻는다
  const head = useQuery({ queryKey: ['record-list-head', label], queryFn: () => api<ListPage>(base) })
  // DataList는 fetchPage가 바뀌면 다시 불러온다 → 주소가 같으면 같은 함수
  const fetchPage = useCallback(
    (tab: string, q: string, page: number, extra: string) => api<ListPage>(`${base}?tab=${tab}&q=${encodeURIComponent(q)}&page=${page}${extra}`),
    [base],
  )
  if (head.isError) return <Alert type="error" showIcon title={`목록을 불러오지 못했습니다: ${head.error.message}`} />  // 끝없는 로딩 대신 까닭을 보인다
  if (!head.data) return <Spin />
  const h = head.data
  return (
    <div>
      <h1 className="page-title">{h.title}</h1>
      <DataList<Row>
        key={`${label}:${h.columns.map((c) => c.key).join(',')}`}
        columns={h.columns.map((c) => ({ title: c.label, key: c.key, sorter: c.sortable, render: (_: unknown, r: Row) => r.cells[c.key] }))}
        filters={h.filters}
        tabs={h.tabs}
        tab={h.tabs.some((x) => x.key === sp.get('tab')) ? (sp.get('tab') as string) : h.tabs[0].key}
        onTab={(k) => setSp({ tab: k }, { replace: true })}
        fetchPage={fetchPage}
        exportHref={(tab, q, extra) => `${base}?tab=${tab}&q=${encodeURIComponent(q)}${extra}`}
        onOpen={(r) => nav(`/r/${app}/${model}/${r.id}`)}
        rowKey={(r) => r.id}
        toolbar={<Space>
          <ColumnPicker base={base} h={h} onSaved={() => head.refetch()} />
          {h.can_add && h.new_url && (
            <Button type="primary" href={h.new_url} onClick={(e) => {
              if (h.new_url!.startsWith('/app/')) { e.preventDefault(); nav(h.new_url!.slice(4)) }
            }}>새로 만들기</Button>
          )}
        </Space>}
      />
    </div>
  )
}
