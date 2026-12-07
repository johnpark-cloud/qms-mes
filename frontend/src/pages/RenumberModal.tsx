import { Alert, Button, Input, Modal, Space, Table, Typography } from 'antd'
import { useEffect, useState } from 'react'
import { api } from '../api/client'

/** 「번호 일괄 바꾸기」: 규칙 모양이 아닌 옛 번호를 이 규칙대로 다시 매긴다(core/renumber.py).
 *  미리보기는 저장하지 않는다. 적용은 비밀번호를 다시 넣으면 서버가 먼저 백업하고, 한 줄이라도 틀리면 아무것도 바꾸지 않는다 */
interface Row { old: string; new: string; memo: string }

export default function RenumberModal({ rule, onClose }: { rule: { id: number; name: string }; onClose: () => void }) {
  const [rows, setRows] = useState<Row[] | null>(null)
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState<{ type: 'success' | 'error'; text: string } | null>(null)
  const url = `/api/core/numbering/${rule.id}/renumber/`

  const preview = async () => {
    setBusy(true); setMsg(null)
    try {
      setRows((await api<{ rows: Row[] }>(url, { method: 'POST', body: JSON.stringify({ mode: 'plan' }) })).rows)
    } catch (e) {
      setMsg({ type: 'error', text: e instanceof Error ? e.message : '미리보기를 만들지 못했습니다.' })
    } finally { setBusy(false) }
  }
  useEffect(() => { void preview() }, []) // eslint-disable-line react-hooks/exhaustive-deps

  const todo = (rows ?? []).filter((r) => r.new.trim())
  const apply = () => Modal.confirm({
    title: `${todo.length}건의 번호를 바꿀까요?`,
    content: '먼저 DB를 백업합니다. 옛 번호는 각 기록의 변경 이력에 남습니다.',
    okText: '바꾸기', cancelText: '그만두기',
    onOk: async () => {
      setMsg(null)
      try {
        const r = await api<{ changed: number; backup: string }>(url, { method: 'POST', body: JSON.stringify({ mode: 'apply', rows: todo, password }) })
        setMsg({ type: 'success', text: `${r.changed}건을 바꿨습니다. 바꾸기 전 백업: ${r.backup}` })
        setRows([]); setPassword('')
      } catch (e) {
        setMsg({ type: 'error', text: e instanceof Error ? e.message : '바꾸지 못했습니다.' })
      }
    },
  })

  const edit = (old: string, v: string) => setRows((p) => p && p.map((r) => (r.old === old ? { ...r, new: v } : r)))
  return (
    <Modal open title={`번호 일괄 바꾸기 — ${rule.name}`} width={760} onCancel={onClose} footer={null} destroyOnHidden>
      <Typography.Paragraph type="secondary">
        이 규칙 모양이 아닌 지금 번호를 규칙대로 다시 매긴 목록입니다. 새 번호는 고칠 수 있고, 비우면 그 줄은 바꾸지 않습니다.
      </Typography.Paragraph>
      {msg && <Alert style={{ marginBottom: 12, whiteSpace: 'pre-line' }} type={msg.type} showIcon title={msg.text} />}
      <Table<Row> size="small" rowKey="old" loading={busy} dataSource={rows ?? []} pagination={{ pageSize: 50, hideOnSinglePage: true }}
        locale={{ emptyText: '바꿀 번호가 없습니다. 모두 이 규칙 모양입니다.' }}
        columns={[
          { title: '지금 번호', dataIndex: 'old' },
          { title: '새 번호', dataIndex: 'new', render: (v: string, r) => <Input aria-label="새 번호" size="small" value={v} onChange={(e) => edit(r.old, e.target.value)} /> },
          { title: '메모', dataIndex: 'memo', render: (v: string) => <Typography.Text type="warning">{v}</Typography.Text> },
        ]} />
      {todo.length > 0 && (
        <Space wrap style={{ marginTop: 12 }}>
          <Input.Password aria-label="비밀번호" placeholder="내 비밀번호 (확인용)" autoComplete="current-password" value={password}
            onChange={(e) => setPassword(e.target.value)} style={{ width: 220 }} />
          <Button type="primary" danger disabled={!password} onClick={apply}>{todo.length}건 바꾸기</Button>
        </Space>
      )}
    </Modal>
  )
}
