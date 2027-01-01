from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints


Country = Annotated[str, StringConstraints(pattern=r"^[A-Z]{2}$")]
COUNTRIES = """
CN HK MO US CA SG JP AD AE AF AG AI AL AM AO AQ AR AS AT AU AW AX AZ BA BB BD BE BF BG BH BI BJ BL BM BN BO
BQ BR BS BT BV BW BY BZ CC CD CF CG CH CI CK CL CM CO CR CU CV CW CX CY CZ DE DJ DK DM DO DZ EC EE EG EH
ER ES ET FI FJ FK FM FO FR GA GB GD GE GF GG GH GI GL GM GN GP GQ GR GS GT GU GW GY HM HN HR HT HU ID IE
IL IM IN IO IQ IR IS IT JE JM JO KE KG KH KI KM KN KP KR KW KY KZ LA LB LC LI LK LR LS LT LU LV LY MA MC
MD ME MF MG MH MK ML MM MN MP MQ MR MS MT MU MV MW MX MY MZ NA NC NE NF NG NI NL NO NP NR NU NZ OM PA PE
PF PG PH PK PL PM PN PR PS PT PW PY QA RE RO RS RU RW SA SB SC SD SE SH SI SJ SK SL SM SN SO SR SS ST SV SX
SY SZ TC TD TF TG TH TJ TK TL TM TN TO TR TT TV TW TZ UA UG UM UY UZ VA VC VE VG VI VN VU WF WS YE YT ZA ZM ZW
""".split()


def country_code(code):
    if code not in COUNTRIES:
        raise ValueError("Unknown country code")
    return code


def unique(codes):
    if len(codes) != len(set(codes)):
        raise ValueError("Duplicate country code")
    return codes


RegionCode = Annotated[Country, AfterValidator(country_code)]
Codes = Annotated[list[RegionCode], Field(max_length=len(COUNTRIES)), AfterValidator(unique)]


def scope_changed(product, registration, *, verified_only=False) -> bool:
    scope = product.region_scope
    return bool(scope) and (
        (verified_only and scope.get("reviewed") is not True)
        or scope.get("registration_country") != registration
        or scope.get("product_version") != product.version
        or scope.get("deployment_label") != (product.market_info or {}).get("deployment_region")
    )


def eligibility(product, registration, policy, preferences, required=None, *, verified_only=False):
    scope = product.region_scope or {}
    service = scope.get("service_countries")
    actual = scope.get("deployment_country")
    suppliers = policy.get("supplier_countries")
    deployments = policy.get("deployment_countries")
    country = policy.get("buyer_country")
    code = "eligible"
    target = "product"
    changed = scope_changed(product, registration, verified_only=verified_only)
    if changed:
        actual = service = None
    if registration not in COUNTRIES:
        registration = None
    if preferences is not None and registration not in preferences:
        code = "preference"
    elif changed:
        code = "unknown"
    elif verified_only and policy.get("reviewed") is not True:
        code = "unknown"
        target = "buyer"
    elif suppliers is not None and (not registration or not scope):
        code = "unknown"
    elif suppliers is not None and registration not in suppliers:
        code = "supplier"
    elif service is not None and not country:
        code = "unknown"
        target = "buyer"
    elif service is not None and country not in service:
        code = "service"
    elif (required or deployments is not None) and not actual:
        code = "unknown"
    elif (required and actual != required) or (deployments is not None and actual not in deployments):
        code = "deployment"
    elif not actual or service is None or not registration:
        # Untyped historical coverage may be discussed if no applicable restriction requires it.
        code = "unknown" if verified_only else "pending"
    return {
        "code": code,
        **({"review_target": target} if code == "unknown" else {}),
        "can_inquire": code in ("eligible", "pending"),
        "supplier_country": registration,
        "deployment_country": actual,
        "service_countries": service,
    }


class RegionalReview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$", exclude=True)
    verification_reference: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240, pattern=r"^[^\x00]+$"),
    ] | None = Field(default=None, exclude=True)


class ProcurementRegions(RegionalReview):
    # Registration is distinct from the buyer's purchasing jurisdiction.
    registration_country: RegionCode | None = Field(default=None, exclude=True)
    buyer_country: RegionCode | None = None
    supplier_countries: Codes | None = None
    deployment_countries: Codes | None = None


class SupplyRegions(RegionalReview):
    service_countries: Codes | None = None
    deployment_country: RegionCode | None = None
