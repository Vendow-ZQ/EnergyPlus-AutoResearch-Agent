"""Model-specific single-measure permissions and explicit capability gaps."""
from collections import defaultdict

from ..energyplus.measures import REGISTRY, compatible_scenario
from .retrofit_options import frozen_options
from ..energyplus.wall_boards import SITE_LIMIT

# Gaps are research questions, never fabricated executable options.
PENDING = {
    "pcm": ("相变材料", "Phase-change material", "缺登记的温度–焓曲线、安装层和整栋 CondFD 对照。"),
    "radiative_cooling": ("屋面辐射制冷", "Roof radiative cooling", "已有宽带灰体对照，光谱选择性与产品性能待验证。"),
}
CAUTIONS = {
    "roof_insulation": "按 ID 原位替换全楼保温层。层热阻与估算屋面 U 值用于研究，未评定防火、防水、热桥与承载。",
    "window_shading": "敏感性试验。须验证受晒率与透射得热，未经遮挡算法复核不得归因。",
    "natural_ventilation": "0.6 ACH 为假设值，须检查实际换气时段。",
    "wall_insulation": SITE_LIMIT,
}
GAPS = {
    "balcony_shading": "缺匹配版本的全楼阳台轮廓与门窗映射。",
    "window_shading": "缺完整的外窗顶边、立面外法线或挑檐参数。",
    "roof_pv": "并网、孤岛与光储供电独立核算，尚未将可用电量反馈给热区。",
    "precooling": "桃源已独立试验 B518 提前开机并关窗，尚未验证整栋提前预冷。",
    "recooling": "桃源分批复冷为独立试验，尚未验证整栋空调用电峰值。",
    "natural_ventilation": "缺全体宿舍可开启窗、通风及事件日程映射。",
}


def capabilities(options, available):
    """Separate discovery from per-scenario authorization."""
    by_type = defaultdict(list)
    for o in options:
        by_type[o["type"]].append(o)
    allowed = {o["id"] for o in available}
    rows = []
    for kind, measure in REGISTRY.items():
        choices = [o for o in by_type[kind] if o["id"] in allowed]
        reason = None
        if not choices:
            reason = ("情景或年度联算与登记条件不符。" if by_type[kind] else
                      GAPS.get(kind, "构件、材料、参数或基准版本未通过全范围核验。"))
        door = kind == "natural_ventilation" and any(o["parameter"]["name"] == "inner_door_policy" for o in by_type[kind])
        labels = ["内玻璃门通风", "Inner glass door ventilation"] if door else list(measure.labels)
        caution = "外窗固定开启 50%，仅控制内门附加换气，保留关门基础交换。" if door else CAUTIONS.get(kind)
        rows.append(dict(type=kind, labels=labels, enabled=bool(choices), reason=reason,
                         caution=caution if choices else None,
                         option_ids=[o["id"] for o in choices]))
    rows.extend(dict(type=k, labels=[zh, en], enabled=False, reason=reason, option_ids=[])
                for k, (zh, en, reason) in PENDING.items())
    return rows


def discover(model, scenario, *, only=None):
    options = frozen_options(model, only=only) if only else frozen_options(model)
    allowed = [o for o in options if compatible_scenario(o, scenario)]
    status = capabilities(options, allowed)
    return allowed, [s for s in status if only is None or s["type"] == only]
