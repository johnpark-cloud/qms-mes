"""일괄 재채번: 규칙 모양이 아닌 번호를 규칙대로 다시 매긴다.
계획(plan)은 저장하지 않고 새 번호만 계산한다. 사람이 고친 계획을 적용(apply)할 때 하나라도 틀리면 아무것도 바꾸지 않는다.
옛 번호는 변경 이력(simple-history)과 계획 CSV에 남는다."""
from django.db import transaction
from django.utils import timezone

from .models import NumberRule
from .numbering import NumberingError, _table, auto_values, fields, matches, next_number, rulebook

HEAD = ['지금 번호', '새 번호', '메모']


class _Undo(Exception):
    pass


def _values(rule, obj):
    """사람 대신 고른 코드값: 품목 구분이 맞는 값, 다른 번호(양식의 결재서 번호)는 그 기록의 것."""
    item = getattr(obj, 'item', None)
    item_type = getattr(obj, 'item_type', '') or getattr(item, 'item_type', '')
    tokens = fields(rule)
    values = auto_values(rule, item_type, refs=any(t.kind == 'ref' for t in tokens))
    for i, t in enumerate(tokens):
        if t.kind == 'ref':
            doc = getattr(obj, 'document', None)
            if t.target != NumberRule.DOC or doc is None:
                raise NumberingError(f'{t.rule} 번호는 직접 적어야 합니다.')
            values[i] = doc.number
    return values


def plan(rule):
    """[(지금 번호, 새 번호, 메모)]. 규칙 모양인 번호는 빼고, 못 매기면 새 번호는 비우고 까닭을 메모에 적는다."""
    model, field = _table(rule.target)
    rules, rows = rulebook(), []
    try:
        with transaction.atomic():  # 차례로 매겨 저장해 보고 되돌린다: 일련번호가 실제 적용과 같다
            for obj in model.objects.order_by('pk'):
                old = getattr(obj, field)
                if matches(rule, old, rules):
                    continue
                made = getattr(obj, 'created_at', None)
                try:
                    new = next_number(rule, _values(rule, obj), on=timezone.localdate(made) if made else None)
                except NumberingError as e:
                    rows.append((old, '', str(e)))
                    continue
                model.objects.filter(pk=obj.pk).update(**{field: new})
                rows.append((old, new, ''))
            raise _Undo
    except _Undo:
        pass
    return rows


def apply(rule, rows):
    """rows: [(지금 번호, 새 번호)]. 새 번호가 빈 줄은 건너뛴다. 바꾼 건수. 틀리면 ValueError(모든 까닭)."""
    model, field = _table(rule.target)
    rules = rulebook()
    rows = [(o.strip(), n.strip()) for o, n in rows if n.strip()]
    news = [n for _, n in rows]
    found = {getattr(x, field): x for x in model.objects.filter(**{f'{field}__in': [o for o, _ in rows]})}
    taken = set(model.objects.filter(**{f'{field}__in': news}).values_list(field, flat=True))
    errors = []
    for old, new in rows:
        if old not in found:
            errors.append(f'{old}: 그런 번호가 없습니다.')
        elif not matches(rule, new, rules):
            errors.append(f'{old} → {new}: 규칙 "{rule.name}" 모양이 아닙니다.')
        elif new in taken and new != old:
            errors.append(f'{old} → {new}: 이미 쓰는 번호입니다.')
        elif news.count(new) > 1:
            errors.append(f'{old} → {new}: 새 번호가 겹칩니다.')
    if errors:
        raise ValueError('\n'.join(errors))
    with transaction.atomic():
        for old, new in rows:
            obj = found[old]
            setattr(obj, field, new)
            obj.save(update_fields=[field])  # 모델 save 규칙·변경 이력을 그대로 거친다
    return len(rows)
