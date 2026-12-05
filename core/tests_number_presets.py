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
