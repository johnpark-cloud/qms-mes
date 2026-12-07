import os
from pathlib import Path

from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.core.management import CommandError, call_command
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.http import FileResponse, Http404, HttpResponse
from django.utils.http import content_disposition_header
from django.shortcuts import get_object_or_404
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from core.api.permissions import require_perm
from core.export import XLSX, export_table
from core.importer import (guide, headers, preview_import, run_import, standard_profile, target_of, targets, template_csv,
                           template_xlsx)
from core.modules import active, module_of_model
from core import renumber
from core.number_presets import install
from core.models import (CodeValue, Equipment, ImportLog, code_groups, ImportProfile, Item, NumberRule, Process, Project,
                         RoutingStep, RoutingTemplate, RoutingTemplateStep)
from core.numbering import (NumberingError, candidates, codebook, default_item_type, describe_text, fields,
                            next_number, parse_pattern, plate, rulebook, sample, _table)
from core.grid import record_version, table_version
from core.rules import Stale, item_version, save_item, save_table

PAGE_SIZE = 50
LIST_COLUMNS = ['품번', '품명', '구분', '프로젝트', 'BOM 수', '라우팅 수']
BAD_BODY = '요청 형식이 올바르지 않습니다.'


def _bad(msg, field=None):
    return Response({'detail': msg, 'fields': {field: [msg]} if field else {}}, status=400)


def _num(d):
    return '' if d is None else format(d.normalize(), 'f')


def _filtered(request):
    tab, q = request.query_params.get('tab', 'all'), request.query_params.get('q', '').strip()
    qs = Item.objects.annotate(bom_count=Count('bom_lines', distinct=True),
                               routing_count=Count('routing', distinct=True)).select_related('project').order_by('code')
    if tab in dict(Item.TYPES):
        qs = qs.filter(item_type=tab)
    if q:
        qs = qs.filter(Q(code__icontains=q) | Q(name__icontains=q))
    return by_project(qs, request)


def by_project(qs, request, field='project'):
    """목록 거르기 ?f_project=번호|none. 품목에 딸린 기록(검사기준서·관리계획서)은 field='item__project'."""
    v = request.query_params.get('f_project', '')
    if v == 'none':
        return qs.filter(**{f'{field}__isnull': True})
    return qs.filter(**{field: int(v)}) if v.isdecimal() else qs


def project_name(item):
    return item.project.name if item.project_id else ''


def _row(i, book, rules):
    return {'id': i.pk, 'code': i.code, 'name': i.name, 'item_type': i.item_type,
            'item_type_display': i.get_item_type_display(), 'project': project_name(i),
            'bom_count': i.bom_count, 'routing_count': i.routing_count,
            'code_parts': describe_text(i.code, NumberRule.ITEM, book, rules)}


def _checks(item):
    """공정별 검사 항목: 단계마다 최신 개정 관리계획서의 공정이 정해진 줄. 라우팅 블록에 붙인다."""
    ControlPlan = apps.get_model('qms', 'ControlPlan')
    latest = {}
    for p in ControlPlan.objects.filter(item=item).order_by('stage', '-revision'):
        latest.setdefault(p.stage, p)
    out = {}
    for ln in apps.get_model('qms', 'ControlPlanLine').objects.filter(plan__in=latest.values(), process__isnull=False).order_by('plan', 'pk'):
        out.setdefault(str(ln.process_id), []).append({'plan': ln.plan_id, 'characteristic': ln.characteristic, 'special': ln.special})
    return out


def _apply_project_template(item, user):
    """프로젝트에 기본 공정 템플릿이 있으면 새 품목 라우팅을 채운다. 라우팅 추가 권한이 없으면 건너뛴다."""
    t = item.project.routing_template if item.project_id else None
    if t is None or not user.has_perm('core.add_routingstep'):
        return
    for s in t.steps.all():
        RoutingStep.objects.create(item=item, seq=s.seq, process_id=s.process_id)  # 하나씩 저장해 변경 이력을 남긴다


def _detail(item, user):
    return {
        'id': item.pk, 'title': str(item), 'code': item.code, 'name': item.name, 'item_type': item.item_type,
        'project': item.project_id, 'revision': item.current_revision,
        'code_parts': describe_text(item.code, NumberRule.ITEM),
        'version': item_version(item),
        'editable': user.has_perm('core.change_item'),
        'can_delete_rows': {'bom': user.has_perm('core.delete_bomline'), 'routing': user.has_perm('core.delete_routingstep')},
        'bom': [{'id': b.pk, 'component': b.component_id, 'qty': _num(b.qty)} for b in item.bom_lines.order_by('pk')],
        'routing': [{'id': r.pk, 'seq': r.seq, 'process': r.process_id, 'equipment': r.equipment_id, 'std_minutes': _num(r.std_minutes)}
                    for r in item.routing.all()],
        # 폐기 설비는 이미 고른 것만 보인다
        'equipment_options': [{'value': e.pk, 'label': str(e), 'process': e.process_id} for e in
                              Equipment.objects.exclude(Q(status=Equipment.SCRAPPED) & ~Q(pk__in=item.routing.values('equipment')))
                              .order_by('code')],
        'checks': _checks(item),
        'item_options': [{'value': i.pk, 'label': str(i)} for i in Item.objects.exclude(pk=item.pk).order_by('code')],
        'process_options': [{'value': p.pk, 'label': str(p)} for p in Process.objects.order_by('code')],
        'type_options': [{'value': v, 'label': label} for v, label in Item.TYPES],
        # 고를 수 있는 것은 사용 중인 프로젝트, 이미 고른 것은 꺼졌어도 보인다
        'project_options': [{'value': p.pk, 'label': f'{p.code} {p.name} ({p.customer})'} for p in
                            Project.objects.filter(Q(active=True) | Q(pk=item.project_id)).select_related('customer')],
    }


class ItemListView(APIView):
    schema = None

    def get(self, request):
        require_perm(request.user, 'core.view_item')
        qs = _filtered(request)
        if request.query_params.get('export') in ('xlsx', 'pdf'):
            rows = [[i.code, i.name, i.get_item_type_display(), project_name(i), i.bom_count, i.routing_count] for i in qs]
            return export_table(request, '품번', LIST_COLUMNS, rows)
        try:
            page = min(max(int(request.query_params.get('page', 1)), 1), 10**6)
        except ValueError:
            page = 1
        count = qs.count()
        book, rules = codebook(), list(NumberRule.objects.all())
        start = (page - 1) * PAGE_SIZE
        return Response({'count': count, 'page': page, 'has_more': start + PAGE_SIZE < count,
                         'results': [_row(i, book, rules) for i in qs[start:start + PAGE_SIZE]]})

    def post(self, request):
        require_perm(request.user, 'core.add_item')
        d = request.data
        if not isinstance(d, dict):
            return _bad(BAD_BODY)
        auto = d.get('auto')
        vals = {f: d.get(f) for f in ('code', 'name', 'item_type')}
        if auto is not None:
            if (not isinstance(auto, dict) or type(auto.get('rule')) is not int or not isinstance(auto.get('values'), list)
                    or not all(isinstance(v, str) for v in auto['values'])):
                return _bad('자동 번호 요청 형식이 올바르지 않습니다.')
            vals['code'] = ''  # 서버가 계산한다
            vals['item_type'] = d.get('item_type') or ''
        if not all(isinstance(v, str) for v in vals.values()):
            return _bad('품번·품명·구분을 입력하세요.')
        project = d.get('project')
        if project is not None and type(project) is not int:
            return _bad('프로젝트를 고르세요.', 'project')
        item = Item(**{k: v.strip() for k, v in vals.items()}, project_id=project)
        if auto is None:
            item.full_clean()  # 검증 오류는 API 예외 처리가 400 fields로 바꾼다
            with transaction.atomic():
                item.save()
                _apply_project_template(item, request.user)
            return Response(_detail(item, request.user), status=201)
        rule = NumberRule.objects.filter(pk=auto['rule'], target=NumberRule.ITEM).first()
        if rule is None or _hides_docs(rule, request.user):
            return _bad('번호 규칙을 찾을 수 없습니다.')
        retry = '같은 번호가 방금 사용되었습니다. 다시 시도하세요.'
        try:
            with transaction.atomic():
                item.code = next_number(rule, auto['values'])
                item.item_type = item.item_type or default_item_type(rule, auto['values'])
                if not item.item_type:
                    return _bad('구분을 고르세요.', 'item_type')
                try:
                    item.full_clean()
                except ValidationError as e:
                    if any(err.code == 'unique' for err in e.error_dict.get('code', [])):
                        return _bad(retry, 'code')
                    raise
                item.save()
                _apply_project_template(item, request.user)
        except NumberingError as e:
            return _bad(str(e))
        except IntegrityError:
            return _bad(retry, 'code')
        return Response(_detail(item, request.user), status=201)


def _hides_docs(rule, user):
    """문서 열람 권한이 없으면 문서 참조 규칙을 숨긴다(문서번호·제목 노출 방지)."""
    if user.has_perm('qms.view_document'):
        return False
    try:
        return any(t.kind == 'ref' and t.target == NumberRule.DOC for t in parse_pattern(rule.pattern))
    except NumberingError:
        return False


def _ref_ok(rule, rules):
    """틀을 해석할 수 있고 참조 규칙이 모두 남아 있는 규칙만."""
    try:
        return all(t.kind != 'ref' or t.rule in rules for t in parse_pattern(rule.pattern))
    except NumberingError:
        return False


# 대상별 번호를 고를 권한: 그 대상 기록을 만들 수 있어야 한다
NUMBER_PERMS = {NumberRule.ITEM: 'core.add_item', NumberRule.DOC: 'qms.add_document',
                NumberRule.FORM: 'qms.add_documentform', NumberRule.LOT: 'core.add_lot'}


def _target(request, default=None):
    target = request.query_params.get('target', default)
    if target not in NUMBER_PERMS:
        raise ValidationError('번호 대상(target)은 ITEM·DOC·FORM·LOT 중 하나입니다.')
    require_perm(request.user, NUMBER_PERMS[target])
    return target


class NumberOptionsView(APIView):
    """대상(?target=)의 사용 규칙과 칸별 드롭다운 선택지, 번호판(자리별 칸)."""
    schema = None
    default = None

    def get(self, request):
        target = _target(request, self.default)
        rules, groups = rulebook(), code_groups()
        codes = {}
        for c in CodeValue.objects.filter(active=True).order_by('sort', 'code'):
            codes.setdefault(c.group, []).append(c)
        out, names = [], {}  # names: 대상 -> {번호: 이름}, 표마다 한 번만 읽는다
        for rule in NumberRule.objects.filter(target=target, active=True).order_by('sort', 'pk'):
            if not _ref_ok(rule, rules):
                continue
            if _hides_docs(rule, request.user):
                continue
            fs, prev = [], None
            for t in fields(rule):
                if t.kind == 'ref':
                    nums = candidates(t, rules)
                    if t.target not in names:
                        model, field = _table(t.target)
                        names[t.target] = dict(model.objects.values_list(
                            field, 'name' if model is Item or model._meta.model_name == 'documentform' else 'title'))
                    fs.append({'kind': 'ref', 'label': t.rule, 'parent': None,
                               'options': [{'code': n, 'name': names[t.target].get(n, '')} for n in nums]})
                    continue
                opts = [{'id': c.pk, 'code': c.code, 'name': c.name, 'item_type': c.item_type, 'parent_id': c.parent_id}
                        for c in codes.get(t.group, []) if not t.allowed or c.code in t.allowed]
                fs.append({'kind': 'code', 'label': groups[t.group].name,
                           'parent': prev if groups[t.group].parent_id else None, 'options': opts})
                prev = len(fs) - 1
            out.append({'id': rule.pk, 'name': rule.name, 'pattern': rule.pattern, 'item_type': rule.item_type,
                        'fields': fs, 'parts': plate(rule)})
        return Response({'rules': out})


class NumberPreviewView(APIView):
    """고른 값(?v=…)으로 다음 번호. 저장 때 서버가 다시 계산하거나, 겹치면 저장이 거부된다."""
    schema = None
    default = None

    def get(self, request):
        target = _target(request, self.default)
        rid = request.query_params.get('rule', '')
        rule = NumberRule.objects.filter(pk=rid, target=target).first() if rid.isdecimal() else None
        if rule is None or _hides_docs(rule, request.user):
            return _bad('번호 규칙을 찾을 수 없습니다.')
        values = request.query_params.getlist('v')
        try:
            return Response({'number': next_number(rule, values), 'item_type': default_item_type(rule, values)})
        except NumberingError as e:
            return _bad(str(e))


class ItemOptionsView(NumberOptionsView):
    default = NumberRule.ITEM


class ItemPreviewView(NumberPreviewView):
    default = NumberRule.ITEM


class NumberSampleView(APIView):
    """규칙 만들기: 저장 전 틀(?target=&pattern=)을 검사하고 시험 번호를 보여 준다."""
    schema = None

    def get(self, request):
        require_perm(request.user, 'core.add_numberrule')
        target = request.query_params.get('target', '')
        if target not in NUMBER_PERMS:
            return _bad('번호 대상을 고르세요.')
        try:
            number, parts, cells = sample(target, request.query_params.get('pattern', ''))
        except NumberingError as e:
            return _bad(str(e))
        return Response({'number': number, 'parts': [{'code': c, 'name': n} for c, n in parts], 'plate': cells})


class NumberBlocksView(APIView):
    """규칙 만들기 블록: 코드 묶음(자릿수·코드값)과 다른 번호로 끼울 수 있는 규칙."""
    schema = None

    def get(self, request):
        require_perm(request.user, 'core.add_numberrule')
        values = {}
        for c in CodeValue.objects.filter(active=True).order_by('sort', 'code'):
            values.setdefault(c.group, []).append({'code': c.code, 'name': c.name})
        groups = [{'name': g.name, 'width': g.width, 'has_parent': bool(g.parent_id), 'values': values.get(key, [])}
                  for key, g in code_groups().items()]
        rules = [{'name': r.name, 'target': r.target} for r in NumberRule.objects.filter(active=True).order_by('target', 'sort')]
        return Response({'groups': groups, 'rules': rules})


class NumberPresetsView(APIView):
    """「기본 규칙 넣기」: 기본 코드 묶음·코드값·규칙 중 없는 것만 넣는다(core/number_presets.py)."""
    schema = None

    def post(self, request):
        for perm in ('core.add_numberrule', 'core.add_codegroup', 'core.add_codevalue'):
            require_perm(request.user, perm)
        try:
            made = install()
        except ValidationError as e:
            return Response({'detail': ' '.join(e.messages)}, status=400)
        return Response({'made': made})


class NumberRuleReplaceView(APIView):
    """채번 화면 「고치기」. 규칙 잠금(NumberRule.clean)은 그대로: 이름·틀이 바뀌면 같은 대상·순서로 새 규칙을 만들고
    옛 규칙은 사용 중지한다. 품목 구분만 바뀌면 그 규칙을 고친다. 둘 다 한 트랜잭션."""
    schema = None

    def post(self, request, pk):
        for perm in ('core.add_numberrule', 'core.change_numberrule'):
            require_perm(request.user, perm)
        old = get_object_or_404(NumberRule, pk=pk)
        if request.data.get('version') != record_version(old, ()):
            return Response({'detail': str(Stale())}, status=409)
        name = (request.data.get('name') or '').strip() or old.name
        pattern = request.data.get('pattern') or ''
        item_type = request.data.get('item_type') or ''
        try:
            with transaction.atomic():
                if (name, pattern) == (old.name, old.pattern):
                    rule = old
                    rule.item_type = item_type
                else:
                    if name == old.name:  # 이름은 겹칠 수 없으니 「기본 LOT 2」처럼 붙인다
                        n = 2
                        while NumberRule.objects.filter(name=f'{old.name} {n}').exists():
                            n += 1
                        name = f'{old.name} {n}'
                    rule = NumberRule(name=name, target=old.target, pattern=pattern, item_type=item_type, sort=old.sort)
                    old.active = False
                    old.save(update_fields=['active'])
                rule.full_clean()
                rule.save()
        except ValidationError as e:
            return Response(e.message_dict, status=400)
        return Response({'id': rule.pk, 'name': rule.name, 'replaced': rule.pk != old.pk})


class RenumberView(APIView):
    """채번 화면 「번호 일괄 바꾸기」(core/renumber.py). 시스템 관리자만.
    plan: 새 번호 미리보기(저장 안 함). apply: 비밀번호 재입력 → 백업(실패하면 중단) → 고친 계획 적용(하나라도 틀리면 아무것도 안 바꿈)."""
    schema = None

    def post(self, request, pk):
        if not request.user.is_superuser:
            raise PermissionDenied
        rule = get_object_or_404(NumberRule, pk=pk)
        if request.data.get('mode') != 'apply':
            return Response({'rows': [{'old': o, 'new': n, 'memo': m} for o, n, m in renumber.plan(rule)]})
        if not request.user.check_password(str(request.data.get('password') or '')):
            return Response({'detail': '비밀번호가 맞지 않습니다.'}, status=400)
        rows = [(str(r.get('old') or ''), str(r.get('new') or '')) for r in request.data.get('rows') or []]
        dest = os.environ.get('QMS_BACKUP_DIR') or str(Path.home() / 'qms-backup')  # 서버시작.bat과 같은 기본 폴더
        try:
            call_command('backup', dest)
        except (CommandError, OSError) as e:
            return Response({'detail': f'백업에 실패해 바꾸지 않았습니다: {e}'}, status=400)
        try:
            changed = renumber.apply(rule, rows)
        except ValueError as e:
            return Response({'detail': str(e)}, status=400)
        return Response({'changed': changed, 'backup': dest})


class ProjectOptionsView(APIView):
    """품번·검사기준서·관리계획서 목록의 프로젝트 거르기 선택지."""
    schema = None

    def get(self, request):
        require_perm(request.user, 'core.view_item')
        return Response([{'value': 'none', 'label': '프로젝트 없음'}] +
                        [{'value': str(p.pk), 'label': f'{p.name} ({p.customer})'}
                         for p in Project.objects.filter(active=True).select_related('customer')])


class ItemDetailView(APIView):
    schema = None

    def get(self, request, pk):
        require_perm(request.user, 'core.view_item')
        return Response(_detail(get_object_or_404(Item, pk=pk), request.user))

    def put(self, request, pk):
        item = get_object_or_404(Item, pk=pk)  # 권한은 save_item이 확인한다
        d = request.data
        if not isinstance(d, dict):
            return _bad(BAD_BODY)
        tables = {}
        for key in ('bom', 'routing'):
            rows = d.get(key) or []
            if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
                return _bad('목록이어야 합니다.', key)
            tables[key] = rows
        try:
            save_item(item, request.user, d, tables['bom'], tables['routing'], d.get('version'))
        except Stale as e:
            return Response({'detail': str(e)}, status=409)
        return Response(_detail(item, request.user))


def _template(t):
    return {'id': t.pk, 'name': t.name, 'note': t.note,
            'steps': [{'seq': s.seq, 'process': s.process_id, 'label': str(s.process)} for s in t.steps.all()]}


class RoutingTemplateListView(APIView):
    """공정 템플릿 목록과 저장. 같은 이름으로 저장하면 단계를 통째로 바꾼다."""
    schema = None

    def get(self, request):
        require_perm(request.user, 'core.view_item')
        qs = RoutingTemplate.objects.prefetch_related('steps__process')
        return Response([_template(t) for t in qs])

    def post(self, request):
        d = request.data
        if not isinstance(d, dict):
            return _bad(BAD_BODY)
        name = d.get('name')
        if not isinstance(name, str) or not name.strip():
            return _bad('템플릿 이름을 넣으세요.', 'name')
        name = name.strip()[:100]
        t = RoutingTemplate.objects.filter(name=name).first()
        require_perm(request.user, 'core.change_routingtemplate' if t else 'core.add_routingtemplate')
        steps = d.get('steps')
        if not isinstance(steps, list) or not steps or not all(isinstance(r, dict) for r in steps):
            return _bad('공정을 하나 이상 넣으세요.', 'steps')
        seqs = [r.get('seq') for r in steps]
        if not all(type(v) is int and 0 < v < 32768 for v in seqs) or len(set(seqs)) != len(seqs):
            return _bad('순서는 겹치지 않는 1 이상의 정수여야 합니다.', 'steps')
        procs = {p.pk: p for p in Process.objects.filter(pk__in=[r.get('process') for r in steps if type(r.get('process')) is int])}
        if any(r.get('process') not in procs for r in steps):
            return _bad('없는 공정이 있습니다.', 'steps')
        with transaction.atomic():
            status = 200 if t else 201
            t = t or RoutingTemplate.objects.create(name=name)
            note = d.get('note')
            if isinstance(note, str) and note != t.note:
                t.note = note[:200]
                t.save()
            t.steps.all().delete()
            for r in steps:
                RoutingTemplateStep.objects.create(template=t, seq=r['seq'], process=procs[r['process']])
        return Response(_template(t), status=status)


class RoutingTemplateDetailView(APIView):
    schema = None

    def delete(self, request, pk):
        require_perm(request.user, 'core.delete_routingtemplate')
        get_object_or_404(RoutingTemplate, pk=pk).delete()
        return Response(status=204)


class TableView(APIView):
    """모델 전체를 한 표로 읽고 저장하는 화면(공정·고객사별 기한). 하위 클래스가 model·fields·unique·열을 정한다."""
    schema = None
    model = fields = unique = columns = filename = sheet = None

    def _out(self, user):
        app, name = self.model._meta.app_label, self.model._meta.model_name
        return {'version': table_version(self.model),
                'editable': user.has_perm(f'{app}.add_{name}') or user.has_perm(f'{app}.change_{name}'),
                'can_delete': user.is_superuser,
                'rows': [{'id': o.pk, **{f: getattr(o, f'{f}_id' if k == 'fk' else f) for f, k in self.fields.items()}}
                         for o in self.model.objects.order_by(self.unique[0])],
                'options': self.options()}

    def options(self):
        """fk 칸의 고르는 목록 {칸: [{value, label}]}."""
        return {}

    def get(self, request):
        require_perm(request.user, f'{self.model._meta.app_label}.view_{self.model._meta.model_name}')
        out = self._out(request.user)
        if request.query_params.get('export') in ('xlsx', 'pdf'):
            names = {f: {o['value']: o['label'] for o in opts} for f, opts in out['options'].items()}
            rows = [[names[f].get(r[f]) if f in names else r[f] for f in self.fields] for r in out['rows']]
            return export_table(request, self.sheet, self.columns, rows, self.filename)
        return Response(out)

    def put(self, request):
        require_perm(request.user, f'{self.model._meta.app_label}.view_{self.model._meta.model_name}')
        d = request.data
        if not isinstance(d, dict):
            return _bad(BAD_BODY)
        rows = d.get('rows')
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            return _bad('목록이어야 합니다.', 'rows')
        try:
            save_table(self.model, request.user, rows, self.fields, self.unique, d.get('version'))
        except Stale as e:
            return Response({'detail': str(e)}, status=409)
        return Response(self._out(request.user))


class ProcessTableView(TableView):
    model, unique, sheet, filename = Process, ('code',), '공정', '공정.xlsx'
    fields = {'code': 'text', 'name': 'text', 'owner': 'fk'}
    columns = ['공정 코드', '공정명', '공정 담당자']

    def options(self):
        users = get_user_model().objects.filter(is_active=True, is_staff=True).order_by('username')
        return {'owner': [{'value': u.pk, 'label': str(u)} for u in users]}


class ImportProfileListView(APIView):
    schema = None

    def get(self, request):
        require_perm(request.user, 'core.view_importprofile')
        return Response([{'id': p.pk, 'name': p.name, 'target': p.target, 'target_display': p.get_target_display(),
                          'header_row': p.header_row, 'mapping': p.mapping} for p in ImportProfile.objects.order_by('name')])


def _import_perms(target):
    """들여오기는 기존 행을 덮어쓰므로 추가·변경 권한이 모두 필요하다(import_view와 같다)."""
    opts = target.model._meta
    return [f'{opts.app_label}.{a}_{opts.model_name}' for a in ('add', 'change')]


class ImportTargetListView(APIView):
    """빈 양식을 받을 수 있는 종류: 추가·변경 권한이 있고 모듈이 켜진 것만."""
    schema = None

    def get(self, request):
        return Response([{'key': t.key, 'label': t.label, 'headers': headers(t), 'guide': guide(t)}
                         for t in sorted(targets().values(), key=lambda t: t.label)
                         if request.user.has_perms(_import_perms(t)) and active(module_of_model(t.model._meta.label_lower))])


class ImportTemplateView(APIView):
    """종류별 빈 양식(docs/data-flow.md 5절 표준 열 제목). kind=xlsx면 드롭다운·작성 안내가 붙은 엑셀, 아니면 CSV."""
    schema = None

    def get(self, request):
        target = targets().get(request.query_params.get('target', ''))
        if target is None:
            return _bad('들여올 수 없는 종류입니다.', 'target')
        fmt = request.query_params.get('kind', 'csv')
        if fmt not in ('csv', 'xlsx'):
            return _bad('양식 형식은 csv 또는 xlsx입니다.', 'kind')
        for p in _import_perms(target):
            require_perm(request.user, p)
        if fmt == 'xlsx':
            resp = HttpResponse(template_xlsx(target), content_type=XLSX)
        else:
            resp = HttpResponse(template_csv(target), content_type='text/csv; charset=utf-8')
        resp['Content-Disposition'] = content_disposition_header(True, f'{target.label} 양식.{fmt}')
        return resp


class ImportView(APIView):
    schema = None
    parser_classes = [MultiPartParser]

    def post(self, request):
        d = request.data
        if d.get('target'):  # 빈 양식(표준 열 제목)은 설정 없이 들여온다
            target = targets().get(d['target'])
            if target is None:
                return _bad('들여올 수 없는 종류입니다.', 'target')
            profile = standard_profile(target)
        else:
            profile = ImportProfile.objects.filter(pk=d.get('profile')).first() if str(d.get('profile', '')).isdecimal() else None
        if profile is None:
            return _bad('가져오기 설정을 선택하세요.', 'profile')
        if not d.get('file'):
            return _bad('파일을 선택하세요.', 'file')
        if d.get('commit') not in ('0', '1'):
            return _bad('commit 값이 올바르지 않습니다.', 'commit')
        target = target_of(profile)
        if target is None:
            return _bad('이 가져오기 설정의 대상은 더 이상 들여올 수 없습니다.', 'profile')
        for p in _import_perms(target):
            require_perm(request.user, p)
        if d['commit'] == '0':
            return Response(preview_import(profile, d['file'], request.user))
        with transaction.atomic():
            count, errors = run_import(profile, d['file'], request.user)
            if not errors:
                ImportLog.keep(target.model, target.label, d['file'], request.user, count, profile.name if profile.pk else '')
        return Response({'count': count, 'errors': errors})


LOG_LIMIT = 200  # shortcut: 최근 200건만 보여 준다. 더 오래된 기록을 찾아야 하면 기간 검색을 더한다


class ImportLogListView(APIView):
    """확정한 들여오기 기록(docs/data-flow.md 7.4절). 대상 기록 열람 권한이 있는 것만."""
    schema = None

    def get(self, request):
        logs = [log for log in ImportLog.objects.select_related('user')[:LOG_LIMIT] if log.can_view(request.user)]
        return Response([{'id': log.pk, 'created_at': log.created_at, 'user': log.user.username if log.user else '',
                          'label': log.label, 'file_name': log.file_name, 'count': log.count, 'profile': log.profile,
                          'url': f'/api/core/import/logs/{log.pk}/file/'} for log in logs])


class ImportLogFileView(APIView):
    """원본 파일 그대로 받기. 목록과 같은 권한 검사. 꺼진 모듈이면 없는 것처럼 404."""
    schema = None

    def get(self, request, pk):
        log = get_object_or_404(ImportLog, pk=pk)
        if not request.user.has_perm(f"{log.target.split('.')[0]}.view_{log.target.split('.')[1]}"):
            return Response({'detail': '이 기록을 볼 권한이 없습니다.'}, status=403)
        if not log.can_view(request.user):
            raise Http404
        try:
            return FileResponse(log.file.open('rb'), as_attachment=True, filename=log.file_name)
        except OSError:
            raise Http404('파일이 없습니다.')
