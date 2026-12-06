from typing import Any, Dict, List, Optional

from fastapi import APIRouter

from app.core.i18n import N_
from app.core.plugins import BasePlugin
from app.plugins.postnl.client import PostNLClient
from app.plugins.postnl.config import (
    API_KEY_KEY, CUSTOMER_CODE_KEY, CUSTOMER_NUMBER_KEY, PRODUCT_CODE_BE_KEY, PRODUCT_CODE_KEY, PRODUCT_CODE_PICKUP_KEY,
    SANDBOX_KEY, SENDER_ADDRESS_KEY, SENDER_CITY_KEY, SENDER_COUNTRY_KEY, SENDER_NAME_KEY, SENDER_POSTAL_CODE_KEY, PostNLConfig,
)
from app.plugins.postnl.models import PostNLShipmentORM
from app.plugins.postnl.pickup_points import pickup_points_near
from app.plugins.postnl.repository import PostNLShipmentRepository
from app.plugins.postnl.router import MANAGE_PERMISSION, router as postnl_router
from app.repositories.settings import SettingsRepository

ORDER_PANEL_TEMPLATE = "postnl/templates/order_label_overlay.jinja2"


def _field(key: str, label: str, description: str, kind: str = "text", default: Any = "") -> Dict[str, Any]:
    return {"key": key, "label": label, "type": kind, "default": default, "description": description}


class PostNLPlugin(BasePlugin):
    """Shipping labels, tracking numbers and delivery status through the PostNL APIs (Netherlands and Belgium)."""

    id = "postnl"
    name = "PostNL"
    version = "1.0.0"
    description = "Buy PostNL labels for orders from the back office, offer PostNL pickup points and keep tracking and delivery status in sync."
    author = "ZenShop Team"

    def get_models(self) -> List[Any]:
        return [PostNLShipmentORM]

    def get_api_router(self) -> Optional[APIRouter]:
        return postnl_router

    def get_backoffice_overlays(self) -> List[Dict[str, str]]:
        return [{"template": ORDER_PANEL_TEMPLATE, "permission": MANAGE_PERMISSION}]

    def get_shipment_tracking(self, order_id: int, session: Any) -> Optional[Dict[str, str]]:
        """Carrier and tracking of the order's shipment, for the "order shipped" email."""
        shipment = PostNLShipmentRepository(session).for_order(order_id)
        if shipment is None or not shipment.barcode:
            return None
        return {"carrier_name": "PostNL", "tracking_code": shipment.barcode, "tracking_url": shipment.tracking_url or ""}

    def get_pickup_points(self, country: str, postal_code: str, session: Any) -> List[Dict[str, Any]]:
        """PostNL pickup points near the address, for the checkout chooser (none until the API key is set)."""
        store = SettingsRepository(session).get_settings(1)
        config = PostNLConfig.from_settings(getattr(store, "extra_settings", None) or {})
        if not config.configured or country.upper() not in ("NL", "BE"):
            return []
        return pickup_points_near(PostNLClient(config), country, postal_code)

    def get_extra_settings_schema(self) -> List[Dict[str, Any]]:
        return [
            _field(API_KEY_KEY, N_("PostNL API key"), N_("API key of your PostNL developer account (developer.postnl.nl). Stored encrypted.")),
            _field(SANDBOX_KEY, N_("PostNL sandbox"), N_("Use the PostNL sandbox environment instead of production (the sandbox needs its own API key)."), "boolean", False),
            _field(CUSTOMER_CODE_KEY, N_("PostNL customer code"), N_("Your PostNL customer code (up to four letters, e.g. DEVC).")),
            _field(CUSTOMER_NUMBER_KEY, N_("PostNL customer number"), N_("Your PostNL customer number (eight digits).")),
            _field(PRODUCT_CODE_KEY, N_("Product code (Netherlands)"), N_("PostNL product code for domestic parcels; empty uses 3085 (standard parcel).")),
            _field(PRODUCT_CODE_BE_KEY, N_("Product code (Belgium)"), N_("PostNL product code for parcels to Belgium; empty uses 4946.")),
            _field(PRODUCT_CODE_PICKUP_KEY, N_("Product code (pickup point)"), N_("PostNL product code for parcels to a pickup point; empty uses 3533.")),
            _field(SENDER_NAME_KEY, N_("Sender: name"), N_("Name or company printed as the sender on labels.")),
            _field(SENDER_ADDRESS_KEY, N_("Sender: street and number"), N_("Street and house number the parcels are sent from.")),
            _field(SENDER_POSTAL_CODE_KEY, N_("Sender: postal code"), N_("Postal code of the sender address.")),
            _field(SENDER_CITY_KEY, N_("Sender: city"), N_("City of the sender address.")),
            _field(SENDER_COUNTRY_KEY, N_("Sender: country"), N_("Two-letter ISO country code of the sender address (default NL).")),
        ]
