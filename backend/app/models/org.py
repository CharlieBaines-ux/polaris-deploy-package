import uuid

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.mixins import IdMixin


class _RefMixin(IdMixin):
    code: Mapped[str] = mapped_column(sa.String(50), unique=True, index=True)
    name: Mapped[str] = mapped_column(sa.String(200))
    is_active: Mapped[bool] = mapped_column(sa.Boolean, default=True)


class BusinessUnit(_RefMixin, Base):
    __tablename__ = "business_units"


class Division(_RefMixin, Base):
    __tablename__ = "divisions"
    business_unit_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("business_units.id"))


class Department(_RefMixin, Base):
    __tablename__ = "departments"
    division_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("divisions.id"))


class Country(_RefMixin, Base):
    __tablename__ = "countries"
    currency_code: Mapped[str] = mapped_column(sa.String(3))  # ISO 4217


class LegalEntity(_RefMixin, Base):
    __tablename__ = "legal_entities"
    country_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("countries.id"))


class WorkLocation(_RefMixin, Base):
    __tablename__ = "work_locations"
    country_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("countries.id"))


class CostCentre(_RefMixin, Base):
    __tablename__ = "cost_centres"
