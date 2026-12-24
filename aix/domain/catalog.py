from decimal import Decimal
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, field_serializer, model_validator

from ..errors import BusinessError


Market = Literal["TOKEN_API", "COMPUTE"]
Currency = Literal["USD", "CNY"]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Region = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
RIGHTS_KIND = {"TOKEN_API": "TOKEN_AUTHORIZATION", "COMPUTE": "COMPUTE_RIGHTS"}
TOKEN_UNITS = ("INPUT_TOKEN", "OUTPUT_TOKEN", "TOKEN", "IMAGE", "REQUEST", "SECOND")
COMPUTE_UNITS = ("GPU_HOUR", "INSTANCE", "RESERVATION", "SERVICE")


class TokenSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: Name
    model_version: Name
    api_type: Literal["TEXT", "IMAGE"] = "TEXT"


class ComputeSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    gpu_model: Name
    gpu_count: Annotated[int, Field(strict=True, gt=0, le=10_000)]
    vram_gb: Annotated[int, Field(strict=True, gt=0, le=1024)]
    physical_region: Region | None = None


RateUnit = Literal["MILLION_TOKEN", "THOUSAND_TOKEN", "SINGLE_TOKEN"]
Industry = Literal["games", "marketing", "design", "mobility", "ai", "training", "other"]
Rate = Annotated[Decimal, Field(ge=0, max_digits=24, decimal_places=12)]


class MarketInfo(BaseModel):
    """Supplier-published comparison data, never used to price or authorize a transaction."""

    model_config = ConfigDict(extra="forbid")

    industry: Industry | None = None
    deployment_region: Region | None = None
    context_window: Annotated[int, Field(strict=True, gt=0, le=1_000_000_000)] | None = None
    rate_unit: RateUnit | None = None
    input_price: Rate | None = None
    output_price: Rate | None = None
    # Coarse, explicitly public region coordinates only. Never derive them from an address.
    map_latitude: Annotated[int, Field(strict=True, ge=-90, le=90)] | None = None
    map_longitude: Annotated[int, Field(strict=True, ge=-180, le=180)] | None = None

    @field_serializer("input_price", "output_price")
    def serialize_rate(self, value: Decimal | None) -> str | None:
        return None if value is None else format(value, "f")

    def for_product(self, market: str, unit: str, api_type: str | None) -> dict | None:
        fields = self.model_dump(mode="json", exclude_none=True)
        prices = self.input_price is not None or self.output_price is not None
        if prices != (self.rate_unit is not None):
            raise BusinessError(422, "Specify a token basis with input or output prices")
        if market == "COMPUTE":
            if fields.keys() - {"industry", "map_latitude", "map_longitude"} or (
                (self.map_latitude is None) != (self.map_longitude is None)
            ):
                raise BusinessError(422, "Provide both public coordinates for a GPU listing")
        elif self.map_latitude is not None or self.map_longitude is not None or (
            prices and (api_type != "TEXT" or unit not in ("TOKEN", "INPUT_TOKEN", "OUTPUT_TOKEN"))
        ) or (self.context_window is not None and api_type != "TEXT"):
            raise BusinessError(422, "Comparison fields do not match this API product")
        return fields or None


class ProductInput(BaseModel):
    supplier_id: str
    name: Name
    market: Market
    specification: TokenSpec | ComputeSpec
    market_info: MarketInfo | None = None
    unit: str
    currency: Currency
    unit_price: Annotated[Decimal, Field(gt=0, max_digits=20, decimal_places=8)]
    service_region: Region

    @model_validator(mode="after")
    def verify_market_fields(self):
        if self.market == "TOKEN_API" and isinstance(self.specification, TokenSpec) and self.unit in TOKEN_UNITS:
            return self
        if self.market == "COMPUTE" and isinstance(self.specification, ComputeSpec) and self.unit in COMPUTE_UNITS:
            return self
        raise ValueError("Specification and native billing unit must match the market")


class ProductView(ProductInput):
    model_config = ConfigDict(from_attributes=True)

    id: str
    supplier_name: str
    eligibility: dict | None = Field(default=None, exclude_if=lambda value: value is None)
    has_cover: bool
    status: Literal["DRAFT", "PUBLISHED"]
    version: int
    paused_at: AwareDatetime | None

    @field_serializer("unit_price")
    def serialize_price(self, unit_price: Decimal) -> str:
        return format(unit_price, "f")
