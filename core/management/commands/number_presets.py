from django.core.management.base import BaseCommand

from core.number_presets import install


class Command(BaseCommand):
    help = '기본 채번 코드 묶음·코드값·규칙(기본 품번·문서·양식·LOT)을 없는 것만 넣는다. 있는 것은 바꾸지 않는다.'

    def handle(self, *args, **options):
        made = install()
        self.stdout.write('\n'.join(made) if made else '모두 이미 있습니다. 바꾼 것이 없습니다.')
