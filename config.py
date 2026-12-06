"""Plugin configuration read from the store ``extra_settings`` (SRP: parsing only, no I/O)."""

from dataclasses import dataclass
from typing import Any, Mapping

from app.core.security import decrypt_field

API_KEY_KEY = "postnl_api_key"                # "api_key" in the name: stored encrypted
SANDBOX_KEY = "postnl_sandbox"
CUSTOMER_CODE_KEY = "postnl_customer_code"
CUSTOMER_NUMBER_KEY = "postnl_customer_number"
PRODUCT_CODE_KEY = "postnl_product_code"
PRODUCT_CODE_BE_KEY = "postnl_product_code_be"
PRODUCT_CODE_PICKUP_KEY = "postnl_product_code_pickup"
SENDER_NAME_KEY = "postnl_sender_name"
SENDER_ADDRESS_KEY = "postnl_sender_address"
SENDER_POSTAL_CODE_KEY = "postnl_sender_postal_code"
SENDER_CITY_KEY = "postnl_sender_city"
SENDER_COUNTRY_KEY = "postnl_sender_country"

DEFAULT_PRODUCT_CODE = "3085"       # standard parcel, Netherlands
DEFAULT_PRODUCT_CODE_BE = "4946"    # standard parcel to Belgium
DEFAULT_PRODUCT_CODE_PICKUP = "3533"  # parcel to a PostNL pickup point


def _text(value: Any) -> str:
    return " ".join(str(value or "").split())


def _code(value: Any, default: str) -> str:
    digits = "".join(ch for ch in str(value or "") if ch.isdigit())
    return digits or default


@dataclass(frozen=True)
class PostNLConfig:
    api_key: str = ""
    sandbox: bool = False
    customer_code: str = ""
    customer_number: str = ""
    product_code: str = DEFAULT_PRODUCT_CODE
    product_code_be: str = DEFAULT_PRODUCT_CODE_BE
    product_code_pickup: str = DEFAULT_PRODUCT_CODE_PICKUP
    sender_name: str = ""
    sender_address: str = ""
    sender_postal_code: str = ""
    sender_city: str = ""
    sender_country: str = "NL"

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    @property
    def has_sender(self) -> bool:
        return bool(self.sender_name and self.sender_address and self.sender_postal_code and self.sender_city and len(self.sender_country) == 2)

    @property
    def can_buy_labels(self) -> bool:
        return self.configured and bool(self.customer_code and self.customer_number) and self.has_sender

    @classmethod
    def from_settings(cls, extra: Mapping[str, Any]) -> "PostNLConfig":
        return cls(
            api_key=(decrypt_field(extra.get(API_KEY_KEY, "")) or "").strip(),
            sandbox=extra.get(SANDBOX_KEY) in (True, "true", "True", "1", 1),
            customer_code=_text(extra.get(CUSTOMER_CODE_KEY)).upper(),
            customer_number=_text(extra.get(CUSTOMER_NUMBER_KEY)),
            product_code=_code(extra.get(PRODUCT_CODE_KEY), DEFAULT_PRODUCT_CODE),
            product_code_be=_code(extra.get(PRODUCT_CODE_BE_KEY), DEFAULT_PRODUCT_CODE_BE),
            product_code_pickup=_code(extra.get(PRODUCT_CODE_PICKUP_KEY), DEFAULT_PRODUCT_CODE_PICKUP),
            sender_name=_text(extra.get(SENDER_NAME_KEY)),
            sender_address=_text(extra.get(SENDER_ADDRESS_KEY)),
            sender_postal_code=_text(extra.get(SENDER_POSTAL_CODE_KEY)),
            sender_city=_text(extra.get(SENDER_CITY_KEY)),
            sender_country=_text(extra.get(SENDER_COUNTRY_KEY)).upper() or "NL",
        )
