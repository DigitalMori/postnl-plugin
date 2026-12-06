"""Buying labels and keeping shipments in step with PostNL (orders are reached only through ports)."""

import base64
import binascii
import logging
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Optional, Protocol

from app.plugins.postnl.address import split_address
from app.plugins.postnl.client import PostNLAPIError, PostNLClient
from app.plugins.postnl.config import PostNLConfig
from app.plugins.postnl.errors import PostNLNotConfiguredError, PostNLShipmentError, PostNLShipmentNotFoundError
from app.plugins.postnl.models import PostNLShipmentORM
from app.plugins.postnl.pickup_points import chosen_pickup_point
from app.plugins.postnl.repository import PostNLShipmentRepository

logger = logging.getLogger(__name__)

MIN_WEIGHT_GRAMS = 1
DELIVERY_ADDRESS_TYPE = "01"
SENDER_ADDRESS_TYPE = "02"
PICKUP_ADDRESS_TYPE = "09"
TRACKING_BASE = "https://jouw.postnl.nl/track-and-trace/"


class IOrderStatusChanger(Protocol):
    def update_status(self, order_id: int, new_status: str, current_user: Optional[Any] = None) -> Any: ...


def tracking_url(barcode: str, country: str, postal_code: str) -> str:
    return f"{TRACKING_BASE}{barcode}-{(country or 'NL').upper()}-{(postal_code or '').replace(' ', '').upper()}"


def _split_name(full: str) -> tuple:
    first, _, last = (full or "").strip().partition(" ")
    return (first, last) if last else ("", first)


def product_code(order: Any, config: PostNLConfig) -> str:
    if chosen_pickup_point(order):
        return config.product_code_pickup
    country = (getattr(order, "shipping_country", None) or "").upper()
    return config.product_code_be if country == "BE" else config.product_code


def _address(kind: str, name: str, line: str, postal_code: str, city: str, country: str) -> Dict[str, Any]:
    street, number = split_address(line)
    first, last = _split_name(name)
    address: Dict[str, Any] = {
        "AddressType": kind, "Name": last, "Street": street, "HouseNr": number,
        "Zipcode": (postal_code or "").replace(" ", "").upper(), "City": city, "Countrycode": (country or "").upper(),
    }
    if first:
        address["FirstName"] = first
    return address


def label_request(order: Any, config: PostNLConfig, barcode: str, now: Optional[datetime] = None) -> Dict[str, Any]:
    """The Shipping API v2 label request body for ``order`` (a customer-facing order DTO)."""
    moment = now or datetime.now(timezone.utc)
    weight = max(int(round(float(getattr(order, "total_weight", 0) or 0) * 1000)), MIN_WEIGHT_GRAMS)
    receiver = _address(
        DELIVERY_ADDRESS_TYPE, getattr(order, "shipping_name", None) or "", getattr(order, "shipping_address", None) or "",
        getattr(order, "shipping_postal_code", None) or "", getattr(order, "shipping_city", None) or "",
        getattr(order, "shipping_country", None) or "",
    )
    addresses = [receiver]
    pickup = chosen_pickup_point(order)
    if pickup:
        addresses.append({
            "AddressType": PICKUP_ADDRESS_TYPE, "CompanyName": str(pickup.get("name") or ""),
            "Street": str(pickup.get("address") or ""), "Zipcode": str(pickup.get("postal_code") or "").replace(" ", "").upper(),
            "City": str(pickup.get("city") or ""), "Countrycode": receiver["Countrycode"],
        })
    sender_street, sender_number = split_address(config.sender_address)
    shipment: Dict[str, Any] = {
        "Addresses": addresses,
        "Barcode": barcode,
        "Dimension": {"Weight": weight},
        "ProductCodeDelivery": product_code(order, config),
        "Reference": str(order.order_number),
    }
    contact = {k: v for k, v in (("Email", getattr(order, "shipping_email", None)), ("TelNr", getattr(order, "shipping_phone", None))) if v}
    if contact:
        shipment["Contacts"] = [{"ContactType": "01", **contact}]
    return {
        "Customer": {
            "CustomerCode": config.customer_code, "CustomerNumber": config.customer_number,
            "Address": {
                "AddressType": SENDER_ADDRESS_TYPE, "CompanyName": config.sender_name, "Street": sender_street,
                "HouseNr": sender_number, "Zipcode": config.sender_postal_code.replace(" ", "").upper(),
                "City": config.sender_city, "Countrycode": config.sender_country,
            },
        },
        "Message": {
            "MessageID": str(order.order_number), "MessageTimeStamp": moment.strftime("%d-%m-%Y %H:%M:%S"),
            "Printertype": "GraphicFile|PDF",
        },
        "Shipments": [shipment],
    }


def _missing_fields(request: Dict[str, Any]) -> list:
    receiver = request["Shipments"][0]["Addresses"][0]
    required = {"name": "Name", "address": "Street", "city": "City", "postal_code": "Zipcode", "country": "Countrycode"}
    return [label for label, key in required.items() if not receiver.get(key)]


def _label_pdf(response: Dict[str, Any]) -> Optional[bytes]:
    for label in response.get("Labels") or []:
        content = label.get("Content") if isinstance(label, dict) else None
        if content:
            try:
                return base64.b64decode(content, validate=False)
            except (binascii.Error, ValueError):
                return None
    return None


class ShipmentService:
    def __init__(
        self,
        client: PostNLClient,
        config: PostNLConfig,
        shipments: PostNLShipmentRepository,
        order_reader: Callable[[int], Any],
        orders: Optional[IOrderStatusChanger] = None,
    ):
        self._client = client
        self._config = config
        self._shipments = shipments
        self._order_reader = order_reader
        self._orders = orders

    def shipment_of(self, order_id: int) -> Optional[PostNLShipmentORM]:
        return self._shipments.for_order(order_id)

    def create_label(self, order_id: int, current_user: Optional[Any] = None, mark_shipped: bool = True) -> PostNLShipmentORM:
        """Idempotent: an order that already has a shipment gets that shipment back."""
        if not self._config.can_buy_labels:
            raise PostNLNotConfiguredError("Set the PostNL API key, customer code, customer number and sender address in the plugin settings.")
        existing = self._shipments.for_order(order_id)
        if existing is not None:
            return existing
        order = self._order_reader(order_id)
        if getattr(order, "delivery_method", "shipping") != "shipping":
            raise PostNLShipmentError("Only orders shipped by courier can get a label.")
        country = (getattr(order, "shipping_country", None) or "").upper()
        if country not in ("NL", "BE"):
            raise PostNLShipmentError("PostNL labels are available for deliveries to the Netherlands and Belgium only.")
        try:
            barcode = self._client.generate_barcode()
            request = label_request(order, self._config, barcode)
            missing = _missing_fields(request)
            if missing:
                raise PostNLShipmentError("The order is missing: " + ", ".join(missing) + ".")
            response = self._client.create_label(request)
        except PostNLAPIError as exc:
            raise PostNLShipmentError(str(exc)) from exc
        pdf = _label_pdf(response)
        if pdf is None:
            raise PostNLShipmentError("Invalid response from PostNL.")
        barcode = str(response.get("Barcode") or barcode)
        receiver = request["Shipments"][0]["Addresses"][0]
        shipment = self._shipments.add(PostNLShipmentORM(
            order_id=order_id, barcode=barcode, label_pdf=pdf, status_message="Label created",
            tracking_url=tracking_url(barcode, receiver["Countrycode"], receiver["Zipcode"]),
        ))
        self._shipments.commit()
        if mark_shipped and self._orders is not None:
            self._mark_shipped(order, current_user)
        return shipment

    def _mark_shipped(self, order: Any, current_user: Optional[Any]) -> None:
        if getattr(order, "status", None) in ("pending", "processing"):
            try:
                self._orders.update_status(order.id, "shipped", current_user)
            except Exception:  # the label is bought and stored: a status refusal must not hide it
                logger.warning("Order %s could not be marked as shipped after its label was created.", order.id, exc_info=True)

    def label_pdf(self, order_id: int) -> bytes:
        shipment = self._shipments.for_order(order_id)
        if shipment is None or not shipment.label_pdf:
            raise PostNLShipmentNotFoundError("No label for this order.")
        return bytes(shipment.label_pdf)

    def cancel(self, order_id: int) -> None:
        """PostNL has no API to void a label: the unused label is discarded here and never scanned."""
        shipment = self._shipments.for_order(order_id)
        if shipment is None:
            raise PostNLShipmentNotFoundError("No shipment for this order.")
        self._shipments.delete(shipment)
        self._shipments.commit()

    def apply_status(self, shipment: PostNLShipmentORM, data: Dict[str, Any]) -> PostNLShipmentORM:
        """Store a Status API ``CurrentStatus.Shipment`` (phase 4 is delivered, kept in ``status_code``)."""
        phase = str((data.get("PhaseCode") if data.get("PhaseCode") not in (None, "") else data.get("StatusCode")) or "")
        if phase:
            shipment.status_code = phase[:20]
        description = data.get("PhaseDescription") or data.get("StatusDescription")
        if description:
            shipment.status_message = str(description)[:200]
        self._shipments.commit()
        return shipment

    def fetch_status(self, shipment: PostNLShipmentORM) -> Dict[str, Any]:
        try:
            return self._client.shipment_status(shipment.barcode)
        except PostNLAPIError as exc:
            raise PostNLShipmentError(str(exc)) from exc
