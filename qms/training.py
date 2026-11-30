"""역량 매트릭스(IATF 16949 7.2.1). 같은 작업자·같은 칸(공정 또는 기술)은 가장 최근 평가 하나만 쓴다."""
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


def matrix(today):
    """{'columns': [칸 이름...], 'rows': [{'employee', 'cells': {칸: {'level', 'expired'}}}]}. 행은 이름순."""
    rows = {}
    for c in latest_competencies():
        name = employee_name(c.employee)
        row = rows.setdefault(c.employee_id, {'employee': name, 'cells': {}})
        row['cells'][c.column] = {'level': c.level, 'expired': bool(c.valid_until and c.valid_until < today)}
    columns = sorted({col for r in rows.values() for col in r['cells']})
    return {'columns': columns, 'rows': sorted(rows.values(), key=lambda r: r['employee'])}
