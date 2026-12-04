"""문서 구조(dict)와 표를 A4 .xlsx로 내보낸다. 인쇄 화면(React)도 같은 문서 구조를 쓴다."""
import re
from io import BytesIO

from django.http import HttpResponse
from django.utils import timezone
from django.utils.http import content_disposition_header
from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

DRAFT_MARK = '초안 — 승인 전'
XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
REVISION_COLUMNS = ['개정', '변경 내용', '사유', '신청', '승인', '승인일']
_BOLD = Font(bold=True)
_THIN = Side(style='thin')
_BOX = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)
_CI_FILL = PatternFill('solid', start_color='1F3A5F')


def _put(ws, row, column, value):
    """사용자가 쓴 글을 안전하게 쓴다: 제어문자 제거, =+-@로 시작하면 수식이 아니라 글로 둔다."""
    if isinstance(value, str):
        value = ILLEGAL_CHARACTERS_RE.sub('', value)
    cell = ws.cell(row=row, column=column, value=value)
    if isinstance(value, str) and value[:1] in ('=', '+', '-', '@'):
        cell.data_type = 's'
    return cell


def _save(ws, wb, orientation, fit_height=0):
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.orientation = orientation
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, fit_height
    out = BytesIO()
    wb.save(out)
    return out.getvalue()


def _grid(ws, row, columns, rows):
    """머리 줄(굵게) + 데이터 줄에 얇은 테두리. 다음 빈 줄 번호를 돌려준다."""
    for r, values in enumerate([columns] + [list(x) for x in rows]):
        for c, v in enumerate(values, 1):
            cell = _put(ws, row + r, c, v)
            cell.border = _BOX
            cell.alignment = Alignment(wrap_text=True, vertical='top')
            if r == 0:
                cell.font = _BOLD
    return row + len(rows) + 1


def document_xlsx(doc):
    wb = Workbook()
    ws = wb.active
    width = max([6] + [len(t['columns']) for t in doc['tables']])
    row = 1
    if doc.get('brand'):  # CI 띠: 회사 이름(로고는 인쇄·PDF 화면에서 보인다. xlsx에는 그림 라이브러리가 없어 글자만)
        _put(ws, 1, 1, doc['brand']).font = Font(bold=True, size=11, color='FFFFFF')
        for c in range(1, width + 1):
            ws.cell(row=1, column=c).fill = _CI_FILL
        ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=width)
        row = 2
    _put(ws, row, 1, doc['title']).font = Font(bold=True, size=14)
    ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=width)
    row += 1
    if doc['draft']:
        _put(ws, row, 1, DRAFT_MARK).font = Font(bold=True, color='C00000')
        ws.oddHeader.center.text = DRAFT_MARK
        row += 1
    for i in range(0, len(doc['head']), 2):  # 이름 | 값 두 쌍씩 한 줄
        for j, (k, v) in enumerate(doc['head'][i:i + 2]):
            _put(ws, row, 1 + j * 3, k).font = _BOLD
            _put(ws, row, 2 + j * 3, v)
        row += 1
    row += 1
    for t in doc['tables']:
        _put(ws, row, 1, t['title']).font = _BOLD
        row = _grid(ws, row + 1, t['columns'], t['rows']) + 1
    if doc['revisions'] is not None:  # None = 개정 이력이 없는 문서(검사 성적서)
        _put(ws, row, 1, '개정 이력').font = _BOLD
        row = _grid(ws, row + 1, REVISION_COLUMNS, [[r['label'], r['changes'], r['reason'], r['requested_by'], r['approved_by'],
                                                      r['approved_at']] for r in doc['revisions']]) + 1
    s = doc['signoff']
    _grid(ws, row, ['구분', '이름', '일자'], [['작성', s['written_by'], s['written_at']], ['승인', s['approved_by'], s['approved_at']]])
    for col in range(1, max(6, ws.max_column) + 1):
        ws.column_dimensions[get_column_letter(col)].width = 18
    return _save(ws, wb, 'landscape' if doc.get('landscape') else 'portrait')


def table_xlsx(title, columns, rows):
    wb = Workbook()
    ws = wb.active
    ws.title = re.sub(r'[\[\]:*?/\\]', '_', title)[:31]
    _grid(ws, 1, columns, rows)
    return _save(ws, wb, 'landscape')


def table_doc(title, columns, rows, head=()):
    """표 하나짜리 관리대장 문서 구조: 인쇄·PDF 화면과 .xlsx가 같이 쓴다. 작성·승인 칸은 비워 둔다(종이에 서명)."""
    from core.views import find_brand_name
    return {'title': title, 'number': None, 'revision': '', 'draft': False, 'landscape': True, 'brand': find_brand_name(),
            'head': [[k, str(v)] for k, v in [*head, ('출력일', timezone.localdate().isoformat()), ('건수', f'{len(rows)}건')]],
            'tables': [{'title': title, 'columns': list(columns), 'rows': [['' if v is None else v for v in r] for r in rows]}],
            'revisions': None, 'signoff': {'written_by': '', 'written_at': '', 'approved_by': '', 'approved_at': ''}}


def export_table(request, name, columns, rows, filename=None, head=(), formal=False):
    """목록의 「내보내기」: ?export=xlsx 는 파일, ?export=pdf 는 인쇄 화면이 그릴 문서(JSON)다. formal이면 xlsx도 CI 양식."""
    from rest_framework.response import Response
    doc = table_doc(name, columns, rows, head)
    if request.query_params.get('export') == 'pdf':
        return Response(doc)
    data = document_xlsx(doc) if formal else table_xlsx(name, columns, rows)
    return xlsx_response(data, filename or f'{name}.xlsx')


def xlsx_response(data, filename):
    resp = HttpResponse(data, content_type=XLSX)
    resp['Content-Disposition'] = content_disposition_header(True, filename)
    return resp
