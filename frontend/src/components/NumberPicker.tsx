import { useQuery } from '@tanstack/react-query'
import { Alert, Select, Space } from 'antd'
import { useEffect, useState } from 'react'
import { api } from '../api/client'
import type { NumberOption, NumberPart, NumberRuleOptions } from '../api/master'

export type NumberTarget = 'ITEM' | 'DOC' | 'FORM' | 'LOT'
export interface Picked { rule: number; values: string[]; number: string; item_type: string }

/** 번호판: 자리별 칸(코드 묶음·다른 번호·날짜·일련번호·글자)과 그 아래 자리 이름. 번호가 있으면 칸마다 잘라 보인다 */
export function Plate({ parts, number, chosen }: { parts: NumberPart[]; number?: string; chosen?: (string | undefined)[] }) {
  const sum = parts.reduce((n, p) => n + (p.kind === 'text' ? p.text.length : p.width ?? 0), 0)
  const cut = number && number.length === sum
  let at = 0
  let f = 0
  return (
    <div className="plate" data-testid="number-plate">
      {parts.map((p, i) => {
        const w = p.kind === 'text' ? p.text.length : p.width ?? 0
        const piece = cut ? number!.slice(at, at + w) : p.kind === 'text' ? p.text
          : (p.kind === 'code' || p.kind === 'ref') ? chosen?.[f] ?? '?'.repeat(w || 1) : (p.kind === 'serial' ? '0' : '#').repeat(w || 1)
        at += w
        if (p.kind === 'code' || p.kind === 'ref') f += 1
        return (
          <span key={i} className={`plate-cell plate-${p.kind}`}>
            <b>{piece}</b>
            <small>{p.kind === 'text' ? ' ' : p.label}</small>
          </span>
        )
      })}
    </div>
  )
}

/** 채번 규칙의 칸마다 등록된 코드값을 드롭다운으로 골라 번호를 만든다(core/api/master.py NumberOptionsView).
 *  번호는 미리 보기일 뿐, 저장할 때 서버가 겹침을 다시 막는다. LOT은 품목 구분(itemType)에 맞는 규칙·값을 먼저 고른다 */
export default function NumberPicker({ target, itemType, onChange }:
  { target: NumberTarget; itemType?: string; onChange: (p: Picked | null) => void }) {
  const q = useQuery({ queryKey: ['numbering-options', target], queryFn: () => api<{ rules: NumberRuleOptions[] }>(`/api/core/numbering/options/?target=${target}`) })
  const rules = (q.data?.rules ?? []).filter((r) => target !== 'LOT' || !r.item_type || !itemType || r.item_type === itemType)
    .sort((a, b) => Number(!!itemType && b.item_type === itemType) - Number(!!itemType && a.item_type === itemType))
  const [ruleId, setRuleId] = useState<number | undefined>()
  const [values, setValues] = useState<(string | undefined)[]>([])
  const [preview, setPreview] = useState<{ number: string; item_type: string } | null>(null)
  const [err, setErr] = useState('')
  const rule = rules.find((r) => r.id === ruleId) ?? rules[0]

  // 규칙이 바뀌면(품목 구분이 바뀌어도) 처음부터: 구분이 같은 코드값이 있으면 미리 고른다
  useEffect(() => {
    if (!rule) return
    setRuleId(rule.id)
    setValues(rule.fields.map((fd) => (fd.parent == null && itemType ? fd.options.find((o) => o.item_type === itemType)?.code : undefined)))
  }, [rule?.id, itemType]) // eslint-disable-line react-hooks/exhaustive-deps

  const full = !!rule && rule.fields.every((_, i) => values[i])
  useEffect(() => {
    setPreview(null)
    setErr('')
    if (!rule || !full) {
      onChange(null)
      return
    }
    let stale = false
    const qs = values.map((x) => `&v=${encodeURIComponent(x!)}`).join('')
    api<{ number: string; item_type: string }>(`/api/core/numbering/preview/?target=${target}&rule=${rule.id}${qs}`)
      .then((r) => {
        if (stale) return
        setPreview(r)
        onChange({ rule: rule.id, values: values as string[], ...r })
      })
      .catch((e) => {
        if (stale) return
        setErr(e instanceof Error ? e.message : '번호를 만들지 못했습니다.')
        onChange(null)
      })
    return () => {
      stale = true
    }
  }, [rule?.id, full, values.join('|')]) // eslint-disable-line react-hooks/exhaustive-deps

  if (q.isLoading) return null
  if (q.error) return <Alert type="error" title="번호 규칙을 불러오지 못했습니다." />
  if (!rule) return <Alert type="info" title="쓸 수 있는 채번 규칙이 없습니다. 설정 → 채번 설정에서 만드세요." />

  // 코드가 부모마다 되풀이되므로 고른 옵션은 부모 사슬을 따라 찾는다
  const chosen = (i: number): NumberOption | undefined => {
    const fd = rule.fields[i]
    const p = fd.parent == null ? undefined : chosen(fd.parent)
    return fd.options.find((o) => o.code === values[i] && (fd.parent == null || o.parent_id === p?.id))
  }
  const optionsOf = (i: number) => {
    const fd = rule.fields[i]
    const parent = fd.parent == null ? undefined : chosen(fd.parent)
    return fd.options
      .filter((o) => fd.parent == null || (parent !== undefined && o.parent_id === parent.id))
      .map((o) => ({ value: o.code, label: `${o.code} ${o.name}` }))
  }
  // 고른 칸의 하위 칸(부모가 이 칸인 것)만 비운다
  const pick = (i: number, v: string) => setValues((p) => {
    const n = [...p]
    n[i] = v
    const clear = (j: number) => rule.fields.forEach((fd, k) => {
      if (fd.parent === j) {
        n[k] = undefined
        clear(k)
      }
    })
    clear(i)
    return n
  })

  return (
    <div className="number-picker">
      <Space wrap style={{ marginBottom: 8 }}>
        {rules.length > 1 && (
          <Select aria-label="규칙" style={{ minWidth: 160 }} value={rule.id}
            options={rules.map((r) => ({ value: r.id, label: r.name }))} onChange={setRuleId} />
        )}
        {rule.fields.map((fd, i) => (
          <Select key={`${rule.id}-${i}`} aria-label={fd.label} style={{ minWidth: 150 }} showSearch={{ optionFilterProp: 'label' }}
            placeholder={`${fd.label} 선택`} value={values[i]} options={optionsOf(i)} onChange={(v) => pick(i, v)} />
        ))}
      </Space>
      <Plate parts={rule.parts} number={preview?.number} chosen={values} />
      {preview && <div data-testid="number-preview" className="number-next">다음 번호: <b>{preview.number}</b> (저장할 때 확정)</div>}
      {err && <Alert type="error" title={err} />}
    </div>
  )
}
