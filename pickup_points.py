"""PostNL locations as the core's neutral pickup points (SRP: mapping only, the client does the I/O)."""

from typing import Any, Dict, List, Optional, Protocol

PROVIDER_ID = "postnl"


class ILocationSource(Protocol):
    def nearest_locations(self, country: str, postal_code: str, limit: int = 20) -> List[Dict[str, Any]]: ...


def to_pickup_point(raw: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """One PostNL location; entries without a location code are skipped."""
    code = raw.get("LocationCode")
    if code in (None, ""):
        return None
    address = raw.get("Address") if isinstance(raw.get("Address"), dict) else {}
    street = " ".join(f"{address.get('Street') or ''} {address.get('HouseNr') or ''}".split())
    try:
        distance: Optional[int] = int(raw["Distance"])
    except (KeyError, TypeError, ValueError):
        distance = None
    return {
        "id": str(code),
        "carrier": "postnl",
        "name": str(raw.get("Name") or ""),
        "address": street,
        "city": str(address.get("City") or ""),
        "postal_code": str(address.get("Zipcode") or ""),
        "distance_m": distance,
    }


def pickup_points_near(source: ILocationSource, country: str, postal_code: str) -> List[Dict[str, Any]]:
    return [point for point in map(to_pickup_point, source.nearest_locations(country, postal_code)) if point]


def chosen_pickup_point(order: Any) -> Optional[Dict[str, Any]]:
    """The PostNL pickup point the customer chose for ``order`` (a customer-facing order DTO), if any."""
    point = getattr(order, "pickup_point", None)
    if not isinstance(point, dict) or point.get("provider") != PROVIDER_ID or not point.get("id"):
        return None
    return point
