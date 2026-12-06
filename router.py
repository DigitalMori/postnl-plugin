"""HTTP adapter of the PostNL plugin, mounted under /api/v1/plugins/postnl."""

import logging
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.core.collaborators import order_repository_for
from app.core.exceptions import BusinessRuleViolationError, DomainValidationError, EntityNotFoundError
from app.core.permissions import get_current_user, require_permission
from app.db.session import get_db
from app.plugins.postnl.client import PostNLClient
from app.plugins.postnl.config import PostNLConfig
from app.plugins.postnl.models import PostNLShipmentORM
from app.plugins.postnl.repository import PostNLShipmentRepository
from app.plugins.postnl.service import ShipmentService
from app.plugins.postnl.tracking import TrackingSync
from app.repositories.settings import SettingsRepository
from app.routes.order import get_order_controller
from app.schemas.user import UserInternal

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/postnl", tags=["Plugin: PostNL"])

MANAGE_PERMISSION = "orders:manage"


def get_postnl_config(db: Session = Depends(get_db)) -> PostNLConfig:
    store = SettingsRepository(db).get_settings(1)
    return PostNLConfig.from_settings(getattr(store, "extra_settings", None) or {})


def get_postnl_client(config: PostNLConfig = Depends(get_postnl_config)) -> PostNLClient:
    return PostNLClient(config)


def get_shipment_service(
    client: PostNLClient = Depends(get_postnl_client),
    config: PostNLConfig = Depends(get_postnl_config),
    db: Session = Depends(get_db),
    order_ctrl: Any = Depends(get_order_controller),
) -> ShipmentService:
    return ShipmentService(client, config, PostNLShipmentRepository(db), order_ctrl.get_by_id, orders=order_ctrl)


def get_tracking_sync(
    service: ShipmentService = Depends(get_shipment_service),
    db: Session = Depends(get_db),
    order_ctrl: Any = Depends(get_order_controller),
) -> TrackingSync:
    orders = order_repository_for(db)

    def order_status(order_id: int) -> Optional[str]:
        return getattr(orders.get(order_id), "status", None)

    return TrackingSync(service, orders=order_ctrl, order_status=order_status)


def _view(shipment: Optional[PostNLShipmentORM]) -> Dict[str, Any]:
    if shipment is None:
        return {"has_parcel": False}
    return {
        "has_parcel": True,
        "carrier": "PostNL",
        "tracking_number": shipment.barcode,
        "tracking_url": shipment.tracking_url,
        "status": shipment.status_message,
        "has_label": bool(shipment.label_pdf),
    }


def _http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, EntityNotFoundError):
        return HTTPException(status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, BusinessRuleViolationError):
        return HTTPException(status.HTTP_409_CONFLICT, detail=str(exc))
    return HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))


@router.get("/orders/{order_id}/parcel", dependencies=[Depends(require_permission(MANAGE_PERMISSION))])
def order_parcel(order_id: int, service: ShipmentService = Depends(get_shipment_service)) -> Dict[str, Any]:
    return _view(service.shipment_of(order_id))


@router.post("/orders/{order_id}/parcel", dependencies=[Depends(require_permission(MANAGE_PERMISSION))])
def create_label(
    order_id: int,
    service: ShipmentService = Depends(get_shipment_service),
    current_user: UserInternal = Depends(get_current_user),
) -> Dict[str, Any]:
    try:
        return _view(service.create_label(order_id, current_user))
    except (EntityNotFoundError, BusinessRuleViolationError, DomainValidationError) as exc:
        raise _http_error(exc)


@router.post("/orders/{order_id}/parcel/refresh", dependencies=[Depends(require_permission(MANAGE_PERMISSION))])
def refresh_status(order_id: int, sync: TrackingSync = Depends(get_tracking_sync)) -> Dict[str, Any]:
    """Poll PostNL for the parcel status now; a delivered parcel completes a shipped order."""
    try:
        return _view(sync.refresh(order_id))
    except (EntityNotFoundError, DomainValidationError) as exc:
        raise _http_error(exc)


@router.get("/orders/{order_id}/label", dependencies=[Depends(require_permission(MANAGE_PERMISSION))])
def download_label(order_id: int, service: ShipmentService = Depends(get_shipment_service)) -> Response:
    try:
        pdf = service.label_pdf(order_id)
    except (EntityNotFoundError, DomainValidationError) as exc:
        raise _http_error(exc)
    return Response(content=pdf, media_type="application/pdf", headers={"Cache-Control": "no-store"})


@router.delete("/orders/{order_id}/parcel", dependencies=[Depends(require_permission(MANAGE_PERMISSION))])
def cancel_parcel(order_id: int, service: ShipmentService = Depends(get_shipment_service)) -> Dict[str, Any]:
    try:
        service.cancel(order_id)
    except (EntityNotFoundError, DomainValidationError) as exc:
        raise _http_error(exc)
    return {"has_parcel": False}
