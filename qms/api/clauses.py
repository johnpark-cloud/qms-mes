"""심사 대응(C1): 규격 조항 매트릭스. 조항마다 근거 문서·증적·열린 지적을 세어 심사 전에 빈 곳을 먼저 보인다."""
from django.db.models import Count, Prefetch, Q
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from core.api.permissions import require_perm
from core.relations import record_url
from qms.certread import PdfError, read_certificate
from qms.models import AuditFinding, Certificate, Clause, ClauseDocument, Standard

STATUSES = ('빈칸', '근거 부족', '지적 있음', '충족', '적용 제외')
# 열린 지적 = 중·경부적합 중 CAPA가 없거나 종결 전. 관찰·개선기회는 세지 않는다
OPEN = Q(findings__grade__in=AuditFinding.NEEDS_CAPA) & (Q(findings__capa__isnull=True) | Q(findings__capa__closed_at__isnull=True))


def _number_key(c):
    """'8.10'이 '8.9' 뒤에 오게 숫자 마디는 숫자로 비교한다."""
    return c.sort, tuple((0, int(p), '') if p.isdigit() else (1, 0, p) for p in c.number.split('.'))


def _status(c):
    if not c.applicable:
        return '적용 제외'
    if c.n_open:
        return '지적 있음'
    if not c.n_docs:
        return '빈칸'
    # shortcut: 증적에 날짜가 없어 기간(최근 12개월) 없이 센다. Evidence에 날짜가 생기면 기간으로 거른다
    return '근거 부족' if not c.n_ev else '충족'


class ClauseMatrixView(APIView):
    schema = None

    def get(self, request):
        require_perm(request.user, 'qms.view_clause')
        standards = list(Standard.objects.order_by('code'))
        picked = request.query_params.get('standard')
        std = next((s for s in standards if str(s.pk) == picked), standards[0] if standards else None)
        rows, counts = [], dict.fromkeys(STATUSES, 0)
        if std:
            clauses = (Clause.objects.filter(standard=std).select_related('owner_dept')
                       .prefetch_related(Prefetch('documents', ClauseDocument.objects.select_related('document')))
                       .annotate(n_docs=Count('documents', distinct=True), n_ev=Count('audit_items__evidences', distinct=True),
                                 n_open=Count('findings', filter=OPEN, distinct=True)))
            for c in sorted(clauses, key=_number_key):
                status = _status(c)
                counts[status] += 1
                rows.append({'id': c.pk, 'number': c.number, 'title': c.title, 'url': record_url(c), 'applicable': c.applicable,
                             'exclusion_reason': c.exclusion_reason, 'owner_dept': c.owner_dept.name if c.owner_dept else '',
                             'documents': [{'id': l.document_id, 'number': l.document.number, 'title': l.document.title,
                                            'url': record_url(l.document)} for l in c.documents.all()],
                             'evidences': c.n_ev, 'open_findings': c.n_open, 'status': status})
        return Response({'standards': [{'id': s.pk, 'code': s.code, 'name': s.name, 'kind': s.kind} for s in standards],
                         'standard': std.pk if std else None, 'clauses': rows, 'counts': counts, 'certificate': _certificate(std)})


def _certificate(std):
    """규격의 지금 인증서(유효기한이 가장 늦은 것). 심사 전에 만료일을 같이 본다(C2)."""
    c = Certificate.objects.filter(standard=std).first() if std else None  # ordering = 유효기한 늦은 순
    if not c:
        return None
    return {'id': c.pk, 'cert_no': c.cert_no, 'certifier': c.certifier, 'valid_until': str(c.valid_until),
            'days': (c.valid_until - timezone.localdate()).days, 'url': record_url(c)}


class CertificateReadView(APIView):
    """인증서 PDF를 읽어 새 인증서 칸에 넣을 값을 돌려준다. 아무것도 저장하지 않는다(저장은 화면에서 확인 뒤)."""
    schema = None
    MAX_SIZE = 10 * 1024 * 1024

    def post(self, request):
        if not (request.user.has_perm('qms.add_certificate') or request.user.has_perm('qms.change_certificate')):
            raise PermissionDenied
        f = request.FILES.get('file')
        if not f:
            raise ValidationError({'file': ['PDF 파일을 골라 주세요.']})
        if f.size > self.MAX_SIZE:
            raise ValidationError({'file': ['10MB가 넘는 파일은 읽지 않습니다.']})
        codes = {s.code: s.pk for s in Standard.objects.filter(kind=Standard.CERT)}
        try:
            d = read_certificate(f.read(), codes)
        except PdfError as e:
            raise ValidationError({'file': [str(e)]})
        except Exception:
            raise ValidationError({'file': ['이 PDF는 읽지 못했습니다. 항목을 직접 입력해 주세요.']})
        d['standard'] = str(codes[d['standard']]) if d['standard'] else None  # 화면 선택 칸 값은 번호 글자
        return Response(d)
