"""사이드바 묶음: 상위 메뉴만 보이고 하위 메뉴는 화면 위 탭(parent), 묶음 제목은 한눈에 보기(hub)."""
from django.contrib.auth.models import Group, Permission, User
from django.test import TestCase

from core.nav import NAV, NO_HUB, SUB


def nav_of(client):
    return {g['group']: g for g in client.get('/api/auth/me/').json()['nav']}


class NavTreeTest(TestCase):
    def test_sub_menus_point_to_parents_in_same_group(self):
        for _, items in NAV:
            labels = [label for label, _, _ in items]
            for label in labels:
                if label in SUB:
                    self.assertIn(SUB[label], labels, label)
                    self.assertLess(labels.index(SUB[label]), labels.index(label), label)  # 상위 메뉴가 먼저
        self.assertTrue(set(NO_HUB) <= {name for name, _ in NAV})

    def test_me_nav_has_hub_flag_and_parent(self):
        admin = User.objects.create_superuser('root', password='pw')
        self.client.force_login(admin)
        nav = nav_of(self.client)
        self.assertFalse(nav['통합 업무 홈']['hub'])
        self.assertFalse(nav['분석 및 보고서']['hub'])
        self.assertTrue(nav['품질보증 및 개선']['hub'])
        items = {i['label']: i for g in nav.values() for i in g['items']}
        self.assertEqual(items['체크리스트·증적']['parent'], '심사 관리')
        self.assertEqual(items['심사 자료 출력']['parent'], '심사 관리')
        self.assertEqual(items['생산실적']['parent'], '작업지시')
        self.assertEqual([items[k]['parent'] for k in ('교육 이력', '역량 평가', '고객 만족도')],
                         ['역량 매트릭스', '역량 매트릭스', '고객 평가'])  # 새 메뉴도 한 화면 탭으로 묶는다
        self.assertEqual([items[k]['parent'] for k in ('문서 배포', '기록 보존 기간')], ['문서 체계', '문서 체계'])
        self.assertEqual(items['수주 품목']['parent'], '수주')
        # 업무 흐름은 영업·생산·품질 모두 보는 화면이라 홈 묶음에 둔다
        self.assertIn('업무 흐름', [i['label'] for i in nav['통합 업무 홈']['items']])
        self.assertNotIn('parent', items['업무 흐름'])
        self.assertEqual(items['품질비용(COPQ)']['parent'], '품질 KPI')
        self.assertEqual(items['발주 품목']['parent'], '발주')
        self.assertEqual(items['재고 조정']['parent'], '재고 현황')
        self.assertEqual(items['비가동']['parent'], '설비·예방보전')
        self.assertEqual(items['불량 유형별 수량']['parent'], '작업지시')
        self.assertEqual(items['설계변경(ECO)']['parent'], '변경점 관리(4M)')
        self.assertEqual([items[k]['parent'] for k in ('검사기준서', '관리계획서', 'FMEA 조치')], ['문서 체계'] * 3)  # 기술 문서도 문서 체계 탭
        self.assertEqual(items['LPA(계층 감사)']['parent'], '심사 관리')
        self.assertEqual((items['초도품 검사(FAI)']['parent'], items['초도품 검사(FAI)']['href']), ('검사 입력', '/app/r/qms/faireport'))
        self.assertEqual(items['교정 이력']['href'], '/app/r/qms/gaugecalibration')
        self.assertNotIn('parent', items['심사 관리'])
        self.assertNotIn('한눈에 보기', items)
        for old in ('작업 실적', '변경 이력 조회', '모듈 켜기/끄기', '전체 메뉴', '사용자 정의 칸', '번호 규칙'):
            self.assertNotIn(old, items)

    def test_child_without_visible_parent_stands_alone(self):
        u = User.objects.create_user('viewer', password='pw', is_staff=True)
        u.user_permissions.add(Permission.objects.get(codename='view_inspection'))
        self.client.force_login(u)
        items = {i['label']: i for g in nav_of(self.client).values() for i in g['items']}
        self.assertNotIn('검사 입력', items)  # qms.add_inspection 없음
        self.assertNotIn('parent', items['검사 기록'])

    def test_role_sees_grouped_quality_menus(self):
        u = User.objects.create_user('lead', password='pw', is_staff=True)
        u.groups.add(Group.objects.get(name='품질팀장'))
        self.client.force_login(u)
        g = nav_of(self.client)['품질보증 및 개선']
        tops = [i['label'] for i in g['items'] if 'parent' not in i]
        self.assertEqual(tops[0], '부적합(NCR)')
        self.assertNotIn('보류', tops)
        self.assertIn('감사 추적', [i['label'] for x in nav_of(self.client).values() for i in x['items']])
