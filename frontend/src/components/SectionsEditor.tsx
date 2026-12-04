import { Button, Input, Popconfirm, Space, Typography } from 'antd'
import { parseTsv } from '../lib/tsv'

/** 문서 내용의 한 절: 제목 + 글 + (선택) 표. qms/models.py DocumentRevision.sections */
export interface Section { title: string; text: string; columns: string[]; rows: string[][] }

const blank = (): Section => ({ title: '', text: '', columns: [], rows: [] })

/** 읽기 전용: 제목, 글(줄바꿈 그대로), 표 */
export function SectionsView({ sections }: { sections: Section[] }) {
  if (!sections.length) return <Typography.Text type="secondary">아직 적은 내용이 없습니다.</Typography.Text>
  return (
    <div>
      {sections.map((s, i) => (
        <section key={i} style={{ marginBottom: 16 }}>
          <h4 style={{ margin: '0 0 4px' }}>{s.title}</h4>
          {s.text && <div className="doc-body">{s.text}</div>}
          {s.columns.length > 0 && (
            <div style={{ overflowX: 'auto', marginTop: 4 }}>
              <table className="doc-table">
                <thead><tr>{s.columns.map((c, j) => <th key={j}>{c}</th>)}</tr></thead>
                <tbody>
                  {s.rows.map((r, j) => <tr key={j}>{s.columns.map((_, k) => <td key={k}>{r[k] ?? ''}</td>)}</tr>)}
                </tbody>
              </table>
            </div>
          )}
        </section>
      ))}
    </div>
  )
}

/** Form.Item이 value·onChange를 넣어 준다. 절마다 제목·글·표(머리 칸도 직접 고침). 표에는 엑셀 칸을 붙여 넣을 수 있다. */
export default function SectionsEditor({ value, onChange, template }: {
  value?: Section[] | null; onChange?: (v: Section[]) => void; template?: Section[] | null
}) {
  const list = value ?? []
  const put = (i: number, patch: Partial<Section>) => onChange?.(list.map((s, j) => (j === i ? { ...s, ...patch } : s)))
  const move = (i: number, to: number) => {
    const next = [...list]
    next.splice(to, 0, next.splice(i, 1)[0])
    onChange?.(next)
  }
  const setCell = (i: number, r: number, c: number, v: string) => {
    const s = list[i]
    put(i, { rows: s.rows.map((row, j) => {
      if (j !== r) return row
      const next = s.columns.map((_, k) => row[k] ?? '')
      next[c] = v
      return next
    }) })
  }
  // 엑셀에서 복사한 칸(탭·줄바꿈)이면 눌린 칸부터 채우고 모자란 줄은 만든다
  const paste = (i: number, r: number, c: number, text: string) => {
    const grid = parseTsv(text.replace(/\r?\n$/, ''))
    const s = list[i]
    const rows = s.rows.map((row) => s.columns.map((_, k) => row[k] ?? ''))
    grid.forEach((cells, dy) => {
      while (rows.length <= r + dy) rows.push(s.columns.map(() => ''))
      cells.forEach((v, dx) => { if (c + dx < s.columns.length) rows[r + dy][c + dx] = v })
    })
    put(i, { rows })
  }

  return (
    <div style={{ display: 'grid', gap: 16 }}>
      <Space wrap>
        {template && template.length > 0 && (list.length === 0 ? (
          <Button onClick={() => onChange?.(structuredClone(template))}>기본 틀 넣기</Button>
        ) : (
          <Popconfirm title="지금 쓴 내용을 지우고 기본 틀로 바꿉니다." okText="바꾸기" cancelText="취소" onConfirm={() => onChange?.(structuredClone(template))}>
            <Button>기본 틀로 바꾸기</Button>
          </Popconfirm>
        ))}
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          기본 틀: 적용 범위 · 목적 · 용어 · 책임과 권한 · 업무 절차(Process Chart) · 관련 문서·기록. 표는 엑셀에서 복사해 붙여 넣을 수 있습니다.
        </Typography.Text>
      </Space>
      {list.map((s, i) => (
        <div key={i} style={{ border: '1px solid var(--qms-border, #d9d9d9)', borderRadius: 6, padding: 12, display: 'grid', gap: 8 }}>
          <Space.Compact style={{ width: '100%' }}>
            <Input value={s.title} placeholder="절 제목 (예: 1. 적용 범위)" aria-label={`${i + 1}번째 절 제목`} onChange={(ev) => put(i, { title: ev.target.value })} />
            <Button disabled={i === 0} onClick={() => move(i, i - 1)} aria-label={`${i + 1}번째 절 위로`}>위</Button>
            <Button disabled={i === list.length - 1} onClick={() => move(i, i + 1)} aria-label={`${i + 1}번째 절 아래로`}>아래</Button>
            <Popconfirm title="이 절을 지웁니다." okText="지우기" cancelText="취소" onConfirm={() => onChange?.(list.filter((_, j) => j !== i))}>
              <Button danger aria-label={`${i + 1}번째 절 지우기`}>지우기</Button>
            </Popconfirm>
          </Space.Compact>
          <Input.TextArea value={s.text} autoSize={{ minRows: 2, maxRows: 14 }} placeholder="글 (줄바꿈 그대로 나옵니다)" aria-label={`${i + 1}번째 절 글`}
            onChange={(ev) => put(i, { text: ev.target.value })} />
          {s.columns.length > 0 && (
            <div style={{ overflowX: 'auto' }}>
              <table className="doc-table">
                <thead>
                  <tr>
                    {s.columns.map((c, k) => (
                      <th key={k} style={{ minWidth: 120 }}>
                        <Space.Compact style={{ width: '100%' }}>
                          <Input size="small" value={c} placeholder="열 이름" aria-label={`${i + 1}번째 절 ${k + 1}번째 열 이름`}
                            onChange={(ev) => put(i, { columns: s.columns.map((x, m) => (m === k ? ev.target.value : x)) })} />
                          <Button size="small" aria-label={`${i + 1}번째 절 ${k + 1}번째 열 빼기`}
                            onClick={() => put(i, { columns: s.columns.filter((_, m) => m !== k), rows: s.rows.map((r) => r.filter((_, m) => m !== k)) })}>×</Button>
                        </Space.Compact>
                      </th>
                    ))}
                    <th style={{ width: 1 }} />
                  </tr>
                </thead>
                <tbody>
                  {s.rows.map((row, r) => (
                    <tr key={r}>
                      {s.columns.map((_, c) => (
                        <td key={c}>
                          <Input.TextArea autoSize={{ minRows: 1, maxRows: 6 }} variant="borderless" value={row[c] ?? ''}
                            aria-label={`${i + 1}번째 절 ${r + 1}행 ${c + 1}열`}
                            onChange={(ev) => setCell(i, r, c, ev.target.value)}
                            onPaste={(ev) => {
                              const t = ev.clipboardData.getData('text')
                              if (t.includes('\t') || /\r?\n./.test(t)) { ev.preventDefault(); paste(i, r, c, t) }
                            }} />
                        </td>
                      ))}
                      <td><Button size="small" aria-label={`${i + 1}번째 절 ${r + 1}행 빼기`} onClick={() => put(i, { rows: s.rows.filter((_, j) => j !== r) })}>빼기</Button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <Space wrap>
            <Button size="small" onClick={() => put(i, { columns: [...s.columns, ''], rows: s.rows.map((r) => [...s.columns.map((_, k) => r[k] ?? ''), '']) })}>
              + 열 추가
            </Button>
            {s.columns.length > 0 && (
              <Button size="small" onClick={() => put(i, { rows: [...s.rows, s.columns.map(() => '')] })}>+ 줄 추가</Button>
            )}
          </Space>
        </div>
      ))}
      <Button type="dashed" onClick={() => onChange?.([...list, blank()])}>+ 절 추가</Button>
    </div>
  )
}
