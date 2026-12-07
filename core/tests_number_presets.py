import datetime
import io

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase

from core.models import CodeGroup, CodeValue, NumberRule
from core.number_presets import install
from core.numbering import auto_values, next_number


class NumberPresetsTest(TestCase):
    def test_install_adds_only_missing(self):
        before = NumberRule.objects.order_by('-sort').values_list('sort', flat=True).first() or 0
        made = install()
        self.assertIn('규칙 기본 LOT', made)
        lot = CodeGroup.objects.get(name='LOT구분')
        self.assertEqual(sorted(CodeValue.objects.filter(group=lot.key).values_list('code', 'item_type')),
                         [('F', 'FIN'), ('R', 'RAW'), ('S', 'SEMI')])
        rules = NumberRule.objects.filter(name__startswith='기본 ')
        self.assertEqual(rules.count(), 4)
        self.assertTrue(all(r.sort > before for r in rules))  # 지금 쓰는 규칙보다 뒤
        doc_kind = CodeGroup.objects.get(name='관리표준 문서구분')  # 0011 코드값이 있는 묶음은 그대로
        self.assertFalse(CodeValue.objects.filter(group=doc_kind.key, code='S').exists())
        self.assertEqual(install(), [])  # 두 번째는 아무것도 하지 않는다

    def test_examples(self):
        install()
        lot = NumberRule.objects.get(name='기본 LOT')
        self.assertEqual(next_number(lot, auto_values(lot, 'RAW'), on=datetime.date(2026, 12, 5)), 'R261205001')
        doc = NumberRule.objects.get(name='기본 문서')
        self.assertEqual(next_number(doc, ['P', 'Q']), 'PQ-01')

    def test_command_and_api(self):
        call_command('number_presets', stdout=io.StringIO())
        self.assertTrue(NumberRule.objects.filter(name='기본 품번').exists())
        self.client.force_login(User.objects.create_user('nope', password='x', is_staff=True))
        self.assertEqual(self.client.post('/api/core/numbering/presets/').status_code, 403)
        self.client.force_login(User.objects.create_superuser('boss', password='x'))
        r = self.client.post('/api/core/numbering/presets/')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()['made'], [])


class NumberRuleReplaceTest(TestCase):
    """「고치기」: 틀·이름이 바뀌면 새 규칙을 만들고 옛 규칙을 사용 중지한다(규칙 잠금 유지)."""

    def setUp(self):
        install()
        self.client.force_login(User.objects.create_superuser('boss', password='x'))
        self.old = NumberRule.objects.get(name='기본 LOT')

    def post(self, **values):
        from core.grid import record_version
        body = {'name': self.old.name, 'pattern': self.old.pattern, 'item_type': self.old.item_type,
                'version': record_version(self.old, ()), **values}
        return self.client.post(f'/api/core/numbering/{self.old.pk}/replace/', body, content_type='application/json')

    def test_new_pattern_makes_new_rule_and_stops_old(self):
        r = self.post(pattern='{LOT구분}-{날짜}-{일련3}')
        self.assertEqual(r.status_code, 200, r.content)
        new = NumberRule.objects.get(pk=r.json()['id'])
        self.old.refresh_from_db()
        self.assertFalse(self.old.active)
        self.assertEqual(self.old.pattern, '{LOT구분}{날짜}{일련3}')  # 옛 규칙 틀은 그대로
        self.assertEqual((new.name, new.target, new.sort, new.active), ('기본 LOT 2', 'LOT', self.old.sort, True))

    def test_only_item_type_edits_in_place(self):
        r = self.post(item_type='RAW')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()['id'], self.old.pk)
        self.old.refresh_from_db()
        self.assertEqual((self.old.item_type, self.old.active), ('RAW', True))

    def test_bad_pattern_stale_and_permission(self):
        self.assertEqual(self.post(pattern='{없는묶음}{일련3}').status_code, 400)
        self.assertTrue(NumberRule.objects.get(pk=self.old.pk).active)  # 실패하면 옛 규칙도 그대로
        self.assertEqual(self.post(pattern='{날짜}{일련3}', version=-1).status_code, 409)
        self.client.force_login(User.objects.create_user('nope', password='x', is_staff=True))
        self.assertEqual(self.post(pattern='{날짜}{일련3}').status_code, 403)
