"""교육·역량(H3): 역량 매트릭스 — 작업자 × 공정·기술, 칸마다 최신 평가 수준과 만료 여부."""
from django.utils import timezone
from rest_framework.response import Response
from rest_framework.views import APIView

from core.api.permissions import require_perm
from qms.training import matrix


class SkillMatrixView(APIView):
    schema = None

    def get(self, request):
        require_perm(request.user, 'qms.view_competency')
        return Response(matrix(timezone.localdate()))
