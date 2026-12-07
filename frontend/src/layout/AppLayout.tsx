import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, Button, Layout, Menu, Spin, Tabs } from 'antd'
import { useEffect, useState } from 'react'
import { Link, Navigate, Outlet, useLocation, useNavigate } from 'react-router-dom'
import { fetchMe, logout } from '../api/auth'
import { ApiError } from '../api/client'
import CommandPalette from '../components/CommandPalette'
import { getRecent } from '../lib/recent'

// React 경로의 첫 단계 → 모듈 키(core/modules.py). 없는 경로는 기본 플랫폼이라 끌 수 없다.
const ROUTE_MODULE: Record<string, string> = {
  specs: 'qms_inspection',
  plans: 'qms_inspection',
  inspect: 'qms_inspection',
  inspections: 'qms_inspection',
  ledger: 'qms_inspection',
  documents: 'qms_document',
  clauses: 'qms_audit',
  skills: 'qms_training',
  customers: 'qms_customer',
  inventory: 'erp',
  'process-monitor': 'mes',
  flow: 'erp',
  'customer-rules': 'qms_claim',
}

export default function AppLayout() {
  const { pathname, search } = useLocation()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const me = useQuery({ queryKey: ['me'], queryFn: fetchMe })
  // data/brand/logo.* 가 없으면(me.logo) 글자로 보인다 (admin 상단 바와 같다). 파일이 깨졌으면 onError로 글자.
  const [logoBroken, setLogoBroken] = useState(false)
  const logo = me.data?.logo && !logoBroken
  const [palette, setPalette] = useState(false)
  useEffect(() => {
    const on = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); setPalette(true) }
    }
    window.addEventListener('keydown', on)
    return () => window.removeEventListener('keydown', on)
  }, [])

  if (me.isPending) return <Spin fullscreen />
  // 로그인하지 않은 상태(세션 만료 포함)에서 /api/auth/me/ 는 403 이다.
  if (me.error instanceof ApiError && me.error.status === 403) {
    return <Navigate to={'/login?next=' + encodeURIComponent('/app' + pathname + search)} replace />
  }
  if (me.isError) return <Alert type="error" title={me.error.message} showIcon style={{ margin: 16 }} />

  const user = me.data
  // 서버가 API를 막으므로(404 module_inactive) 화면은 안내만 한다.
  const off = user.modules?.[ROUTE_MODULE[pathname.split('/')[1]]] === false
  const go = (href: string) => (href.startsWith('/app/') ? navigate(href.slice(4)) : (location.href = href))
  const flat = user.nav.flatMap((g) => g.items)
  const pathOf = (href: string) => href.split('?')[0]
  const here = '/app' + pathname
  // 지금 화면의 메뉴: 목록 주소가 같거나(조건 무시) 그 아래 상세 화면
  const cur = flat.find((i) => pathOf(i.href) === here)
    ?? flat.filter((i) => here.startsWith(pathOf(i.href) + '/')).sort((a, b) => b.href.length - a.href.length)[0]
  const root = cur?.parent ?? cur?.label
  // 묶인 메뉴(상위 + 하위)는 목록 화면 위에 탭으로 (core/nav.py SUB)
  const family = cur && pathOf(cur.href) === here ? flat.filter((i) => i.label === root || i.parent === root) : []
  const recent = getRecent()
  const items = [
    ...(recent.length ? [{ key: 'recent', label: '최근 본 기록', children: recent.map((r) => ({ key: r.href, label: r.label })) }] : []),
    ...user.nav.map((g) => ({
      key: g.group,
      label: g.group,
      // 묶음 제목을 누르면 묶음 안 목록을 위젯으로 모아 본다(pages/Hub.tsx). 홈·분석 묶음은 제외(서버 NO_HUB)
      ...(g.hub ? { onTitleClick: () => navigate('/hub/' + encodeURIComponent(g.group)) } : {}),
      children: g.items.filter((i) => !i.parent).map((i) => ({ key: i.href, label: i.label })),
    })),
  ]
  const selected = cur ? (flat.find((i) => i.label === cur.parent)?.href ?? cur.href) : here
  const hubOf = pathname.startsWith('/hub/') ? decodeURIComponent(pathname.slice(5)) : ''
  const open = user.nav.filter((g) => g.group === hubOf || g.items.some((i) => i.href === selected)).map((g) => g.group)

  return (
    <Layout style={{ minHeight: '100vh' }}>
      <Layout.Header style={{ display: 'flex', alignItems: 'center', gap: 16, padding: '0 16px' }}>
        <Link to="/todo" style={{ display: 'flex', color: 'inherit' }}>
          {logo ? <img className="shell-brand" src="/brand/logo" alt="QMS+MES" onError={() => setLogoBroken(true)} />
            : <strong style={{ fontSize: 18 }}>QMS+MES</strong>}
        </Link>
        <span style={{ flex: 1 }} />
        <Button aria-label="명령창 열기" onClick={() => setPalette(true)} className="palette-btn">
          검색 (Ctrl+K)
        </Button>
        <span className="hide-sm">{user.name}</span>
        <Button
          onClick={async () => {
            try {
              await logout()
            } catch {
              // 세션이 이미 만료돼 403 이어도 로그인 화면으로 간다.
            } finally {
              queryClient.clear()
              location.href = '/app/login'
            }
          }}
        >
          로그아웃
        </Button>
      </Layout.Header>
      <Layout>
        <Layout.Sider width={280} breakpoint="md" collapsedWidth={0} theme="light">
          <Menu mode="inline" items={items} selectedKeys={[selected]}
            // 항목 전체가 눌리도록 링크 대신 클릭으로 이동한다. 가운데 클릭·새 탭 열기는 포기한다(사내 업무 화면이라 필요 없다).
            onClick={({ key }) => go(key)}
            defaultOpenKeys={['recent', ...(open.length ? open : [user.nav[0]?.group])]} />
        </Layout.Sider>
        <Layout.Content className="shell-content">
          {off ? (
            <Alert type="info" showIcon title="비활성 모듈" description="이 화면이 속한 모듈이 꺼져 있습니다. 시스템 관리자에게 문의하세요." />
          ) : (
            <>
              {family.length > 1 && (
                <Tabs className="menu-tabs" activeKey={cur!.href} onChange={go}
                  items={family.map((i) => ({ key: i.href, label: i.label }))} />
              )}
              <Outlet />
            </>
          )}
        </Layout.Content>
      </Layout>
      <CommandPalette open={palette} onClose={() => setPalette(false)} />
    </Layout>
  )
}
