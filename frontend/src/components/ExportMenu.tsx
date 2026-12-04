import { Button, Dropdown } from 'antd'
import { useLocation, useNavigate } from 'react-router-dom'

/** 목록 주소에 ?export= 값을 붙이거나 바꾼다. */
export const withExport = (url: string, kind: string) => {
  const u = new URL(url, window.location.origin)
  u.searchParams.set('export', kind)
  return u.pathname + u.search
}

/**
 * 「내보내기」: 엑셀(.xlsx) 파일로 받거나 PDF(인쇄 화면에서 「PDF로 저장」)로 낸다.
 * href는 ?export= 가 없는 목록 주소다. 현재 검색·필터가 그대로 담긴다.
 */
export default function ExportMenu({ href }: { href: string }) {
  const nav = useNavigate()
  const loc = useLocation()
  return (
    <Dropdown
      menu={{
        items: [
          { key: 'xlsx', label: '엑셀 (.xlsx)' },
          { key: 'pdf', label: 'PDF' },
        ],
        onClick: ({ key }) => {
          if (key === 'xlsx') {
            const a = document.createElement('a')
            a.href = withExport(href, 'xlsx')
            a.download = ''
            a.click()
          } else nav(`/print/table?u=${encodeURIComponent(withExport(href, 'pdf'))}&back=${encodeURIComponent(loc.pathname + loc.search)}`)
        },
      }}
    >
      <Button>내보내기 ▾</Button>
    </Dropdown>
  )
}
