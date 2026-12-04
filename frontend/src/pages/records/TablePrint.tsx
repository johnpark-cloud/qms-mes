import { Alert } from 'antd'
import { useSearchParams } from 'react-router-dom'
import PrintPage from '../../components/PrintPage'

// 목록·관리대장의 「내보내기 → PDF」: 서버가 만든 문서(?export=pdf)를 인쇄 화면으로 보여 준다.
export default function TablePrint() {
  const [sp] = useSearchParams()
  const u = sp.get('u') ?? ''
  const back = sp.get('back') ?? '/'
  if (!u.startsWith('/api/') || u.startsWith('//')) return <Alert type="error" title="내보낼 목록 주소가 올바르지 않습니다." />
  return <PrintPage docUrl={u} backTo={back.startsWith('/') && !back.startsWith('//') ? back : '/'} queryKey={['table-print', u]} />
}
