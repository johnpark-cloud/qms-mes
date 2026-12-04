import io
import os
import zipfile
from smtplib import SMTPException

from django import forms
from django.apps import apps
from django.conf import settings
from django.contrib.admin.views.decorators import staff_member_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.mail import EmailMessage
from django.core.validators import validate_email
from django.http import FileResponse, Http404, HttpResponse
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from simple_history.utils import bulk_update_with_history

from . import recordspec
from .models import Attachment, Lot, Nonconformance, NonconformancePhoto, validate_photo
from .nav import app_href
from .search import search as run_search


def find_logo():
    for ext in ('svg', 'png', 'jpg'):
        path = settings.DATA_DIR / 'brand' / f'logo.{ext}'
        if path.is_file():
            return path


def find_brand_name():
    """data/brand/name.txt 첫 줄. 회사 이름은 코드가 아니라 설치 쪽 데이터라 저장소에 두지 않는다."""
    path = settings.DATA_DIR / 'brand' / 'name.txt'
    try:
        return path.read_text(encoding='utf-8-sig').strip().splitlines()[0].strip()[:60]
    except (OSError, IndexError, UnicodeDecodeError):
        return ''


def brand_logo(request):
    # 로그인 화면에서도 보여야 해서 인증 없이 제공한다
    path = find_logo()
    if path is None:
        raise Http404
    return FileResponse(open(path, 'rb'))


def spa(request, rest=''):
    # 데이터를 담지 않는 정적 문서이고 로그인 화면도 이 문서가 그려서 인증 없이 연다. 데이터는 /api/ 가 권한을 검사한다.
    index = settings.BASE_DIR / 'frontend' / 'dist' / 'index.html'
    if not index.is_file():
        raise Http404
    return HttpResponse(index.read_bytes(), content_type='text/html; charset=utf-8')






class MultiPhotoInput(forms.ClearableFileInput):
    allow_multiple_selected = True

    def __init__(self, attrs=None):
        super().__init__({'accept': 'image/*', 'capture': 'environment', 'multiple': True, **(attrs or {})})


class MultiPhotoField(forms.FileField):
    widget = MultiPhotoInput

    def clean(self, data, initial=None):
        files = data if isinstance(data, (list, tuple)) else [data]
        out = [super(MultiPhotoField, self).clean(f, initial) for f in files if f]
        for f in out:
            validate_photo(f)
        return out


class QuickNcForm(forms.Form):
    lot = forms.CharField(label='LOT 번호', max_length=100)
    origin = forms.ChoiceField(label='발생 유형', choices=Nonconformance.NCR_ORIGINS, initial='PROCESS')
    description = forms.CharField(label='부적합 내용', widget=forms.Textarea(attrs={'rows': 4}))
    defect_qty = forms.DecimalField(label='부적합 수량', min_value=0, initial=1)
    photos = MultiPhotoField(label='사진', required=False)

    def clean_lot(self):
        n = self.cleaned_data['lot'].strip()  # 스캐너가 붙이는 공백·줄바꿈 제거
        lot = Lot.objects.filter(number=n).first() or Lot.objects.filter(number__iexact=n).first()
        if not lot:
            raise ValidationError('등록되지 않은 LOT입니다.')
        return lot


def save_quick_nc(user, d):
    """간편 등록 저장(옛 화면·새 화면 /api/core/nc-quick/ 공용). 사진 하나라도 틀리면 부적합도 남기지 않는다."""
    with transaction.atomic():
        nc = Nonconformance.objects.create(lot=d['lot'], origin=d['origin'], description=d['description'],
                                           defect_qty=d['defect_qty'], detected_by=user)
        for f in d['photos']:
            NonconformancePhoto.objects.create(nonconformance=nc, file=f)
    return nc




def _get_record(app_label, model_name, pk):
    # 개인 자료와 계정·세션 등 시스템 기록(비밀번호 해시 포함)은 요청·인쇄·승인 경로로 열지 않는다
    if app_label in ('personal', 'auth', 'admin', 'sessions', 'contenttypes'):
        raise Http404
    try:
        model = apps.get_model(app_label, model_name)
    except LookupError:
        raise Http404
    return model, get_object_or_404(model, pk=pk)


def _field_rows(obj):
    rows = []
    for f in obj._meta.concrete_fields:
        value = getattr(obj, f'get_{f.name}_display', lambda: getattr(obj, f.name))()
        rows.append((f.verbose_name, '' if value is None else value))
    return rows












@staff_member_required
def print_view(request, app_label, model_name, pk):
    """인쇄용 화면. 브라우저의 'PDF로 저장'으로 PDF를 만든다."""
    model, obj = _get_record(app_label, model_name, pk)
    if not request.user.has_perm(f'{app_label}.view_{model_name}'):
        raise PermissionDenied
    # 새 화면의 양식지로 넘긴다(W3). 설명서가 없는 기록(관리 화면 전용)만 아래 옛 인쇄 화면을 쓴다
    if model._meta.label_lower == 'qms.inspection':
        return redirect(f'/app/inspections/{obj.pk}/print')
    if recordspec.spec_of(model._meta.label_lower):
        return redirect(f'/app/r/{app_label}/{model_name}/{obj.pk}/print')
    ctx = {'obj': obj, 'rows': _field_rows(obj), 'title': model._meta.verbose_name}
    if hasattr(obj, 'print_table'):  # 예: 출하 → 출하성적서, PPAP → PSW 요소표
        ctx['title'], ctx['table_header'], ctx['table'] = obj.print_table()
    return render(request, 'core/print.html', ctx)


def _approved_nc(pk):
    nc = get_object_or_404(Nonconformance, pk=pk)
    if not nc.is_approved:
        raise Http404
    return nc


def _mark_mailed(nc):
    # 승인 잠금(save·clean)을 거치지 않고 메일 발송 일시만 바꾸되, 변경 이력은 남긴다
    nc.mailed_at = timezone.now()
    bulk_update_with_history([nc], Nonconformance, ['mailed_at'])


def send_nc_mail(nc, subject, body, to_text):
    """부적합 보고 메일을 사진과 함께 보내고 보냈음 표시. 주소·발송 오류는 ValidationError(표시하지 않음). 새 화면 API도 쓴다."""
    to = [a.strip() for a in to_text.split(',') if a.strip()]
    try:
        if not to:
            raise ValidationError('수신자 메일 주소를 입력하세요.')
        for a in to:
            validate_email(a)
    except ValidationError:
        raise ValidationError('메일 주소 형식이 올바르지 않습니다. 쉼표로 구분해 정확히 입력하세요.')
    msg = EmailMessage(subject, body, None, to)
    msg.content_subtype = 'html'
    try:
        for p in nc.photos.all():
            with p.file.open('rb') as f:
                msg.attach(os.path.basename(p.file.name), f.read())
        msg.send()
    except (SMTPException, OSError) as e:
        raise ValidationError(f'메일을 보내지 못했습니다 ({e}). 보냈음 표시는 하지 않았습니다.')
    _mark_mailed(nc)
    return to




@staff_member_required
def nc_photos_zip(request, pk):
    nc = _approved_nc(pk)
    if not request.user.has_perm('core.view_nonconformance'):
        raise PermissionDenied
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as z:  # 사진은 이미 압축 포맷이라 저장만 한다
        for i, p in enumerate(nc.photos.all(), 1):
            try:
                z.write(p.file.path, f'{nc.number}_{i}{os.path.splitext(p.file.name)[1].lower()}')
            except OSError:  # 디스크에서 사라진 사진은 건너뛴다
                continue
    return HttpResponse(buf.getvalue(), content_type='application/zip',
                        headers={'Content-Disposition': f'attachment; filename="{nc.number}_photos.zip"'})


def can_view_target(user, ct, object_id):
    """첨부가 붙은 기록을 볼 수 있는가: 그 모델 보기 권한이 있고 기록이 있어야 한다. 개인 기록은 늘 아니다."""
    from qms.models import PRIVATE_APPS
    model = ct.model_class()
    if model is None or ct.app_label in PRIVATE_APPS:
        return False
    return user.has_perm(f'{ct.app_label}.view_{ct.model}') and model._default_manager.filter(pk=object_id).exists()


@staff_member_required
def attachment_download(request, pk):
    att = get_object_or_404(Attachment.objects.select_related('content_type'), pk=pk)
    if not (request.user.has_perm('core.view_attachment') and can_view_target(request.user, att.content_type, att.object_id)):
        raise PermissionDenied
    try:
        return FileResponse(att.file.open('rb'), as_attachment=True, filename=os.path.basename(att.file.name))
    except OSError:
        raise Http404('파일이 없습니다.')


# ---------- 옛 서버 화면 주소 → 새 화면(React /app/...) ----------

def go(target):
    """옛 주소를 새 화면으로 넘긴다(북마크용). 쿼리는 그대로 붙인다. 로그인한 직원만, 권한은 새 화면의 API가 검사한다."""
    @staff_member_required
    def view(request, **kwargs):
        url = target(**kwargs) if callable(target) else target
        query = request.META.get('QUERY_STRING', '')
        return redirect(f'{url}{"&" if "?" in url else "?"}{query}' if query else url)
    return view


def record_page(app_label, model_name, pk, **_):
    """기록 상세의 새 주소. 새 화면이 없는 기록은 관리 화면 상세로 둔다."""
    return app_href(f'/admin/{app_label}/{model_name}/{pk}/change/')


@staff_member_required
def search(request):
    """검색: 첫 결과로 넘기고, 결과가 없으면 내 할 일로 보낸다(검색 자체는 새 화면 /api/core/search/)."""
    results = run_search(request.user, request.GET.get('q', '').strip())
    url = next((r['url'] for r in results if r['url']), '')
    return redirect(app_href(url) if url else '/app/todo')
