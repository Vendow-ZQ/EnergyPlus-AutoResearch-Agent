"""User-supplied settings for the two-round glazing study."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator


Identifier = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}$")]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]


class GlazingVariant(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    id: Identifier
    shgc: float = Field(ge=0, le=1)


class StudyContract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    model_id: Identifier
    revision: Identifier
    scenario: Name
    zone: Name
    window: Name
    threshold_c: float = Field(allow_inf_nan=False)
    metric: Literal["degree_hours_above_threshold_c_h"]
    max_rounds: Literal[2]
    timeout_seconds: int = Field(default=600, ge=1, le=1800)
    first_variant: Identifier
    variants: list[GlazingVariant] = Field(min_length=3, max_length=12)

    @model_validator(mode="after")
    def validate_variants(self) -> "StudyContract":
        ids = {variant.id for variant in self.variants}
        if self.first_variant not in ids or len(ids) != len(self.variants):
            raise ValueError("Use unique variant IDs and choose the first variant from that list.")
        if len({variant.shgc for variant in self.variants}) != len(self.variants):
            raise ValueError("Each variant must have a distinct SHGC.")
        return self
