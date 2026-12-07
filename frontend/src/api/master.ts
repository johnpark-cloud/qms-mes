import type { Option } from './specs'

// 품번·표 화면 API 응답 모양. core/api/master.py 의 _row·_detail·TableView._out 와 같다.
export interface ItemRow {
  id: number
  code: string
  name: string
  item_type: string
  item_type_display: string
  project: string
  bom_count: number
  routing_count: number
  code_parts: string
}

export interface ItemDetail {
  id: number
  title: string
  code: string
  code_parts: string
  name: string
  item_type: string
  project: number | null
  revision: string
  project_options: Option[]
  version: string | number
  editable: boolean
  can_delete_rows: { bom: boolean; routing: boolean }
  bom: { id: number; component: number; qty: string }[]
  routing: { id: number; seq: number; process: number; equipment: number | null; std_minutes: string }[]
  equipment_options: (Option & { process: number | null })[]
  checks: Record<string, { plan: number; characteristic: string; special: string }[]> // 공정 id → 관리계획서 검사 항목
  item_options: Option[]
  process_options: Option[]
  type_options: Option[]
}

export interface TableData {
  version: string | number
  editable: boolean
  can_delete: boolean
  rows: ({ id: number } & Record<string, string | number | null>)[]
  options?: Record<string, Option[]> // fk 칸의 고르는 목록
}

// core/api/master.py numbering/options 응답. 규칙 기반 자동 품번 등록 창이 쓴다.
export interface NumberOption {
  id?: number
  code: string
  name: string
  item_type?: string
  parent_id?: number | null
}
export interface NumberField {
  kind: 'code' | 'ref'
  label: string
  parent: number | null
  options: NumberOption[]
}
// 번호판 칸(core/numbering.py plate): 글자·코드 묶음·다른 번호·날짜·일련번호
export interface NumberPart {
  kind: 'text' | 'code' | 'ref' | 'date' | 'serial'
  text: string
  label: string
  width: number | null
}
export interface NumberRuleOptions {
  id: number
  name: string
  pattern: string
  item_type: string
  fields: NumberField[]
  parts: NumberPart[]
}
export interface ItemNumberOptions {
  rules: NumberRuleOptions[]
}
