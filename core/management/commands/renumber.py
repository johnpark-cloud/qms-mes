import csv

from django.core.management.base import BaseCommand, CommandError

from core import renumber
from core.models import NumberRule


class Command(BaseCommand):
    help = ('규칙 모양이 아닌 번호를 규칙대로 다시 매긴다. --plan 파일로 계획(CSV)을 만들고, '
            '새 번호 칸을 고친 뒤 --apply 파일로 적용한다. 운영 DB에 적용하기 전에 backup을 먼저 한다.')

    def add_arguments(self, parser):
        parser.add_argument('rule', help='규칙 이름. 예: 기본 품번')
        mode = parser.add_mutually_exclusive_group(required=True)
        mode.add_argument('--plan', help='계획을 쓸 CSV 파일 (지금 번호, 새 번호, 메모)')
        mode.add_argument('--apply', help='적용할 CSV 파일. 새 번호가 빈 줄은 건너뛴다')

    def handle(self, rule, plan=None, apply=None, **options):
        found = NumberRule.objects.filter(name=rule).first()
        if found is None:
            raise CommandError(f'규칙 "{rule}"이(가) 없습니다.')
        if plan:
            rows = renumber.plan(found)
            with open(plan, 'w', encoding='utf-8-sig', newline='') as f:
                writer = csv.writer(f)
                writer.writerow(renumber.HEAD)
                writer.writerows(rows)
            self.stdout.write(f'{len(rows)}건 계획을 {plan}에 썼습니다. 새 번호 칸을 확인·수정한 뒤 --apply로 적용하세요.')
            return
        with open(apply, encoding='utf-8-sig', newline='') as f:
            rows = [r[:2] for r in list(csv.reader(f))[1:] if len(r) >= 2]
        try:
            n = renumber.apply(found, rows)
        except ValueError as e:
            raise CommandError(str(e))
        self.stdout.write(f'{n}건 번호를 바꿨습니다. 옛 번호는 변경 이력과 계획 파일에 남습니다.')
