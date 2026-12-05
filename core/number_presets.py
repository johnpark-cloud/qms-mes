"""기본 채번 틀: 「기본 규칙 넣기」 한 번으로 품번·문서·양식·LOT 규칙을 갖춘다.
있는 묶음·코드값·규칙은 건드리지 않는다(추가만). 같은 이름이 있으면 그것을 쓴다."""
from django.db import transaction
from django.db.models import Max

from .models import CodeGroup, CodeValue, NumberRule

# 묶음 이름, 자릿수, 글자 종류, 품목 구분 연결, 코드값(묶음에 코드값이 하나도 없을 때만 넣는다)
GROUPS = [
    ('품목분류', 1, CodeGroup.DIGIT, True, [('1', '완제품', 'FIN'), ('2', '반제품', 'SEMI'), ('3', '원자재', 'RAW')]),
    ('고객사', 2, CodeGroup.UPPER, False, [('ZZ', '공용', '')]),
    ('관리표준 문서구분', 1, CodeGroup.UPPER, False,
     [('M', '매뉴얼', ''), ('P', '절차서', ''), ('G', '지침서', ''), ('S', '표준', '')]),
    ('부서', 1, CodeGroup.UPPER, False,
     [('Q', '품질', ''), ('P', '생산', ''), ('D', '연구소', ''), ('S', '고객지원', ''), ('M', '마케팅', ''), ('A', '관리', '')]),
    ('LOT구분', 1, CodeGroup.UPPER, True, [('R', '원자재', 'RAW'), ('S', '반제품', 'SEMI'), ('F', '완제품', 'FIN')]),
]
# 규칙 이름, 대상, 틀. 예: 1ZZ001 · PQ-01 · PQ-01-01 · R261205001
RULES = [
    ('기본 품번', NumberRule.ITEM, '{품목분류}{고객사}{일련3}'),
    ('기본 문서', NumberRule.DOC, '{관리표준 문서구분}{부서}-{일련2}'),
    ('기본 양식', NumberRule.FORM, '{문서:기본 문서}-{일련2}'),
    ('기본 LOT', NumberRule.LOT, '{LOT구분}{날짜}{일련3}'),
]


@transaction.atomic
def install():
    """없는 것만 만든다. 새 규칙은 있는 규칙 뒤 순서에 둬서 지금 쓰는 규칙을 밀어내지 않는다. 만든 것의 이름 목록."""
    made = []
    for name, width, kind, item_type, values in GROUPS:
        group = CodeGroup.objects.filter(name=name).first()
        if group is None:
            sort = (CodeGroup.objects.aggregate(m=Max('sort'))['m'] or 0) + 1
            group = CodeGroup(name=name, width=width, kind=kind, item_type=item_type, sort=sort)
            group.full_clean()
            group.save()
            made.append(f'코드 묶음 {name}')
        if CodeValue.objects.filter(group=group.key).exists() or (group.width, group.kind) != (width, kind):
            continue  # 쓰는 묶음이거나 모양이 다르면 코드값을 넣지 않는다
        for n, (code, label, kind_of_item) in enumerate(values, 1):
            value = CodeValue(group=group.key, code=code, name=label, sort=n,
                              item_type=kind_of_item if group.item_type else '')
            value.full_clean()
            value.save()
        made.append(f'{name} 코드값 {len(values)}개')
    sort = (NumberRule.objects.aggregate(m=Max('sort'))['m'] or 0) + 1
    for name, target, pattern in RULES:
        if NumberRule.objects.filter(name=name).exists():
            continue
        rule = NumberRule(name=name, target=target, pattern=pattern, sort=sort)
        rule.full_clean()
        rule.save()
        made.append(f'규칙 {name}')
    return made
