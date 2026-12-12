"""Location of the Taoyuan case-specific control approvals."""

from pathlib import Path


CONFIG = Path(__file__).resolve().parents[1] / "configs/cases/taoyuan_b518_controls.json"
EVENT = {"scenario": "outage", "outage_date": "2026-08-09", "start_hour": 0, "outage_hours": 24}
