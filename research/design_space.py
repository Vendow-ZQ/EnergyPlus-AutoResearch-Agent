"""Model-specific single-measure permissions and explicit capability gaps."""
from collections import defaultdict

from ..energyplus.measures import REGISTRY, compatible_scenario
from .retrofit_options import frozen_options

# Gaps are research questions, never fabricated executable options.
PENDING = {
    "pcm": ("相变材料", "Phase-change material", "缺登记的温度–焓曲线、安装层和整栋 CondFD 对照。"),
    "radiative_cooling": ("辐射制冷", "Radiative cooling", "缺光谱/有效长波模型、材料依据及天空净辐射核验。"),
}
CAUTIONS = {
    "window_shading": "敏感性试验。须验证受晒率与透射得热，未经遮挡算法复核不得归因。",
    "natural_ventilation": "0.6 ACH 为假设值，须检查实际换气时段。",
    "wall_insulation": "保温物性沿用代理材料，未核定实物产品。",
}
GAPS = {
    "balcony_shading": "缺匹配版本的全楼阳台轮廓与门窗映射。",
    "window_shading": "缺完整的外窗顶边、立面外法线或挑檐参数。",
    "roof_pv": "无整栋发电及孤岛供电审计。并网脱网试验不能代表断电供冷。",
    "precooling": "缺整栋可核对设温、供电及实际冷量的预冷控制。",
    "recooling": "缺整栋可核对设温、供电及实际冷量的复冷控制。",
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
        rows.append(dict(type=kind, labels=list(measure.labels), enabled=bool(choices), reason=reason,
                         caution=CAUTIONS.get(kind) if choices else None,
                         option_ids=[o["id"] for o in choices]))
    rows.extend(dict(type=k, labels=[zh, en], enabled=False, reason=reason, option_ids=[])
                for k, (zh, en, reason) in PENDING.items())
    return rows


def discover(model, scenario):
    options = frozen_options(model)
    allowed = [o for o in options if compatible_scenario(o, scenario)]
    return allowed, capabilities(options, allowed)
