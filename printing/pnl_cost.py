"""🧾 قايمة الدخل وتكلفة الخامات الناقصة (ملاحظة Instinct).

تكلفة الخامات في قايمة الدخل جاية من القيود: الأوردر المسلّم اللي محدش سجّل عليه خامات بيدخل بتكلفة صفر،
فالقايمة بتطلع هامش ١٠٠٪ وهو رقم مش حقيقي. هنا بنعدّ الأوردرات دي عشان القايمة تقول إن التكلفة ناقصة
بدل ما تعرض ربح نهائي. الحسبة لحظية، فلو الخامات اتسجّلت بعدين الأوردر بيطلع من القايمة لوحده.
"""
from django.db.models import Exists, OuterRef


def orders_missing_cost(delivered_orders):
    """الأوردرات المسلّمة اللي ولا مهمة فيها عليها خامات مصروفة ولا استهلاك متر متسجل."""
    from printing.models import PrintJob, PrintJobMaterial, RollConsumption
    has_cost = PrintJob.objects.filter(order=OuterRef('pk')).filter(
        Exists(PrintJobMaterial.objects.filter(job=OuterRef('pk')))
        | Exists(RollConsumption.objects.filter(job=OuterRef('pk'))))
    return (delivered_orders.annotate(_has_cost=Exists(has_cost)).filter(_has_cost=False)
            .order_by('date_delivered'))
