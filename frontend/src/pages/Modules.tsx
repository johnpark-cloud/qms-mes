import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, Switch, Table, Tag, Typography, message } from 'antd'
import { useState } from 'react'
import { ApiError, api } from '../api/client'

// core/api/screens.py ModuleSettingsView, core/modules.py GROUPS
interface Row { key: string; name: string; enabled: boolean; requires: string[]; changed_by: string; changed_at: string | null }
interface Group { key: string; area: string; name: string; desc: string; modules: string[]; state: 'on' | 'off' | 'partial' }
interface Data { groups: Group[]; rows: Row[] }
interface Line { key: string; name: string; desc?: string; on: boolean; partial?: boolean; group?: boolean; requires?: string[];
  changed?: string; children?: Line[] }

/** 모듈 설정(시스템 관리자): 솔루션(MES·QMS·ERP…) 단위로 켜고 끈다. 펼치면 안쪽 모듈을 따로 켜고 끈다. 규칙 검사는 서버. */
export default function Modules() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['modules'], queryFn: () => api<Data>('/api/core/modules/') })
  const [busy, setBusy] = useState('')
  const [err, setErr] = useState('')
  const toggle = async (l: Line, enabled: boolean) => {
    setBusy(l.key)
    setErr('')
    try {
      const body = l.group ? { group: l.key.slice(2), enabled } : { key: l.key, enabled }
      await api('/api/core/modules/', { method: 'POST', body: JSON.stringify(body) })
      message.success(`${l.name} ${enabled ? '켰습니다' : '껐습니다'}.`)
      await qc.invalidateQueries()
    } catch (e) {
      setErr(e instanceof ApiError ? e.detail : '바꾸지 못했습니다.')
    } finally {
      setBusy('')
    }
  }
  const rows = new Map((q.data?.rows ?? []).map((r) => [r.key, r]))
  const changed = (r?: Row) => (r?.changed_at ? `${r.changed_by} · ${r.changed_at.slice(0, 16).replace('T', ' ')}` : '')
  // 일부만 켜진 솔루션은 꺼짐으로 보이고, 누르면 모두 켠다
  const lines = (area: string): Line[] => (q.data?.groups ?? []).filter((g) => g.area === area).map((g) => {
    const mods = g.modules.map((k) => rows.get(k)).filter((r): r is Row => !!r)
    return { key: `g:${g.key}`, name: g.name, desc: g.desc, on: g.state === 'on', partial: g.state === 'partial', group: true,
      requires: mods.length === 1 ? mods[0].requires : undefined, changed: mods.length === 1 ? changed(mods[0]) : '',
      children: mods.length > 1 ? mods.map((r) => ({ key: r.key, name: r.name, on: r.enabled, requires: r.requires, changed: changed(r) })) : undefined }
  })
  const areas = [...new Set((q.data?.groups ?? []).map((g) => g.area))]
  return (
    <div style={{ maxWidth: 960 }}>
      <h1 className="page-title">모듈 설정</h1>
      <Typography.Paragraph type="secondary">
        솔루션 단위로 켜고 끕니다. 끈 솔루션은 메뉴·화면이 닫히고, 기록은 지워지지 않으며 인터록 같은 업무 규칙은 그대로 동작합니다.
        안쪽 모듈만 따로 끄려면 줄 왼쪽 ＋를 눌러 펼칩니다. 홈·LOT·부적합·기준정보는 끌 수 없습니다.
      </Typography.Paragraph>
      {(q.error || err) && <Alert type="error" showIcon style={{ marginBottom: 16 }} title={err || (q.error instanceof ApiError ? q.error.detail : '불러오지 못했습니다.')} />}
      {(areas.length ? areas : ['']).map((area) => (
        <div key={area} style={{ marginBottom: 24 }}>
          {area && <Typography.Title level={5}>{area}</Typography.Title>}
          <Table<Line> rowKey="key" size="small" pagination={false} loading={q.isLoading} dataSource={lines(area)} columns={[
            { title: '솔루션 · 모듈', dataIndex: 'name', render: (v: string, l) => (l.group
              ? <span><b>{v}</b> {l.partial && <Tag color="orange">일부 꺼짐</Tag>}<br /><Typography.Text type="secondary">{l.desc}</Typography.Text></span>
              : v) },
            { title: '켜짐', dataIndex: 'on', width: 80,
              render: (v: boolean, l) => <Switch aria-label={`${l.name} 켜짐`} checked={v} loading={busy === l.key} onChange={(on) => toggle(l, on)} /> },
            { title: '먼저 켜야 하는 모듈', dataIndex: 'requires', render: (v?: string[]) => v?.join(', ') || '' },
            { title: '마지막 변경', dataIndex: 'changed', render: (v?: string) => v || '' },
          ]} />
        </div>
      ))}
    </div>
  )
}
