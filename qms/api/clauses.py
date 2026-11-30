"""심사 대응(C1): 규격 조항 매트릭스. 조항마다 근거 문서·증적·열린 지적을 세어 심사 전에 빈 곳을 먼저 보인다."""
import csv
import io
import os
import re
import zipfile
from urllib.parse import quote

from django.contrib.contenttypes.models import ContentType
from django.db.models import Count, Prefetch, Q
from django.utils import timezone
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from core.api.permissions import require_perm
from core.models import Attachment
from core.views import can_view_target
from core.relations import record_url
from qms.certread import PdfError, read_certificate
from qms.models import AuditFinding, Certificate, Clause, ClauseDocument, Evidence, Standard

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


def _safe(s):
    """zip 안 경로 조각: 윈도우에서 못 쓰는 글자는 _로."""
    return re.sub(r'[\\/:*?"<>|]+', '_', str(s)).strip(' .') or '_'


class ClauseEvidenceZipView(APIView):
    """C3: 「이 조항 근거를 보여 달라」에 한 번에 답한다. 조항 폴더마다 근거 문서 최신 승인본·증적 첨부, 맨 위에 인증서와 목록.csv.

    파일은 받는 사람이 화면에서 볼 수 있는 것만 넣는다(문서 개정 보기 권한, 첨부는 다운로드와 같은 검사). 못 넣은 것은 목록에 이유를 적는다.
    """
    schema = None

    def get(self, request):
        user = request.user
        require_perm(user, 'qms.view_clause')
        std = get_object_or_404(Standard, pk=request.query_params.get('standard'))
        clauses = Clause.objects.filter(standard=std)
        if request.query_params.get('clause'):
            clauses = clauses.filter(pk=request.query_params['clause'])
        clauses = sorted(clauses.prefetch_related(
            Prefetch('documents', ClauseDocument.objects.select_related('document')),
            Prefetch('audit_items__evidences', Evidence.objects.select_related('document', 'record_type'))), key=_number_key)
        can_doc, can_att = user.has_perm('qms.view_documentrevision'), user.has_perm('core.view_attachment')
        buf, rows = io.BytesIO(), []

        with zipfile.ZipFile(buf, 'w') as z:
            def put(field, path):
                """파일을 넣고 경로를, 못 넣으면 '파일 없음'."""
                path += os.path.splitext(field.name)[1].lower()
                try:
                    z.write(field.path, path)
                    return path
                except (OSError, ValueError):
                    return '파일 없음'

            def doc_file(doc, folder):
                rev = doc.current_revision
                if not rev:
                    return '승인본 없음'
                if not can_doc:
                    return '권한 없음'
                # shortcut: 같은 문서가 여러 조항 근거면 조항마다 한 부씩 넣는다(zip이 커진다). 크면 공통 폴더+목록 참조로
                return put(rev.file, f'{folder}/{_safe(doc.number)}_Rev{_safe(rev.revision or 0)}') if rev.file else '파일 없음'

            for c in clauses:
                folder = _safe(f'{c.number} {c.title}')
                if not c.applicable:
                    rows.append([c.number, c.title, '적용 제외', '', '', c.exclusion_reason])
                    continue
                for link in c.documents.all():
                    d = link.document
                    rows.append([c.number, c.title, '근거 문서', f'{d.number} {d.title}', doc_file(d, f'{folder}/근거문서'), link.note])
                for item in c.audit_items.all():
                    for ev in item.evidences.all():
                        if ev.document_id:
                            d = ev.document
                            rows.append([c.number, c.title, '증적', f'{d.number} {d.title}', doc_file(d, f'{folder}/증적'), ev.note])
                        elif ev.record_type_id:
                            if not (can_att and can_view_target(user, ev.record_type, ev.record_id)):
                                rows.append([c.number, c.title, '증적', '', '권한 없음', ev.note])
                                continue
                            label = _safe(ev.record or ev.record_id)
                            atts = Attachment.objects.filter(content_type=ev.record_type, object_id=ev.record_id)
                            files = [put(a.file, f'{folder}/증적/{label}_{a.pk}_{_safe(os.path.splitext(a.title or os.path.basename(a.file.name))[0])}')
                                     for a in atts]
                            rows.append([c.number, c.title, '증적', str(ev.record or ''), ' | '.join(files) or '첨부 없음', ev.note])
                        else:
                            rows.append([c.number, c.title, '증적', '', '', ev.note])
            cert = Certificate.objects.filter(standard=std).first()
            if cert:
                ok = user.has_perm('qms.view_certificate')
                path = (put(cert.file, f'인증서/{_safe(cert.cert_no)}') if cert.file else '파일 없음') if ok else '권한 없음'
                rows.append(['', '', '인증서', f'{cert.certifier} {cert.cert_no}', path, f'유효기한 {cert.valid_until}'])
            out = io.StringIO()
            csv.writer(out).writerows([['조항', '제목', '구분', '이름', '파일', '설명'], *rows])
            z.writestr('목록.csv', '﻿' + out.getvalue())
        name = f'{_safe(std.code)}_조항증적_{timezone.localdate():%Y%m%d}.zip'
        return HttpResponse(buf.getvalue(), content_type='application/zip',
                            headers={'Content-Disposition': f"attachment; filename*=UTF-8''{quote(name)}"})
