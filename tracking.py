"""Delivery sync: PostNL is polled on demand (the Status API; push notifications need a separate PostNL contract)."""

import logging
from typing import Any, Callable, Optional

from app.plugins.postnl.errors import PostNLShipmentNotFoundError
from app.plugins.postnl.models import PostNLShipmentORM
from app.plugins.postnl.service import IOrderStatusChanger, ShipmentService

logger = logging.getLogger(__name__)

DELIVERED_PHASE = "4"  # Status API PhaseCode "Delivered"


class TrackingSync:
    def __init__(
        self,
        service: ShipmentService,
        orders: Optional[IOrderStatusChanger] = None,
        order_status: Optional[Callable[[int], Optional[str]]] = None,
    ):
        self._service = service
        self._orders = orders
        self._order_status = order_status

    def refresh(self, order_id: int) -> PostNLShipmentORM:
        """Ask PostNL for the current status; a delivered parcel completes a shipped order."""
        shipment = self._service.shipment_of(order_id)
        if shipment is None:
            raise PostNLShipmentNotFoundError("No shipment for this order.")
        data = self._service.fetch_status(shipment)
        if data:
            self._service.apply_status(shipment, data)
        if shipment.status_code == DELIVERED_PHASE:
            self._complete(order_id)
        return shipment

    def _complete(self, order_id: int) -> None:
        if self._orders is None or (self._order_status and self._order_status(order_id) != "shipped"):
            return
        try:
            self._orders.update_status(order_id, "completed", None)
        except Exception:
            logger.warning("Order %s could not be completed after delivery.", order_id, exc_info=True)
