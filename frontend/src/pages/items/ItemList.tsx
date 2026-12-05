import { Alert, Button, Form, Input, Modal, Select, Space, Switch, Tooltip } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api } from '../../api/client'
import type { ItemDetail, ItemRow } from '../../api/master'
import NumberPicker from '../../components/NumberPicker'
import type { Picked } from '../../components/NumberPicker'
import type { Page } from '../../api/specs'
import DataList from '../../components/DataList'
import useProjectFilter, { useProjectOptions } from '../../components/useProjectFilter'
import { addRecent } from '../../lib/recent'

// core/models.py Item.TYPES 와 같은 값이다.
const TYPES = [
  { value: 'RAW', label: '원자재' },
  { value: 'SEMI', label: '반제품' },
  { value: 'FIN', label: '완제품' },
]
const TABS = [{ key: 'all', label: '전체' }, ...TYPES.map((t) => ({ key: t.value, label: t.label }))]

const COLUMNS: ColumnsType<ItemRow> = [
  { title: '품번', dataIndex: 'code', render: (c: string, r) => (r.code_parts ? <Tooltip title={r.code_parts}>{c}</Tooltip> : c) },
  { title: '품명', dataIndex: 'name' },
  { title: '구분', dataIndex: 'item_type_display' },
  { title: '프로젝트', dataIndex: 'project' },
  { title: 'BOM 수', dataIndex: 'bom_count', align: 'right' },
  { title: '라우팅 수', dataIndex: 'routing_count', align: 'right' },
]

const fetchPage = (tab: string, q: string, page: number, extra: string) =>
  api<Page<ItemRow>>(`/api/core/items/?tab=${tab}&q=${encodeURIComponent(q)}&page=${page}${extra}`)

const exportHref = (tab: string, q: string, extra: string) => `/api/core/items/?tab=${tab}&q=${encodeURIComponent(q)}${extra}`

function NewItem({ open, onClose }: { open: boolean; onClose: () => void }) {
  const nav = useNavigate()
  const [form] = Form.useForm()
  const [err, setErr] = useState('')
  const [saving, setSaving] = useState(false)
  const [auto, setAuto] = useState(true)
  const [picked, setPicked] = useState<Picked | null>(null)
  const projects = useProjectOptions().filter((o) => o.value !== 'none')

  useEffect(() => {
    if (!open) return
    setErr('')
    form.resetFields()
    setAuto(true)
    setPicked(null)
  }, [open])

  const manual = () => {
    form.setFieldsValue({ code: picked?.number })
    setAuto(false)
  }

  const submit = async (v: { code?: string; name: string; item_type: string; project?: string }) => {
    setErr('')
    setSaving(true)
    try {
      const project = v.project ? Number(v.project) : null
      const body = auto ? { name: v.name, item_type: v.item_type, project, auto: { rule: picked?.rule, values: picked?.values } } : { ...v, project }
      const d = await api<ItemDetail>('/api/core/items/', { method: 'POST', body: JSON.stringify(body) })
      nav(`/items/${d.id}`)
    } catch (e) {
      setErr(e instanceof Error ? e.message : '만들지 못했습니다.')
    } finally {
      setSaving(false)
    }
  }

  return (
    <Modal open={open} onCancel={onClose} title="새 품번" footer={null} destroyOnHidden>
      <Form form={form} layout="vertical" onFinish={submit}>
        <Form.Item label="자동 번호">
          <Switch checked={auto} onChange={setAuto} aria-label="자동 번호" />
        </Form.Item>
        {auto ? (
          <>
            <Form.Item label="번호 고르기" extra="칸마다 등록된 코드값을 고르면 번호가 만들어집니다.">
              <NumberPicker target="ITEM" onChange={(p) => {
                setPicked(p)
                if (p) form.setFieldValue('item_type', p.item_type)
              }} />
              {picked && <Button size="small" onClick={manual}>직접 고치기</Button>}
            </Form.Item>
          </>
        ) : (
          <Form.Item label="품번" name="code" rules={[{ required: true, whitespace: true, message: '품번을 입력하세요.' }]}>
            <Input />
          </Form.Item>
        )}
        <Form.Item label="품명" name="name" rules={[{ required: true, whitespace: true, message: '품명을 입력하세요.' }]}>
          <Input />
        </Form.Item>
        <Form.Item label="구분" name="item_type" rules={[{ required: true, message: '구분을 고르세요.' }]}>
          <Select options={TYPES} placeholder="구분 선택" />
        </Form.Item>
        {projects.length > 0 && (
          <Form.Item label="프로젝트" name="project">
            <Select allowClear showSearch={{ optionFilterProp: 'label' }} options={projects} placeholder="프로젝트 선택(없으면 비움)" />
          </Form.Item>
        )}
        {err && <Alert style={{ marginBottom: 12 }} type="error" message={err} />}
        <Space>
          <Button type="primary" htmlType="submit" loading={saving} disabled={auto && !picked}>
            만들기
          </Button>
          <Button onClick={onClose}>취소</Button>
        </Space>
      </Form>
    </Modal>
  )
}

export default function ItemList() {
  const nav = useNavigate()
  const [creating, setCreating] = useState(false)
  const filters = useProjectFilter()
  const open = (r: ItemRow) => {
    addRecent({ label: `${r.code} ${r.name}`, href: `/app/items/${r.id}` })
    nav(`/items/${r.id}`)
  }
  return (
    <div>
      <h1 className="page-title">품번</h1>
      <DataList<ItemRow>
        columns={COLUMNS}
        tabs={TABS}
        fetchPage={fetchPage}
        exportHref={exportHref}
        filters={filters}
        onOpen={open}
        rowKey={(r) => r.id}
        toolbar={
          <Button type="primary" onClick={() => setCreating(true)}>
            새 품번
          </Button>
        }
      />
      <NewItem open={creating} onClose={() => setCreating(false)} />
    </div>
  )
}
