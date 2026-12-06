from typing import Optional

from sqlalchemy.orm import Session

from app.plugins.postnl.models import PostNLShipmentORM


class PostNLShipmentRepository:
    def __init__(self, db: Session):
        self.db = db

    def for_order(self, order_id: int) -> Optional[PostNLShipmentORM]:
        return self.db.query(PostNLShipmentORM).filter(PostNLShipmentORM.order_id == order_id).first()

    def by_barcode(self, barcode: str) -> Optional[PostNLShipmentORM]:
        return self.db.query(PostNLShipmentORM).filter(PostNLShipmentORM.barcode == barcode).first()

    def add(self, shipment: PostNLShipmentORM) -> PostNLShipmentORM:
        self.db.add(shipment)
        return shipment

    def delete(self, shipment: PostNLShipmentORM) -> None:
        self.db.delete(shipment)

    def commit(self) -> None:
        self.db.commit()
