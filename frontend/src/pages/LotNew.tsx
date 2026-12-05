import { useQuery } from '@tanstack/react-query'
import { Alert, Button, Form, Input, InputNumber, Segmented, Select, Space } from 'antd'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { ApiError, api } from '../api/client'
import NumberPicker from '../components/NumberPicker'

interface Src { id: number; label: string; item: string; item_type: string; item_type_display: string }
interface PoLine extends Src { remaining: number; supplier: string; due_on: string }
interface Wo extends Src { qty: number }
interface Meta { number: string; numbers: Record<string, string>; po_lines: PoLine[]; work_orders: Wo[] }
interface ItemRow { id: number; code: string; name: string; item_type: string; item_type_display: string }
interface Saved { id: number; number: string; item_type: string; url: string }

// BOM 단계(품목 구분)에 따라 저절로 걸리는 검사(qms InspectionSpec.BY_ITEM_TYPE과 같다)
const INSPECTION: Record<string, string> = { RAW: '수입검사', SEMI: '공정검사', FIN: '출하검사' }
type Source = 'po' | 'wo' | 'item'
const SOURCES = [
  { value: 'po', label: '입고 (발주에서)' },
  { value: 'wo', label: '생산 (작업지시에서)' },
  { value: 'item', label: '그 밖 (품목만)' },
]

// 쉬운 LOT 등록: 어디서 온 LOT인지 고르면 품목·수량·공급자를 채우고, 번호는 비우면 자동으로 매긴다.
export default function LotNew() {
  const [form] = Form.useForm()
  const [source, setSource] = useState<Source>('po')
  const [itemQ, setItemQ] = useState('')
  const [itemType, setItemType] = useState('')
  const [saving, setSaving] = useState(false)
  const [err, setErr] = useState('')
  const [saved, setSaved] = useState<Saved | null>(null)
  const meta = useQuery({ queryKey: ['lot-new'], queryFn: () => api<Meta>('/api/core/lot-new/') })
  const items = useQuery({ queryKey: ['items', itemQ], queryFn: () => api<ItemRow[]>(`/api/items/?q=${encodeURIComponent(itemQ)}`), enabled: source === 'item' })
  const typeLabel = (s: Src | ItemRow) => `${s.item_type_display} → ${INSPECTION[s.item_type] ?? '검사 없음'}`

  const pickPo = (id: number) => {
    const ln = meta.data!.po_lines.find((x) => x.id === id)!
    form.setFieldsValue({ qty: ln.remaining, supplier: ln.supplier })
    setItemType(ln.item_type)
  }
  const pickWo = (id: number) => {
    const w = meta.data!.work_orders.find((x) => x.id === id)!
    form.setFieldsValue({ qty: w.qty })
    setItemType(w.item_type)
  }
  const changeSource = (s: Source) => {
    setSource(s)
    setItemType('')
    form.resetFields(['po_line', 'work_order', 'item', 'qty', 'supplier'])
  }

  const submit = async (v: Record<string, unknown>) => {
    setErr('')
    setSaving(true)
    try {
      const r = await api<Saved>('/api/core/lot-new/', { method: 'POST', body: JSON.stringify(v) })
      setSaved(r)
      form.resetFields()
      setItemType('')
      meta.refetch() // 다음 자동 번호·남은 발주 수량
    } catch (e) {
      if (e instanceof ApiError) {
        const names = ['number', 'item', 'qty', 'po_line', 'work_order', 'supplier', 'supplier_lot']
        form.setFields(names.filter((n) => e.fields[n]).map((n) => ({ name: n, errors: e.fields[n] })))
        setErr(e.detail)
      } else setErr('등록하지 못했습니다.')
    } finally {
      setSaving(false)
    }
  }

  const d = meta.data
  return (
    <div style={{ maxWidth: 600 }}>
      <h1 className="page-title">LOT 등록</h1>
      {saved && (
        <Alert style={{ marginBottom: 16 }} type="success" title={`LOT ${saved.number} 등록됨`}
          description={
            <Space wrap>
              {INSPECTION[saved.item_type] ? `${INSPECTION[saved.item_type]} 대기에 올라갑니다.` : ''}
              {INSPECTION[saved.item_type] && <Link to={`/inspect?lot=${encodeURIComponent(saved.number)}`}>바로 검사하기</Link>}
              <Link to={saved.url.slice(4)}>LOT 열기</Link>
            </Space>
          } />
      )}
      {meta.error && <Alert style={{ marginBottom: 12 }} type="error" title={meta.error instanceof ApiError ? meta.error.detail : '불러오지 못했습니다.'} />}
      <Form form={form} layout="vertical" onFinish={submit} autoComplete="off">
        <Form.Item label="어디서 온 LOT인가요?">
          <Segmented block options={SOURCES} value={source} onChange={(v) => changeSource(v as Source)} />
        </Form.Item>
        {source === 'po' && (
          <Form.Item label="발주 품목" name="po_line" rules={[{ required: true, message: '발주 품목을 고르세요.' }]}
            extra={d && !d.po_lines.length ? '입고를 기다리는 발주가 없습니다. 발주가 없으면 「그 밖」을 고르세요.' : '입고를 다 못 받은 발주만 보입니다.'}>
            <Select showSearch optionFilterProp="label" loading={meta.isLoading} onChange={pickPo} placeholder="발주 번호·품번·공급자로 찾기"
              options={d?.po_lines.map((x) => ({ value: x.id, label: `${x.label} · ${x.item} · ${x.supplier} (남은 ${x.remaining}, 납기 ${x.due_on})` }))} />
          </Form.Item>
        )}
        {source === 'wo' && (
          <Form.Item label="작업지시" name="work_order" rules={[{ required: true, message: '작업지시를 고르세요.' }]}
            extra="완료되지 않은 작업지시만 보입니다.">
            <Select showSearch optionFilterProp="label" loading={meta.isLoading} onChange={pickWo} placeholder="작업지시 번호·품번으로 찾기"
              options={d?.work_orders.map((x) => ({ value: x.id, label: `${x.label} · ${x.item} (계획 ${x.qty})` }))} />
          </Form.Item>
        )}
        {source === 'item' && (
          <Form.Item label="품목" name="item" rules={[{ required: true, message: '품목을 고르세요.' }]}>
            <Select showSearch filterOption={false} onSearch={setItemQ} loading={items.isLoading} placeholder="품번·품명으로 찾기"
              onChange={(id: number) => setItemType(items.data?.find((x) => x.id === id)?.item_type ?? '')}
              options={items.data?.map((x) => ({ value: x.id, label: `${x.code} · ${x.name} (${typeLabel(x)})` }))} />
          </Form.Item>
        )}
        {itemType && (
          <Alert style={{ marginBottom: 16 }} type="info" showIcon
            title={INSPECTION[itemType] ? `이 LOT은 등록하면 ${INSPECTION[itemType]} 대기에 올라갑니다.` : '이 품목 구분에는 자동으로 걸리는 검사가 없습니다.'} />
        )}
        <Form.Item label="수량" name="qty" rules={[{ required: true, message: '수량을 입력하세요.' }]}>
          <InputNumber min={0} inputMode="decimal" style={{ width: 200 }} />
        </Form.Item>
        {source !== 'wo' && (
          <>
            <Form.Item label="공급자" name="supplier" extra={source === 'po' ? '발주의 공급자로 채웠습니다.' : '구매 자재면 입력합니다.'}>
              <Input />
            </Form.Item>
            <Form.Item label="공급자 LOT" name="supplier_lot" extra="공급자 라벨의 LOT 번호. 없으면 비웁니다. 이 번호로도 찾을 수 있습니다.">
              <Input />
            </Form.Item>
          </>
        )}
        <Form.Item label="LOT 번호 고르기" extra="칸마다 코드값을 고르면 아래 LOT 번호가 채워집니다. 품목 구분에 맞는 값은 미리 골라 둡니다.">
          <NumberPicker key={saved?.id ?? 0} target="LOT" itemType={itemType} onChange={(p) => p && form.setFieldValue('number', p.number)} />
        </Form.Item>
        <Form.Item label="LOT 번호" name="number" extra="우리 LOT 번호. 비우면 채번 규칙(설정 → 채번 설정, 대상 LOT)대로 자동으로 매깁니다.">
          <Input placeholder={d ? `자동: ${d.numbers[itemType] ?? d.number}` : ''} />
        </Form.Item>
        {err && <Alert style={{ marginBottom: 12 }} type="error" title={err} role="alert" />}
        <Button type="primary" htmlType="submit" size="large" loading={saving}>등록</Button>
      </Form>
    </div>
  )
}
