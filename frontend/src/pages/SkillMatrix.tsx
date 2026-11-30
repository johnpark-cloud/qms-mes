import { Button, Empty, Space, Table, Tag, Typography } from 'antd'
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { api } from '../api/client'

interface Cell { level: number; expired: boolean }
interface Row { employee: string; cells: Record<string, Cell> }
interface Matrix { columns: string[]; rows: Row[] }

// qms Competency.LEVEL_CHOICES 순서
const LEVELS: Record<number, [string, string]> = {
  1: ['교육 중', 'default'], 2: ['감독하에 작업', 'gold'], 3: ['단독 작업', 'blue'], 4: ['교육 가능', 'green'],
}

// 교육·역량(H3, IATF 7.2.1): 작업자 × 공정·기술. 칸마다 가장 최근 평가 수준, 유효기한이 지나면 빨간 「만료」.
export default function SkillMatrix() {
  const { data, isLoading } = useQuery({ queryKey: ['skill-matrix'], queryFn: () => api<Matrix>('/api/qms/training/matrix/') })
  const cols = data?.columns ?? []
  return (
    <div>
      <h1 className="page-title">역량 매트릭스</h1>
      <Typography.Paragraph type="secondary">
        누가 어느 공정을 혼자 할 수 있는지 한눈에 봅니다. 칸은 가장 최근 역량 평가의 수준(1 교육 중 · 2 감독하에 작업 · 3 단독 작업 · 4 교육 가능)이고, 유효기한이 지나면 「만료」로 다시 평가해야 합니다. 빈 칸은 평가 기록이 없는 공정입니다.
      </Typography.Paragraph>
      <Space wrap style={{ marginBottom: 12 }}>
        <Link to="/r/qms/competency/new"><Button type="primary">역량 평가 추가</Button></Link>
        <Link to="/r/qms/training/new"><Button>교육 등록</Button></Link>
        <Link to="/r/qms/training"><Button>교육 이력</Button></Link>
        <Link to="/r/qms/competency?tab=soon"><Button>만료 임박 평가</Button></Link>
      </Space>
      <Table<Row>
        rowKey="employee"
        size="small"
        loading={isLoading}
        pagination={false}
        scroll={{ x: 'max-content' }}
        dataSource={data?.rows ?? []}
        locale={{ emptyText: <Empty description="역량 평가가 없습니다. 「역량 평가 추가」로 작업자별 공정 수준을 적어 주세요." /> }}
        columns={[
          { title: '작업자', dataIndex: 'employee', fixed: 'left' },
          ...cols.map((c) => ({
            title: c,
            key: c,
            render: (_: unknown, r: Row) => {
              const cell = r.cells[c]
              if (!cell) return null
              const [label, color] = LEVELS[cell.level] ?? [String(cell.level), 'default']
              return cell.expired
                ? <Tag color="red">{cell.level} 만료</Tag>
                : <Tag color={color}>{cell.level} {label}</Tag>
            },
          })),
        ]}
      />
    </div>
  )
}
