"""역량 매트릭스(IATF 16949 7.2.1). 같은 작업자·같은 칸(공정 또는 기술)은 가장 최근 평가 하나만 쓴다."""
from django.utils import timezone

from .models import Competency


def latest_competencies():
    """활성 작업자의 칸별 최신 평가 목록. 같은 평가일이면 나중에 등록한 것."""
    latest = {}
    for c in (Competency.objects.filter(employee__is_active=True).select_related('employee', 'process')
              .order_by('assessed_on', 'pk')):
        latest[(c.employee_id, c.column)] = c
    return list(latest.values())


def employee_name(user):
    return user.get_full_name() or user.username


def operator_warning(result):
    """생산실적 작업자의 그 공정 최신 역량 평가가 없거나, 수준 3(단독 작업) 미만이거나, 유효기한이 지났으면 경고 문구. 막지 않는다."""
    if not result.operator_id:
        return ''
    process = result.step.process
    who = f'작업자 {employee_name(result.operator)}의 {process.name} 공정'
    c = Competency.objects.filter(employee=result.operator_id, process=process).order_by('-assessed_on', '-pk').first()
    if not c:
        return f'{who} 역량 평가가 없습니다. 역량 평가를 등록하세요.'
    if c.level < 3:
        return f'{who} 역량이 수준 {c.level}입니다. 단독 작업은 수준 3 이상이어야 합니다.'
    if c.valid_until and c.valid_until < timezone.localdate():
        return f'{who} 역량 평가 유효기한({c.valid_until})이 지났습니다. 다시 평가하세요.'
    return ''


def matrix(today):
    """{'columns': [칸 이름...], 'rows': [{'employee', 'cells': {칸: {'level', 'expired'}}}]}. 행은 이름순."""
    rows = {}
    for c in latest_competencies():
        name = employee_name(c.employee)
        row = rows.setdefault(c.employee_id, {'employee': name, 'cells': {}})
        row['cells'][c.column] = {'level': c.level, 'expired': bool(c.valid_until and c.valid_until < today)}
    columns = sorted({col for r in rows.values() for col in r['cells']})
    return {'columns': columns, 'rows': sorted(rows.values(), key=lambda r: r['employee'])}
