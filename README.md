# PostNL

Buy PostNL labels for orders from ZenShop, offer PostNL pickup points at checkout and keep tracking and delivery status in sync (Netherlands and Belgium). The core is untouched.

## Setup
1. Create an API key at developer.postnl.nl (the sandbox and production environments have separate keys). Paste it in the plugin settings (stored encrypted); tick **PostNL sandbox** to use the sandbox.
2. Enter your PostNL **customer code** and **customer number**, and the **sender** address printed on labels.
3. Optionally change the product codes (defaults: 3085 domestic, 4946 to Belgium, 3533 to a pickup point).

## API (permission `orders:manage`, under `/api/v1/plugins/postnl`)
- `POST /orders/{id}/parcel` requests a barcode and the label (idempotent), stores the PDF and moves the order to *shipped*.
- `GET /orders/{id}/parcel` barcode, tracking URL and status.
- `GET /orders/{id}/label` the label PDF (stored in the plugin table `postnl_shipments`).
- `POST /orders/{id}/parcel/refresh` polls the PostNL Status API; a *Delivered* phase completes a shipped order.
- `DELETE /orders/{id}/parcel` discards the stored label.

The "order shipped" email and the order detail show the carrier and tracking code (the plugin answers the core's `get_shipment_tracking` hook). The order detail has a Shipping label panel (create, download, update status, discard).

## Pickup points
The plugin answers `get_pickup_points` for NL and BE with the PostNL Locations API (provider id `postnl`). When the customer picked one, the label is requested with the pickup product code and the pickup address.

## Limits
- Rates at checkout are **not** in v1.0.0 (the store's own shipping tiers apply), and neither are return labels.
- PostNL has no API to void a label: *Discard label* only removes it from ZenShop; an unscanned label is never charged by PostNL under normal contracts, but check yours.
- Delivery status is polled on demand (the refresh button or endpoint). There is no background job and no webhook: PostNL push notifications need a separate contract and are not supported.
- One parcel per order, deliveries to NL and BE only, labels are PDF (A6).

## Unverified against live API
The client was written from PostNL's public developer documentation (Barcode API 1.1, Shipping API v2.2 label, Status API v2, Locations API v2.1) and tested **only with mocked transports**. Confirm with real (sandbox) credentials before relying on it:
- endpoint paths and versions, and the `confirm=true` query parameter of the label call;
- request field names and the date format of `MessageTimeStamp`; the pickup point address type (`09`) and whether PostNL additionally wants the location code in the request;
- barcode type/serie (`3S`, `000000000-999999999`) for your contract and for Belgium;
- product codes 3085, 4946 and 3533 for your contract;
- the status `PhaseCode` "4" meaning *Delivered* and the shape of the Status API answer;
- the track-and-trace URL format.

## Tests
`python -m pytest -q -p tests.conftest ../postnl-plugin/tests` from the ZenShop core with the plugin copied under `app/plugins/postnl`.
