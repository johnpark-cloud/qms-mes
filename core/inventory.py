"""ERP I3 재고 현황: 품목별 LOT 잔량(입고 − 투입 − 출하 + 조정), 보류 수량, 가용 수량."""
from decimal import Decimal

from django.db.models import DecimalField, Exists, OuterRef, Subquery, Sum, Value
from django.db.models.functions import Coalesce

from .models import Hold, Lot, LotLink, Shipment, StockAdjustment


def _sum(model, field):
    q = model.objects.filter(**{field: OuterRef('pk')}).values(field).annotate(s=Sum('qty')).values('s')
    return Coalesce(Subquery(q), Value(Decimal(0)), output_field=DecimalField(max_digits=14, decimal_places=3))


def stock():
    """품목 행 목록. 잔량 0인 LOT은 빼고, 잔량이 음수인 LOT 수는 short(투입·출하 초과 경고, 막지는 않음)."""
    lots = (Lot.objects.select_related('item')
            .annotate(used=_sum(LotLink, 'parent'), shipped=_sum(Shipment, 'lot'), adjusted=_sum(StockAdjustment, 'lot'),
                      held=Exists(Hold.objects.filter(lot=OuterRef('pk'), released_at__isnull=True)))
            .order_by('item__code', 'number'))
    items = {}
    for lot in lots:
        left = lot.qty - lot.used - lot.shipped + lot.adjusted
        if left == 0:
            continue
        it = lot.item
        row = items.setdefault(it.pk, {'id': it.pk, 'code': it.code, 'name': it.name, 'type': it.get_item_type_display(),
                                       'lots': 0, 'on_hand': Decimal(0), 'held': Decimal(0), 'short': 0, 'lot_rows': []})
        row['lots'] += 1
        row['on_hand'] += left
        row['held'] += left if lot.held and left > 0 else 0
        row['short'] += left < 0
        row['lot_rows'].append({'id': lot.pk, 'number': lot.number, 'on_hand': left, 'on_hold': lot.held,
                                'created_at': lot.created_at})
    for row in items.values():
        row['available'] = row['on_hand'] - row['held']
    return list(items.values())
