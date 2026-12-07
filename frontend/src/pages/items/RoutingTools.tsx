import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, Button, Checkbox, Input, Modal, Select, Space, Table, Tag, Typography } from 'antd'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../../api/client'
import type { ItemDetail } from '../../api/master'
import type { GridRow } from '../../components/EditGrid'

/** 라우팅 표 위의 「공정 템플릿」·「다른 품목에서 복사」. 표만 채우고 저장은 화면 아래 저장 띠가 한다(서버 규칙 그대로) */
type Step = { seq: number; process: number; equipment?: number | null; std_minutes?: string | null }
interface Template { id: number; name: string; note: string; steps: (Step & { label: string })[] }
type Msg = { type: 'success' | 'error' | 'warning'; text: React.ReactNode } | null
const errText = (e: unknown, f: string) => (e instanceof Error ? e.message : f)

/** 저장된 줄은 지움 표시, 새 줄은 버리고, 받은 단계를 새 줄로 붙인다 */
export function replaceRouting(rows: GridRow[], steps: Step[]): GridRow[] {
  const kept = rows.filter((r) => r.id !== null).map((r) => ({ ...r, delete: true }))
  return [...kept, ...steps.map((s, i) => ({ _key: `t${Date.now()}_${i}`, id: null, seq: s.seq, process: s.process, equipment: s.equipment ?? null, std_minutes: s.std_minutes ?? null }))]
}

export default function RoutingTools({ d, routing, onApply }: { d: ItemDetail; routing: GridRow[]; onApply: (steps: Step[]) => void }) {
  const [open, setOpen] = useState<'tpl' | 'copy' | null>(null)
  const blocked = !d.can_delete_rows.routing && routing.some((r) => r.id !== null)
  const current = routing.filter((r) => !r.delete && r.seq != null && r.seq !== '' && r.process != null && r.process !== '')
    .map((r) => ({ seq: Number(r.seq), process: Number(r.process) }))
  return (
    <>
      <Space style={{ marginBottom: 8 }}>
        <Button size="small" onClick={() => setOpen('tpl')}>공정 템플릿</Button>
        <Button size="small" onClick={() => setOpen('copy')}>다른 품목에서 복사</Button>
      </Space>
      {open === 'tpl' && <TemplateModal blocked={blocked} current={current} onApply={(s) => { onApply(s); setOpen(null) }} onClose={() => setOpen(null)} />}
      {open === 'copy' && <CopyModal d={d} blocked={blocked} onApply={onApply} onClose={() => setOpen(null)} />}
    </>
  )
}

const BLOCKED = '이미 저장된 라우팅 줄을 지울 권한이 없어 불러올 수 없습니다.'

function TemplateModal({ blocked, current, onApply, onClose }: { blocked: boolean; current: Step[]; onApply: (s: Step[]) => void; onClose: () => void }) {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['routing-templates'], queryFn: () => api<Template[]>('/api/core/routing-templates/') })
  const [name, setName] = useState('')
  const [msg, setMsg] = useState<Msg>(null)
  const saveAs = async () => {
    try {
      await api('/api/core/routing-templates/', { method: 'POST', body: JSON.stringify({ name, steps: current }) })
      setMsg({ type: 'success', text: `「${name.trim()}」 템플릿으로 저장했습니다.` }); setName('')
      void qc.invalidateQueries({ queryKey: ['routing-templates'] })
    } catch (e) { setMsg({ type: 'error', text: errText(e, '저장하지 못했습니다.') }) }
  }
  const remove = (t: Template) => Modal.confirm({
    title: `「${t.name}」 템플릿을 지울까요?`, content: '이미 이 템플릿으로 만든 품목 라우팅은 그대로 남습니다.', okText: '지우기', cancelText: '그만두기',
    onOk: async () => {
      try {
        await api(`/api/core/routing-templates/${t.id}/`, { method: 'DELETE' })
        void qc.invalidateQueries({ queryKey: ['routing-templates'] })
      } catch (e) { setMsg({ type: 'error', text: errText(e, '지우지 못했습니다.') }) }
    },
  })
  return (
    <Modal open title="공정 템플릿" width={720} onCancel={onClose} footer={null} destroyOnHidden>
      <Typography.Paragraph type="secondary">
        「불러오기」를 누르면 지금 라우팅 표를 템플릿 순서로 바꿉니다. 표에서 공정을 더하거나 빼고 아래 「저장」을 눌러야 반영됩니다.
      </Typography.Paragraph>
      {blocked && <Alert style={{ marginBottom: 12 }} type="warning" showIcon title={BLOCKED} />}
      {msg && <Alert style={{ marginBottom: 12 }} type={msg.type} showIcon title={msg.text} />}
      <Table<Template> size="small" rowKey="id" loading={q.isLoading} dataSource={q.data ?? []} pagination={false}
        locale={{ emptyText: '저장된 템플릿이 없습니다. 아래에서 지금 라우팅을 템플릿으로 저장하세요.' }}
        columns={[
          { title: '이름', dataIndex: 'name', render: (v: string, t) => <>{v}{t.note && <div><Typography.Text type="secondary">{t.note}</Typography.Text></div>}</> },
          { title: '공정 순서', render: (_, t) => <Space size={4} wrap>{t.steps.map((s) => <Tag key={s.seq}>{s.seq} {s.label}</Tag>)}</Space> },
          { title: '', width: 150, render: (_, t) => (
            <Space size={4}>
              <Button type="primary" size="small" disabled={blocked} onClick={() => onApply(t.steps)}>불러오기</Button>
              <Button size="small" danger onClick={() => remove(t)}>삭제</Button>
            </Space>) },
        ]} />
      <Space.Compact style={{ width: '100%', marginTop: 12 }}>
        <Input aria-label="템플릿 이름" placeholder="템플릿 이름 (같은 이름이면 덮어씀)" value={name} onChange={(e) => setName(e.target.value)} />
        <Button disabled={!name.trim() || !current.length} onClick={saveAs}>지금 라우팅을 템플릿으로 저장</Button>
      </Space.Compact>
    </Modal>
  )
}

function CopyModal({ d, blocked, onApply, onClose }: { d: ItemDetail; blocked: boolean; onApply: (s: Step[]) => void; onClose: () => void }) {
  const [src, setSrc] = useState<number | null>(null)
  const [what, setWhat] = useState<string[]>(blocked ? ['plan'] : ['routing', 'plan'])
  const [busy, setBusy] = useState(false)
  const [msgs, setMsgs] = useState<Msg[]>([])
  const run = async () => {
    setBusy(true)
    const out: Msg[] = []
    if (what.includes('routing')) {
      try {
        const s = await api<ItemDetail>(`/api/core/items/${src}/`)
        if (s.routing.length) {
          onApply(s.routing.map((r) => ({ seq: r.seq, process: r.process, equipment: r.equipment, std_minutes: r.std_minutes })))
          out.push({ type: 'success', text: `라우팅 ${s.routing.length}줄을 표에 채웠습니다. 아래 「저장」을 눌러야 반영됩니다.` })
        } else out.push({ type: 'warning', text: '원본 품목에 라우팅이 없습니다.' })
      } catch (e) { out.push({ type: 'error', text: errText(e, '라우팅을 읽지 못했습니다.') }) }
    }
    if (what.includes('plan')) {
      try {
        const r = await api<{ created: { id: number; stage: string }[]; skipped: string[] }>('/api/qms/plans/copy/', {
          method: 'POST', body: JSON.stringify({ source_item: src, item: d.id }),
        })
        if (r.created.length) out.push({ type: 'success', text: <>관리계획서 초안을 만들었습니다: {r.created.map((c) => <Link key={c.id} to={`/plans/${c.id}`} style={{ marginRight: 8 }}>{c.stage} 열기</Link>)}</> })
        if (r.skipped.length) out.push({ type: 'warning', text: `이미 있어서 건너뛴 단계: ${r.skipped.join(', ')}` })
      } catch (e) { out.push({ type: 'error', text: errText(e, '관리계획서를 복사하지 못했습니다.') }) }
    }
    setMsgs(out); setBusy(false)
  }
  return (
    <Modal open title="다른 품목에서 복사" onCancel={onClose} footer={null} destroyOnHidden>
      <Typography.Paragraph type="secondary">
        비슷한 품목의 공정 순서와 관리계획서(단계별 최신 개정)를 가져옵니다. 관리계획서는 새 초안으로 만들어지며 승인은 따로 받습니다.
      </Typography.Paragraph>
      <Space orientation="vertical" style={{ width: '100%' }}>
        <Select aria-label="원본 품목" showSearch optionFilterProp="label" placeholder="원본 품목 고르기" style={{ width: '100%' }}
          options={d.item_options} value={src} onChange={setSrc} />
        <Checkbox.Group value={what} onChange={(v) => setWhat(v as string[])} options={[
          { value: 'routing', label: '라우팅', disabled: blocked }, { value: 'plan', label: '관리계획서' }]} />
        {blocked && <Typography.Text type="warning">{BLOCKED}</Typography.Text>}
        {msgs.map((m, i) => m && <Alert key={i} type={m.type} showIcon title={m.text} />)}
        <Button type="primary" loading={busy} disabled={!src || !what.length} onClick={run}>가져오기</Button>
      </Space>
    </Modal>
  )
}
