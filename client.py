"""Minimal PostNL REST client (apikey header): Barcode, Shipping v2 labelling, Status and Locations APIs."""

import logging
from typing import Any, Dict, List, Optional

import httpx

from app.plugins.postnl.config import PostNLConfig

logger = logging.getLogger(__name__)

PRODUCTION_BASE = "https://api.postnl.nl"
SANDBOX_BASE = "https://api-sandbox.postnl.nl"
TIMEOUT_SECONDS = 20.0


class PostNLAPIError(Exception):
    def __init__(self, message: str, status_code: Optional[int] = None):
        super().__init__(message)
        self.status_code = status_code


class PostNLClient:
    def __init__(self, config: PostNLConfig, transport: Optional[httpx.BaseTransport] = None):
        self._config = config
        self._transport = transport

    @property
    def is_configured(self) -> bool:
        return self._config.configured

    @property
    def base_url(self) -> str:
        return SANDBOX_BASE if self._config.sandbox else PRODUCTION_BASE

    def _http(self) -> httpx.Client:
        return httpx.Client(
            timeout=TIMEOUT_SECONDS,
            transport=self._transport,
            headers={"apikey": self._config.api_key, "Accept": "application/json"},
        )

    @staticmethod
    def _error_message(response: httpx.Response) -> str:
        message: Any = None
        try:
            body = response.json()
        except ValueError:
            body = None
        if isinstance(body, dict):
            errors = body.get("Errors") or body.get("errors")
            if isinstance(errors, list) and errors and isinstance(errors[0], dict):
                first = errors[0]
                message = first.get("ErrorMsg") or first.get("Description") or first.get("message")
            if not message:
                fault = body.get("fault")
                message = (fault.get("faultstring") if isinstance(fault, dict) else None) or body.get("message") or body.get("error")
        return str(message or f"PostNL answered {response.status_code}.")

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        if not self.is_configured:
            raise PostNLAPIError("PostNL is not configured.")
        try:
            with self._http() as http:
                response = http.request(method, f"{self.base_url}{path}", **kwargs)
        except httpx.HTTPError as exc:
            logger.warning("PostNL request failed: %s", exc.__class__.__name__)
            raise PostNLAPIError("Could not reach PostNL.") from exc
        if response.status_code >= 400:
            raise PostNLAPIError(self._error_message(response), response.status_code)
        try:
            return response.json()
        except ValueError as exc:
            raise PostNLAPIError("Invalid response from PostNL.", response.status_code) from exc

    def generate_barcode(self, barcode_type: str = "3S", serie: str = "000000000-999999999") -> str:
        """A fresh barcode for the customer (Barcode API 1.1)."""
        found = self._request("GET", "/shipment/v1_1/barcode", params={
            "CustomerCode": self._config.customer_code, "CustomerNumber": self._config.customer_number,
            "Type": barcode_type, "Serie": serie,
        })
        barcode = found.get("Barcode") if isinstance(found, dict) else None
        if not barcode:
            raise PostNLAPIError("Invalid response from PostNL.")
        return str(barcode)

    def create_label(self, body: Dict[str, Any]) -> Dict[str, Any]:
        """Shipping API v2.2 label request; answers the first ``ResponseShipments`` entry (labels are base64 PDF)."""
        found = self._request("POST", "/shipment/v2_2/label", params={"confirm": "true"}, json=body)
        shipments = found.get("ResponseShipments") if isinstance(found, dict) else None
        if not isinstance(shipments, list) or not shipments or not isinstance(shipments[0], dict):
            raise PostNLAPIError("Invalid response from PostNL.")
        return shipments[0]

    def shipment_status(self, barcode: str) -> Dict[str, Any]:
        """Status API: the ``CurrentStatus.Shipment`` of a barcode (empty when PostNL has no scan yet)."""
        found = self._request("GET", f"/shipment/v2/status/barcode/{barcode}", params={"detail": "false"})
        current = found.get("CurrentStatus") if isinstance(found, dict) else None
        shipment = current.get("Shipment") if isinstance(current, dict) else None
        return shipment if isinstance(shipment, dict) else {}

    def nearest_locations(self, country: str, postal_code: str, limit: int = 20) -> List[Dict[str, Any]]:
        """Locations API: pickup points near a postal code."""
        found = self._request("GET", "/shipment/v2_1/locations/nearest", params={
            "CountryCode": country.upper(), "PostalCode": postal_code.replace(" ", "").upper(), "DeliveryOptions": "PG",
        })
        result = found.get("GetLocationsResult") if isinstance(found, dict) else None
        raw = result.get("ResponseLocation") if isinstance(result, dict) else None
        return [loc for loc in raw if isinstance(loc, dict)][:limit] if isinstance(raw, list) else []
