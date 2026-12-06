"""One PostNL shipment per order (the plugin owns its table)."""

from sqlalchemy import Column, DateTime, ForeignKey, Integer, LargeBinary, String, Text

from app.core.utils import utc_now
from app.db.base import Base


class PostNLShipmentORM(Base):
    __tablename__ = "postnl_shipments"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    order_id = Column(Integer, ForeignKey("orders.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    barcode = Column(String(60), nullable=False, unique=True, index=True)
    tracking_url = Column(Text, nullable=True)
    label_pdf = Column(LargeBinary, nullable=True)
    status_code = Column(String(20), nullable=True)
    status_message = Column(String(200), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)
