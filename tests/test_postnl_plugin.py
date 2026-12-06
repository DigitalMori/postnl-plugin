import base64
import json
import re
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from app.plugins.postnl.address import split_address
from app.plugins.postnl.client import PostNLAPIError, PostNLClient
from app.plugins.postnl.config import PostNLConfig
from app.plugins.postnl.errors import PostNLNotConfiguredError, PostNLShipmentError, PostNLShipmentNotFoundError
from app.plugins.postnl.models import PostNLShipmentORM
from app.plugins.postnl.pickup_points import pickup_points_near, to_pickup_point
from app.plugins.postnl.plugin import PostNLPlugin
from app.plugins.postnl.service import ShipmentService, label_request, tracking_url
from app.plugins.postnl.tracking import TrackingSync

CONFIG = PostNLConfig(
    api_key="key", customer_code="DEVC", customer_number="11223344", sender_name="Shop BV", sender_address="Hoofdstraat 1",
    sender_postal_code="1011 AB", sender_city="Amsterdam", sender_country="NL",
)
PDF = b"%PDF-1.4 fake"
LABEL_RESPONSE = {"ResponseShipments": [{"Barcode": "3SDEVC123", "ProductCodeDelivery": "3085",
                                          "Labels": [{"Content": base64.b64encode(PDF).decode(), "OutputType": "PDF"}]}]}


def _order(**kw):
    base = dict(id=5, order_number="ZS-5", status="processing", delivery_method="shipping", shipping_name="Jan de Vries",
                shipping_address="Dorpsstraat 12A", shipping_city="Utrecht", shipping_postal_code="3511 AB", shipping_country="nl",
                shipping_phone="0612345678", shipping_email="j@x.nl", total_weight=1.5, pickup_point=None)
    base.update(kw)
    return SimpleNamespace(**base)


class FakeShipments:
    def __init__(self):
        self.rows = {}
    def for_order(self, oid): return self.rows.get(oid)
    def by_barcode(self, b): return next((s for s in self.rows.values() if s.barcode == b), None)
    def add(self, s): self.rows[s.order_id] = s; return s
    def delete(self, s): self.rows.pop(s.order_id, None)
    def commit(self): pass


class FakeOrders:
    def __init__(self): self.calls = []
    def update_status(self, oid, status, user=None): self.calls.append((oid, status))


def _client(handler, config=CONFIG):
    return PostNLClient(config, transport=httpx.MockTransport(handler))


def _api(requests):
    def handler(req):
        requests.append(req)
        if req.url.path.endswith("/barcode"):
            return httpx.Response(200, json={"Barcode": "3SDEVC123"})
        if req.url.path.endswith("/label"):
            return httpx.Response(200, json=LABEL_RESPONSE)
        if "/status/barcode/" in req.url.path:
            return httpx.Response(200, json={"CurrentStatus": {"Shipment": {"PhaseCode": "4", "PhaseDescription": "Delivered"}}})
        return httpx.Response(404)
    return handler


def _service(handler, orders=None, order=None, config=CONFIG):
    shipments = FakeShipments()
    return ShipmentService(_client(handler, config), config, shipments, lambda oid: order or _order(), orders=orders), shipments


def test_config_parsing_defaults_and_flags():
    cfg = PostNLConfig.from_settings({
        "postnl_sandbox": "true", "postnl_customer_code": " devc ", "postnl_customer_number": "1", "postnl_product_code": "abc",
        "postnl_sender_name": "S", "postnl_sender_address": "A 1", "postnl_sender_postal_code": "1", "postnl_sender_city": "C",
    })
    assert cfg.sandbox and cfg.customer_code == "DEVC" and cfg.product_code == "3085" and cfg.sender_country == "NL"
    assert not cfg.configured and not cfg.can_buy_labels
    assert CONFIG.configured and CONFIG.can_buy_labels
    assert not PostNLConfig(api_key="k").can_buy_labels


def test_api_key_setting_is_encrypted_by_name():
    keys = [f["key"] for f in PostNLPlugin().get_extra_settings_schema()]
    assert all(k.startswith("postnl_") for k in keys) and "postnl_api_key" in keys


@pytest.mark.parametrize("line,expected", [("Via Roma 12/A", ("Via Roma", "12/A")), ("Piazza Duomo", ("Piazza Duomo", ""))])
def test_split_address(line, expected):
    assert split_address(line) == expected


def test_label_request_shape():
    body = label_request(_order(), CONFIG, "3SDEVC123")
    shipment = body["Shipments"][0]
    receiver = shipment["Addresses"][0]
    assert body["Customer"]["CustomerCode"] == "DEVC" and body["Customer"]["Address"]["Zipcode"] == "1011AB"
    assert (receiver["Street"], receiver["HouseNr"], receiver["Zipcode"], receiver["Countrycode"]) == ("Dorpsstraat", "12A", "3511AB", "NL")
    assert (receiver["FirstName"], receiver["Name"]) == ("Jan", "de Vries")
    assert shipment["Dimension"] == {"Weight": 1500} and shipment["ProductCodeDelivery"] == "3085" and shipment["Barcode"] == "3SDEVC123"
    assert shipment["Contacts"][0]["Email"] == "j@x.nl"
    assert label_request(_order(total_weight=0), CONFIG, "b")["Shipments"][0]["Dimension"]["Weight"] == 1


def test_belgium_and_pickup_product_codes():
    assert label_request(_order(shipping_country="BE"), CONFIG, "b")["Shipments"][0]["ProductCodeDelivery"] == "4946"
    point = {"provider": "postnl", "id": "123", "name": "Shop", "address": "Laan 1", "postal_code": "3511 AB", "city": "Utrecht"}
    body = label_request(_order(pickup_point=point), CONFIG, "b")["Shipments"][0]
    assert body["ProductCodeDelivery"] == "3533" and body["Addresses"][1]["AddressType"] == "09"
    other = label_request(_order(pickup_point={"provider": "sendcloud", "id": "1"}), CONFIG, "b")["Shipments"][0]
    assert other["ProductCodeDelivery"] == "3085" and len(other["Addresses"]) == 1


def test_client_sends_apikey_and_picks_environment():
    seen = []
    _client(_api(seen)).generate_barcode()
    assert seen[0].headers["apikey"] == "key" and seen[0].url.host == "api.postnl.nl"
    assert seen[0].url.params["CustomerCode"] == "DEVC"
    seen.clear()
    _client(_api(seen), PostNLConfig(api_key="k", sandbox=True, customer_code="D", customer_number="1")).generate_barcode()
    assert seen[0].url.host == "api-sandbox.postnl.nl"


def test_client_error_mapping():
    with pytest.raises(PostNLAPIError, match="not configured"):
        PostNLClient(PostNLConfig()).generate_barcode()
    bad = _client(lambda r: httpx.Response(400, json={"Errors": [{"ErrorMsg": "Invalid zipcode"}]}))
    with pytest.raises(PostNLAPIError, match="Invalid zipcode") as err:
        bad.create_label({})
    assert err.value.status_code == 400
    with pytest.raises(PostNLAPIError, match="quota"):
        _client(lambda r: httpx.Response(429, json={"fault": {"faultstring": "quota"}})).generate_barcode()
    with pytest.raises(PostNLAPIError, match="answered 500"):
        _client(lambda r: httpx.Response(500, content=b"oops")).generate_barcode()
    with pytest.raises(PostNLAPIError, match="Invalid response"):
        _client(lambda r: httpx.Response(200, content=b"nope")).generate_barcode()

    def boom(request):
        raise httpx.ConnectError("down")
    with pytest.raises(PostNLAPIError, match="Could not reach"):
        _client(boom).generate_barcode()


def test_create_label_stores_pdf_tracking_and_marks_shipped_once():
    seen = []
    orders = FakeOrders()
    service, shipments = _service(_api(seen), orders)
    first = service.create_label(5)
    again = service.create_label(5)
    assert first is again and len(seen) == 2  # barcode + label, once
    assert first.barcode == "3SDEVC123" and first.label_pdf == PDF
    assert first.tracking_url == "https://jouw.postnl.nl/track-and-trace/3SDEVC123-NL-3511AB"
    assert json.loads(seen[1].content)["Shipments"][0]["Barcode"] == "3SDEVC123"
    assert orders.calls == [(5, "shipped")]
    assert service.label_pdf(5) == PDF


def test_create_label_preconditions():
    service, _ = _service(_api([]), config=PostNLConfig(api_key="k"))
    with pytest.raises(PostNLNotConfiguredError):
        service.create_label(5)
    for order, text in ((_order(delivery_method="store_pickup"), "courier"), (_order(shipping_country="DE"), "Netherlands"),
                        (_order(shipping_city=""), "city")):
        service, shipments = _service(_api([]), order=order)
        with pytest.raises(PostNLShipmentError, match=text):
            service.create_label(5)
        assert shipments.rows == {}


def test_api_error_stores_nothing_and_bad_label_is_rejected():
    service, shipments = _service(lambda r: httpx.Response(400, json={"Errors": [{"ErrorMsg": "Nope"}]}))
    with pytest.raises(PostNLShipmentError, match="Nope"):
        service.create_label(5)
    assert shipments.rows == {}

    def no_label(req):
        if req.url.path.endswith("/barcode"):
            return httpx.Response(200, json={"Barcode": "B"})
        return httpx.Response(200, json={"ResponseShipments": [{"Barcode": "B", "Labels": []}]})
    service, shipments = _service(no_label)
    with pytest.raises(PostNLShipmentError, match="Invalid response"):
        service.create_label(5)
    assert shipments.rows == {}


def test_cancel_and_missing_shipment():
    service, shipments = _service(_api([]))
    with pytest.raises(PostNLShipmentNotFoundError):
        service.cancel(5)
    with pytest.raises(PostNLShipmentNotFoundError):
        service.label_pdf(5)
    service.create_label(5)
    service.cancel(5)
    assert shipments.rows == {}


def _sync(orders, status="shipped"):
    service, shipments = _service(_api([]), orders)
    service.create_label(5)
    orders.calls.clear()
    return TrackingSync(service, orders=orders, order_status=lambda oid: status), shipments


def test_refresh_delivered_completes_shipped_order_only():
    orders = FakeOrders()
    sync, shipments = _sync(orders)
    shipment = sync.refresh(5)
    assert shipment.status_code == "4" and shipment.status_message == "Delivered"
    assert orders.calls == [(5, "completed")]
    orders2 = FakeOrders()
    sync2, _ = _sync(orders2, status="completed")
    sync2.refresh(5)
    assert orders2.calls == []


def test_refresh_without_scan_or_shipment():
    service, shipments = _service(lambda r: httpx.Response(200, json={}))
    with pytest.raises(PostNLShipmentNotFoundError):
        TrackingSync(service).refresh(5)
    shipments.add(PostNLShipmentORM(order_id=5, barcode="B"))
    assert TrackingSync(service).refresh(5).status_code is None
    failing, shipments = _service(lambda r: httpx.Response(500, json={}))
    shipments.add(PostNLShipmentORM(order_id=5, barcode="B"))
    with pytest.raises(PostNLShipmentError):
        TrackingSync(failing).refresh(5)


def test_get_shipment_tracking_hook():
    class Session:
        def __init__(self, row): self.row = row
        def query(self, *_): return self
        def filter(self, *_): return self
        def first(self): return self.row
    plugin = PostNLPlugin()
    assert plugin.get_shipment_tracking(5, Session(None)) is None
    row = PostNLShipmentORM(order_id=5, barcode="3S1", tracking_url="https://x")
    assert plugin.get_shipment_tracking(5, Session(row)) == {"carrier_name": "PostNL", "tracking_code": "3S1", "tracking_url": "https://x"}


def test_pickup_point_mapping_and_search():
    raw = {"LocationCode": 161503, "Name": "Boekhandel", "Distance": "250",
           "Address": {"Street": "Laan", "HouseNr": "5", "Zipcode": "3511AB", "City": "Utrecht", "Countrycode": "NL"}}
    assert to_pickup_point(raw) == {"id": "161503", "carrier": "postnl", "name": "Boekhandel", "address": "Laan 5", "city": "Utrecht",
                                    "postal_code": "3511AB", "distance_m": 250}
    assert to_pickup_point({"Name": "x"}) is None
    seen = []
    def handler(req):
        seen.append(req)
        return httpx.Response(200, json={"GetLocationsResult": {"ResponseLocation": [raw, {"Name": "no code"}]}})
    points = pickup_points_near(_client(handler), "nl", "3511 ab")
    assert [p["id"] for p in points] == ["161503"]
    assert seen[0].url.params["PostalCode"] == "3511AB" and seen[0].url.params["CountryCode"] == "NL"


def test_tracking_url():
    assert tracking_url("B", "be", "1000 ab") == "https://jouw.postnl.nl/track-and-trace/B-BE-1000AB"


def test_locales_cover_every_translatable_string():
    root = Path(__file__).resolve().parent.parent
    sources = "".join((root / n).read_text(encoding="utf-8") for n in ("plugin.py", "service.py", "client.py", "router.py", "tracking.py"))
    sources += "".join(p.read_text(encoding="utf-8") for p in (root / "templates").glob("*.jinja2"))
    wanted = set(re.findall(r'N_\("((?:[^"\\]|\\.)*)"\)', sources)) | set(re.findall(r"_\('((?:[^'\\]|\\.)*)'\)", sources))
    for code in ("de", "es", "fr", "it"):
        catalog = json.loads((root / "locales" / f"{code}.json").read_text(encoding="utf-8"))
        assert not wanted - set(catalog), (code, wanted - set(catalog))
