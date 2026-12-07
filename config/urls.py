from django.conf import settings
from django.contrib import admin
from django.contrib.admin.views.decorators import staff_member_required
from django.urls import include, path, re_path
from django.views.generic import RedirectView
from django.views.static import serve

from core import views as core_views
from personal import api as personal_api, views as personal_views
from qms import views as qms_views

urlpatterns = [
    path('', RedirectView.as_view(url='/app/todo')),
    path('admin/', admin.site.urls),
    path('api/personal/me/', personal_api.MeView.as_view()),
    path('api/personal/leave/<int:pk>/', personal_api.LeaveUseView.as_view()),
    path('api/personal/payslip/', personal_api.PayslipView.as_view()),
    path('api/personal/payslip/<int:pk>/', personal_api.PayslipView.as_view()),
    path('api/personal/payslip/read/', personal_api.PayslipReadView.as_view()),
    path('api/', include('core.api.urls')),
    path('app/', core_views.spa),
    path('app/audit', core_views.spa, name='app_audit'),
    re_path(r'^app/(?P<rest>.*)$', core_views.spa),
    path('me/', core_views.go('/app/me'), name='me'),
    path('me/payslip/<int:pk>/file/', personal_views.payslip_file, name='payslip_file'),
    # 옛 서버 화면은 새 화면(React)으로 넘긴다. 이름은 reverse()·메뉴·검색이 그대로 쓴다
    path('todo/', core_views.go('/app/todo'), name='todo'),
    path('overview/', core_views.go('/app/overview'), name='overview'),
    path('ledger/', core_views.go('/app/ledger'), name='ledger'),
    path('documents/', core_views.go('/app/documents'), name='documents'),
    path('search/', core_views.search, name='search'),
    path('trace/', core_views.go('/app/trace'), name='trace'),
    path('nc/new/', core_views.go('/app/nc-new'), name='nc_quick'),
    path('nc/<int:pk>/mail/', core_views.go(lambda pk: f'/app/nc-mail/{pk}'), name='nc_mail'),
    path('import/', core_views.go('/app/import'), name='import'),
    path('numbering/', core_views.go('/app/numbering'), name='numbering'),
    path('approve/<str:app_label>/<str:model_name>/<int:pk>/', core_views.go(core_views.record_page), name='approve'),
    path('request/<str:kind>/<str:app_label>/<str:model_name>/<int:pk>/', core_views.go(core_views.record_page), name='edit_request'),
    path('request/<int:pk>/decide/', core_views.go(lambda pk: f'/app/requests/{pk}'), name='edit_request_decide'),
    path('spc/<int:char_id>/', core_views.go(lambda char_id: f'/app/spc/{char_id}'), name='spc'),
    path('kpi/', core_views.go('/app/kpi'), name='kpi'),
    path('suppliers/', core_views.go('/app/suppliers'), name='suppliers'),
    path('customers/', core_views.go('/app/customers'), name='customers'),
    path('inventory/', core_views.go('/app/inventory'), name='inventory'),
    path('process-monitor/', core_views.go('/app/process-monitor'), name='process_monitor'),
    path('flow/', core_views.go('/app/flow'), name='flow'),
    path('audit-pack/', core_views.go('/app/audit-pack'), name='audit_pack'),
    path('clauses/', core_views.go('/app/clauses'), name='clauses'),
    path('skills/', core_views.go('/app/skills'), name='skills'),
    path('memo/new/', core_views.go('/app/memos'), name='memo_new'),
    path('memo/<int:pk>/edit/', core_views.go('/app/memos'), name='memo_edit'),
    path('memo/inbox/', core_views.go('/app/memos'), name='memo_inbox'),
    path('inspect/', core_views.go('/app/inspect'), name='inspect'),
    path('inspect/lot/', core_views.go('/app/inspect'), name='inspect_lot'),
    path('inspect/receive/', core_views.go('/app/inspect'), name='inspect_receive'),
    path('inspect/<int:lot_id>/<int:spec_id>/', core_views.go(lambda lot_id, spec_id: f'/app/inspect/{lot_id}/{spec_id}'), name='inspect_form'),
    path('brand/logo', core_views.brand_logo, name='brand_logo'),
    path('nc/<int:pk>/photos.zip', core_views.nc_photos_zip, name='nc_photos_zip'),
    path('attachments/<int:pk>/', core_views.attachment_download, name='attachment_download'),
    path('print/<str:app_label>/<str:model_name>/<int:pk>/', core_views.print_view, name='print'),
    path('report/<int:template_id>/<int:pk>/', qms_views.excel_report, name='excel_report'),
    path('audit-pack/zip/', qms_views.audit_pack_zip, name='audit_pack_zip'),
    # 문서 원본은 로그인한 사용자에게만 (DEBUG=0 사내망 서비스에서도 동작)
    re_path(r'^media/(?P<path>.*)$', staff_member_required(serve), {'document_root': settings.MEDIA_ROOT}),
]
