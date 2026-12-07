import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, Button, Collapse, Input, InputNumber, Popover, Segmented, Select, Space, Tag } from 'antd'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { fetchMe } from '../api/auth'
import { ApiError, api } from '../api/client'
import type { NumberPart, NumberRuleOptions } from '../api/master'
import { Plate, type NumberTarget } from '../components/NumberPicker'
import RenumberModal from './RenumberModal'

interface Group { name: string; width: number; has_parent: boolean; values: { code: string; name: string }[] }
interface Blocks { groups: Group[]; rules: { name: string; target: NumberTarget }[] }
type Block =
  | { kind: 'code'; group: string; only: string[] }
  | { kind: 'ref'; rule: string; target: NumberTarget; tail: number }
  | { kind: 'date' }
  | { kind: 'text'; text: string }

const TARGETS: { value: NumberTarget; label: string }[] = [
  { value: 'ITEM', label: '품번' }, { value: 'DOC', label: '문서 번호' }, { value: 'FORM', label: '양식 번호' }, { value: 'LOT', label: 'LOT 번호' },
]
const REF_HEAD: Record<NumberTarget, string> = { ITEM: '품번', DOC: '문서', FORM: '양식', LOT: '' }
const ITEM_TYPES = [{ value: '', label: '모든 품목' }, { value: 'RAW', label: '원자재' }, { value: 'SEMI', label: '반제품' }, { value: 'FIN', label: '완제품' }]

// 블록 → 틀 글(core/numbering.py parse_pattern 문법). 일련번호는 늘 맨 끝 하나라 따로 붙인다
function toPattern(blocks: Block[], serial: number) {
  return blocks.map((b) => b.kind === 'code' ? `{${b.group}${b.only.length ? ':' + b.only.join(',') : ''}}`
    : b.kind === 'ref' ? `{${REF_HEAD[b.target]}:${b.rule}${b.tail ? ':뒤' + b.tail : ''}}`
      : b.kind === 'date' ? '{날짜}' : b.text).join('') + `{일련${serial}}`
}

// 틀 글 → 블록(고치기). 블록으로 못 나타내면 null(직접 입력으로 연다)
const HEAD_TARGET: Record<string, NumberTarget> = { 품번: 'ITEM', 문서: 'DOC', 양식: 'FORM' }
function fromPattern(pattern: string): { blocks: Block[]; serial: number } | null {
  const blocks: Block[] = []
  let serial = 0
  for (const m of pattern.matchAll(/\{([^}]*)\}|[^{}]+/g)) {
    if (serial) return null // 일련번호는 맨 끝에만
    const inner = m[1]
    if (inner === undefined) { blocks.push({ kind: 'text', text: m[0] }); continue }
    const parts = inner.split(':')
    const s = /^일련(\d)$/.exec(inner)
    if (s) serial = Number(s[1])
    else if (inner === '날짜') blocks.push({ kind: 'date' })
    else if (HEAD_TARGET[parts[0]] && parts[1]) {
      const tail = /^뒤(\d+)$/.exec(parts[2] ?? '')
      if (parts[2] && !tail) return null
      blocks.push({ kind: 'ref', rule: parts[1], target: HEAD_TARGET[parts[0]], tail: tail ? Number(tail[1]) : 0 })
    } else if (parts.length <= 2) blocks.push({ kind: 'code', group: parts[0], only: parts[1] ? parts[1].split(',') : [] })
    else return null
  }
  return serial ? { blocks, serial } : null
}

const blockLabel = (b: Block) => b.kind === 'code' ? `${b.group}${b.only.length ? ` (${b.only.join(',')})` : ''}`
  : b.kind === 'ref' ? `${REF_HEAD[b.target]} "${b.rule}"${b.tail ? ` 뒤 ${b.tail}자리` : ''}` : b.kind === 'date' ? '날짜 YYMMDD' : `글자 "${b.text}"`

/** 채번 설정: 등록된 코드 묶음·다른 번호·날짜·글자 블록을 차례로 눌러 규칙을 만든다. 틀 글은 "직접 입력"에 숨긴다.
 *  저장은 범용 기록 API(core.numberrule)로 해서 모델 검사(clean)를 그대로 거친다 */
export default function NumberingPage() {
  const qc = useQueryClient()
  const [target, setTarget] = useState<NumberTarget>('LOT')
  const [name, setName] = useState('')
  const [itemType, setItemType] = useState('')
  const [blocks, setBlocks] = useState<Block[]>([])
  const [serial, setSerial] = useState(3)
  const [manual, setManual] = useState<string | null>(null)
  const [msg, setMsg] = useState<{ type: 'success' | 'error'; text: string } | null>(null)
  const [textDraft, setTextDraft] = useState('-')
  const [only, setOnly] = useState<Record<string, string[]>>({})
  const [editing, setEditing] = useState<{ id: number; name: string; version: unknown } | null>(null)
  const [renumbering, setRenumbering] = useState<{ id: number; name: string } | null>(null)
  const me = useQuery({ queryKey: ['me'], queryFn: fetchMe, staleTime: Infinity }).data

  const meta = useQuery({ queryKey: ['numbering-blocks'], queryFn: () => api<Blocks>('/api/core/numbering/blocks/') })
  const list = useQuery({ queryKey: ['numbering-options', target], queryFn: () => api<{ rules: NumberRuleOptions[] }>(`/api/core/numbering/options/?target=${target}`) })
  const pattern = manual ?? toPattern(blocks, serial)
  const sample = useQuery({
    queryKey: ['numbering-sample', target, pattern],
    queryFn: () => api<{ number: string; plate: NumberPart[] }>(`/api/core/numbering/sample/?target=${target}&pattern=${encodeURIComponent(pattern)}`),
    enabled: manual !== null ? !!manual : blocks.length > 0, retry: false,
  })

  const groups = meta.data?.groups ?? []
  const hasPresets = ['기본 품번', '기본 문서', '기본 양식', '기본 LOT'].every((n) => meta.data?.rules.some((r) => r.name === n))
  const add = (b: Block) => { setBlocks((p) => [...p, b]); setManual(null) }
  const reset = () => { setName(''); setItemType(''); setBlocks([]); setSerial(3); setManual(null); setEditing(null) }
  const changeTarget = (t: NumberTarget) => { setTarget(t); reset(); setMsg(null) }
  // 지금 규칙을 위 칸으로 불러와 블록으로 고친다. 저장된 규칙의 이름·틀은 잠겨 있으므로(NumberRule.clean) 서버가
  // 새 규칙을 만들고 옛 규칙을 사용 중지한다(/replace/). 동시 수정은 version으로 막는다
  const edit = async (r: NumberRuleOptions) => {
    setMsg(null)
    const d = await api<{ version: unknown }>(`/api/records/core.numberrule/${r.id}/`)
    const parsed = fromPattern(r.pattern)
    setName(r.name); setItemType(r.item_type)
    if (parsed) { setBlocks(parsed.blocks); setSerial(parsed.serial); setManual(null) } else { setBlocks([]); setManual(r.pattern) }
    setEditing({ id: r.id, name: r.name, version: d.version })
    window.scrollTo({ top: 0, behavior: 'smooth' })
  }

  const save = async () => {
    setMsg(null)
    try {
      const values = { name, pattern, item_type: target === 'LOT' ? itemType : '' }
      if (editing) {
        const r = await api<{ name: string; replaced: boolean }>(`/api/core/numbering/${editing.id}/replace/`, { method: 'POST', body: JSON.stringify({ ...values, version: editing.version }) })
        setMsg({ type: 'success', text: r.replaced
          ? `새 규칙 "${r.name}"으로 바꾸고 옛 규칙 "${editing.name}"은 사용 중지했습니다. 이미 매긴 번호는 그대로입니다.`
          : `규칙 "${r.name}"을 고쳤습니다.` })
      } else {
        await api('/api/records/core.numberrule/', { method: 'POST', body: JSON.stringify({ values: { ...values, target } }) })
        setMsg({ type: 'success', text: `규칙 "${name}"을 만들었습니다. 이제 ${TARGETS.find((x) => x.value === target)?.label} 고르기에 나옵니다.` })
      }
      reset()
      qc.invalidateQueries({ queryKey: ['numbering-options'] })
      qc.invalidateQueries({ queryKey: ['numbering-blocks'] })
    } catch (e) {
      const text = e instanceof ApiError && Object.keys(e.fields).length ? Object.values(e.fields).flat().join(' ') : e instanceof Error ? e.message : '저장하지 못했습니다.'
      setMsg({ type: 'error', text })
    }
  }

  const presets = async () => {
    setMsg(null)
    try {
      const r = await api<{ made: string[] }>('/api/core/numbering/presets/', { method: 'POST' })
      setMsg({ type: 'success', text: r.made.length ? `넣었습니다: ${r.made.join(', ')}` : '기본 규칙이 이미 모두 있습니다.' })
      qc.invalidateQueries({ queryKey: ['numbering-options'] })
      qc.invalidateQueries({ queryKey: ['numbering-blocks'] })
    } catch (e) {
      setMsg({ type: 'error', text: e instanceof Error ? e.message : '넣지 못했습니다.' })
    }
  }

  const codeButton = (g: Group) => {
    const values = [...new Map(g.values.map((v) => [v.code, v])).values()]
    return (
      <Popover key={g.name} trigger="click" title={`${g.name} (${g.width}자리)`} content={
        <Space orientation="vertical" style={{ width: 260 }}>
          <Select mode="multiple" allowClear placeholder="모든 코드값 (거를 때만 고르세요)" style={{ width: '100%' }}
            options={values.map((v) => ({ value: v.code, label: `${v.code} ${v.name}` }))} value={only[g.name] ?? []}
            onChange={(v) => setOnly((p) => ({ ...p, [g.name]: v }))} />
          <Button type="primary" size="small" onClick={() => add({ kind: 'code', group: g.name, only: only[g.name] ?? [] })}>넣기</Button>
        </Space>
      }>
        <Button>{g.name} <small style={{ opacity: 0.6 }}>{g.width}자리</small></Button>
      </Popover>
    )
  }

  const refRules = (meta.data?.rules ?? []).filter((r) => r.target !== 'LOT' && r.target !== target)
  const refButton = (
    <Popover trigger="click" title="다른 번호 끼우기" content={
      <Space orientation="vertical" style={{ width: 260 }}>
        <span>예: 양식 번호 = 문서 번호 + 일련</span>
        <Select placeholder="규칙" value={null} style={{ width: '100%' }} options={refRules.map((r) => ({ value: r.name, label: `${REF_HEAD[r.target]} — ${r.name}` }))}
          onChange={(v) => { const r = refRules.find((x) => x.name === v); if (r) add({ kind: 'ref', rule: r.name, target: r.target, tail: 0 }) }} />
      </Space>
    }>
      <Button>다른 번호</Button>
    </Popover>
  )

  return (
    <div style={{ maxWidth: 900 }}>
      <h1 className="page-title">채번 설정</h1>
      <p className="muted">번호를 무엇으로 나눌지 블록을 차례로 누르면 규칙이 됩니다. 블록 값(코드값)은 위 탭 「채번 코드값」에서 더합니다.</p>
      {!hasPresets && <Alert style={{ marginBottom: 16, wordBreak: 'keep-all' }} type="info" title={<>처음이면 <Button size="small" onClick={presets}>기본 규칙 넣기</Button> 를 누르세요.
        품번 1ZZ001 · 문서 PQ-01 · 양식 PQ-01-01 · LOT R261205001 꼴 규칙과 코드값을 없는 것만 넣습니다.</>} />}

      <Space orientation="vertical" size="middle" style={{ width: '100%' }}>
        <Segmented value={target} options={TARGETS} onChange={(v) => changeTarget(v as NumberTarget)} />

        <div className="number-box">
          <div className="number-box-title">{editing ? <>규칙 고치기 <Button size="small" onClick={reset}>취소하고 새 규칙</Button></> : '새 규칙'}</div>
          <Space wrap style={{ marginBottom: 8 }}>
            <Input aria-label="규칙 이름" placeholder="규칙 이름 (예: 원자재 LOT)" value={name} onChange={(e) => setName(e.target.value)} style={{ width: 220 }} />
            {target === 'LOT' && <Select aria-label="품목 구분" value={itemType} options={ITEM_TYPES} onChange={setItemType} style={{ width: 130 }} />}
          </Space>
          <div className="block-bar">
            {groups.map(codeButton)}
            {target !== 'LOT' && refButton}
            {target === 'LOT' && <Button onClick={() => add({ kind: 'date' })}>날짜</Button>}
            <Popover trigger="click" title="고정 글자" content={
              <Space><Input value={textDraft} maxLength={5} onChange={(e) => setTextDraft(e.target.value)} style={{ width: 80 }} />
                <Button size="small" type="primary" disabled={!textDraft} onClick={() => add({ kind: 'text', text: textDraft })}>넣기</Button></Space>
            }>
              <Button>글자 (- 등)</Button>
            </Popover>
            <span>일련번호 <InputNumber aria-label="일련 자릿수" min={1} max={5} value={serial} onChange={(v) => { setSerial(v ?? 3); setManual(null) }} style={{ width: 60 }} />자리</span>
          </div>
          {blocks.length > 0 && manual === null && (
            <div style={{ margin: '8px 0' }}>
              {blocks.map((b, i) => <Tag key={i} closable onClose={(e) => { e.preventDefault(); setBlocks((p) => p.filter((_, j) => j !== i)) }}>{blockLabel(b)}</Tag>)}
              <Tag>일련 {serial}자리</Tag>
            </div>
          )}
          {sample.data && <Plate parts={sample.data.plate} number={sample.data.number} />}
          {sample.data && <div className="number-next">예: <b>{sample.data.number}</b></div>}
          {sample.error && <Alert type="warning" title={sample.error.message} />}
          <Collapse ghost size="small" items={[{
            key: 'raw', label: '직접 입력 (고급)', children: (
              <Input aria-label="틀" value={pattern} onChange={(e) => setManual(e.target.value)} placeholder="{묶음}{날짜}{일련3}" />
            ),
          }]} />
          <Button type="primary" disabled={!name || !sample.data} onClick={save}>{editing ? '고친 규칙 저장' : '규칙 저장'}</Button>
          {msg && <Alert style={{ marginTop: 8 }} type={msg.type} title={msg.text} />}
        </div>

        <div>
          <h3>지금 쓰는 {TARGETS.find((x) => x.value === target)?.label} 규칙</h3>
          {list.data?.rules.length === 0 && <span className="muted">아직 없습니다.</span>}
          {list.data?.rules.map((r) => (
            <div key={r.id} style={{ marginBottom: 12 }}>
              <Link to={`/r/core/numberrule/${r.id}`}>{r.name}</Link> <Button size="small" onClick={() => edit(r)}>고치기</Button>{' '}
              {me?.is_superuser && <Button size="small" onClick={() => setRenumbering(r)}>번호 일괄 바꾸기</Button>} <span className="muted">{r.item_type && `· ${ITEM_TYPES.find((x) => x.value === r.item_type)?.label}`} · {r.pattern}</span>
              <Plate parts={r.parts} />
            </div>
          ))}
        </div>
      </Space>
      {renumbering && <RenumberModal rule={renumbering} onClose={() => setRenumbering(null)} />}
    </div>
  )
}
