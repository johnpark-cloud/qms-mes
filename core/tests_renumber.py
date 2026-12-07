import csv
import io
import tempfile
from pathlib import Path

from django.core.management import CommandError, call_command
from django.test import TestCase

from core.models import Item, NumberRule
from core.number_presets import install
from core.numbering import auto_values
from core.renumber import apply, plan
from qms.models import Document, DocumentForm


class RenumberTest(TestCase):
    def setUp(self):
        install()
        self.rule = NumberRule.objects.get(name='기본 품번')
        c = auto_values(self.rule, 'RAW')[1]  # 고객사 첫 코드값(0011 시드가 있으면 그것)
        self.n = lambda kind, serial: f'{kind}{c}{serial:03d}'
        Item.objects.create(code=self.n(3, 1), name='이미 규칙 모양', item_type='RAW')
        self.raw = Item.objects.create(code='OLD-1', name='원자재', item_type='RAW')
        self.fin = Item.objects.create(code='OLD-2', name='완제품', item_type='FIN')

    def test_plan_changes_nothing(self):
        self.assertEqual(plan(self.rule), [('OLD-1', self.n(3, 2), ''), ('OLD-2', self.n(1, 1), '')])
        self.assertTrue(Item.objects.filter(code='OLD-1').exists())  # 계획은 저장하지 않는다

    def test_apply_edited_plan_keeps_history(self):
        self.assertEqual(apply(self.rule, [('OLD-1', self.n(3, 2)), ('OLD-2', self.n(1, 5))]), 2)
        self.raw.refresh_from_db()
        self.assertEqual(self.raw.code, self.n(3, 2))
        self.assertEqual(self.raw.history.earliest().code, 'OLD-1')  # 옛 번호는 변경 이력에 남는다
        self.assertTrue(Item.objects.filter(code=self.n(1, 5)).exists())

    def test_apply_rejects_all_when_one_is_wrong(self):
        for rows, word in [([('OLD-1', 'X1')], '모양'), ([('OLD-1', self.n(3, 1))], '이미'),
                           ([('OLD-1', self.n(3, 9)), ('OLD-2', self.n(3, 9))], '겹칩니다'), ([('NOPE', self.n(3, 9))], '없습니다')]:
            with self.assertRaisesMessage(ValueError, word):
                apply(self.rule, [('OLD-2', self.n(1, 1))] + rows)
        self.assertTrue(Item.objects.filter(code='OLD-2').exists())  # 하나라도 틀리면 아무것도 바꾸지 않는다

    def test_form_uses_its_document_number(self):
        doc = Document.objects.create(number='PQ-01', title='절차')
        DocumentForm.objects.create(document=doc, code='OLD-F', name='양식', direction=DocumentForm.IN)
        self.assertEqual(plan(NumberRule.objects.get(name='기본 양식')), [('OLD-F', 'PQ-01-01', '')])
        bad = Document.objects.create(number='OLD-D', title='규칙 밖 문서')
        DocumentForm.objects.create(document=bad, code='OLD-G', name='양식', direction=DocumentForm.IN)
        row = plan(NumberRule.objects.get(name='기본 양식'))[1]
        self.assertEqual(row[:2], ('OLD-G', ''))
        self.assertIn('문서', row[2])  # 결재서를 먼저 다시 매기라는 메모

    def test_command_plan_then_apply(self):
        out = Path(tempfile.mkdtemp()) / 'plan.csv'
        call_command('renumber', '기본 품번', plan=str(out), stdout=io.StringIO())
        rows = list(csv.reader(out.open(encoding='utf-8-sig')))
        self.assertEqual(rows[0], ['지금 번호', '새 번호', '메모'])
        rows[2][1] = self.n(1, 7)  # 엑셀에서 고친 셈
        with out.open('w', encoding='utf-8-sig', newline='') as f:
            csv.writer(f).writerows(rows)
        call_command('renumber', '기본 품번', apply=str(out), stdout=io.StringIO())
        self.assertTrue(Item.objects.filter(code=self.n(1, 7)).exists())
        with self.assertRaises(CommandError):
            call_command('renumber', '없는 규칙', plan=str(out), stdout=io.StringIO())


class RenumberApiTest(TestCase):
    """채번 화면 「번호 일괄 바꾸기」: 미리보기 → 비밀번호 재입력 → 백업 → 적용."""

    def setUp(self):
        from django.contrib.auth.models import User
        install()
        self.rule = NumberRule.objects.get(name='기본 품번')
        self.old = Item.objects.create(code='OLD-1', name='원자재', item_type='RAW')
        self.boss = User.objects.create_superuser('boss', password='pw-boss-1')
        self.client.force_login(self.boss)
        self.url = f'/api/core/numbering/{self.rule.pk}/renumber/'

    def post(self, **data):
        return self.client.post(self.url, data, content_type='application/json')

    def test_preview_saves_nothing(self):
        r = self.post(mode='plan')
        self.assertEqual(r.status_code, 200)
        self.assertEqual([x['old'] for x in r.json()['rows']], ['OLD-1'])
        self.assertTrue(r.json()['rows'][0]['new'])
        self.assertTrue(Item.objects.filter(code='OLD-1').exists())

    def test_apply_needs_password_and_backs_up_first(self):
        from unittest import mock
        new = self.post(mode='plan').json()['rows'][0]['new']
        rows = [{'old': 'OLD-1', 'new': new}]
        with mock.patch('core.api.master.call_command') as backup:
            self.assertEqual(self.post(mode='apply', rows=rows, password='틀림').status_code, 400)
            backup.assert_not_called()
            r = self.post(mode='apply', rows=rows, password='pw-boss-1')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()['changed'], 1)
        self.assertEqual(backup.call_args.args[0], 'backup')
        self.old.refresh_from_db()
        self.assertEqual(self.old.code, new)

    def test_backup_failure_or_bad_row_changes_nothing(self):
        from unittest import mock
        from django.core.management import CommandError
        new = self.post(mode='plan').json()['rows'][0]['new']
        with mock.patch('core.api.master.call_command', side_effect=CommandError('pg_dump 없음')):
            r = self.post(mode='apply', rows=[{'old': 'OLD-1', 'new': new}], password='pw-boss-1')
        self.assertEqual(r.status_code, 400)
        self.assertIn('백업', r.json()['detail'])
        with mock.patch('core.api.master.call_command'):
            r = self.post(mode='apply', rows=[{'old': 'OLD-1', 'new': 'X1'}], password='pw-boss-1')
        self.assertEqual(r.status_code, 400)
        self.assertIn('모양', r.json()['detail'])
        self.assertTrue(Item.objects.filter(code='OLD-1').exists())

    def test_superuser_only(self):
        from django.contrib.auth.models import Permission, User
        staff = User.objects.create_user('staff', password='x', is_staff=True)
        staff.user_permissions.set(Permission.objects.filter(codename__in=['add_numberrule', 'change_numberrule']))
        self.client.force_login(staff)
        self.assertEqual(self.post(mode='plan').status_code, 403)
