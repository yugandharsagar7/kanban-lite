from datetime import date
from decimal import Decimal

from pydantic import computed_field, model_validator
from sqlmodel import Field, SQLModel

from models import Role


class StatusOut(SQLModel):
    id: int
    name: str
    position: int
    responsible_role: Role | None
    is_final: bool

    @computed_field
    @property
    def responsible_role_name(self) -> str | None:
        """The role's name for the board, e.g. "Bakery Manager" (empty for final columns)."""
        return self.responsible_role.display_name if self.responsible_role else None


class CardOut(SQLModel):
    id: int
    ingredient: str
    unit: str
    quantity: Decimal
    unit_price: Decimal
    estimated_total: Decimal
    supplier: str
    expected_delivery_date: date | None
    is_paid: bool
    delay_reason: str | None
    delay_next_action: str | None
    is_overdue: bool
    awaiting_payment: bool
    delivery_date_needed: bool
    refund_due: bool


class ColumnOut(StatusOut):
    cards: list[CardOut]



class CardCreate(SQLModel):
    # Trim spaces from text first, so an actor of "   " counts as empty.
    # Reject any field not listed here (for example "unit_price" or a typo like "quantiy").
    model_config = {"str_strip_whitespace": True, "extra": "forbid"}

    ingredient_id: int
    quantity: Decimal | None = Field(default=None, gt=0, max_digits=10, decimal_places=3)
    actor: str = Field(min_length=1)


class CardCreated(SQLModel):
    id: int


class CardUpdate(SQLModel):
    """An edit to a card. Send only the fields to change, plus who is making the edit."""

    model_config = {"str_strip_whitespace": True, "extra": "forbid"}

    actor: str = Field(min_length=1)
    quantity: Decimal | None = Field(default=None, gt=0, max_digits=10, decimal_places=3)
    unit_price: Decimal | None = Field(default=None, ge=0, max_digits=10, decimal_places=4)
    supplier_id: int | None = None
    expected_delivery_date: date | None = None
    delay_reason: str | None = Field(default=None, min_length=1)
    delay_next_action: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def check_something_to_change(self):
        """At least one field must be sent, and none may be sent as empty (null)."""
        sent = self.model_fields_set - {"actor"}
        if not sent:
            raise ValueError("Send at least one field to change")
        empty = sorted(name for name in sent if getattr(self, name) is None)
        if empty:
            raise ValueError(f"These fields can't be empty: {', '.join(empty)}")
        return self

    def requested_changes(self) -> dict:
        """The fields that were sent, with their new values (actor not included)."""
        return {name: getattr(self, name) for name in self.model_fields_set - {"actor"}}


class CardUpdated(SQLModel):
    id: int

class CardMove(SQLModel):
    """Move a card to another column (see "Allowed moves" in docs/requirements.md)."""

    model_config = {"str_strip_whitespace": True, "extra": "forbid"}

    to_status_id: int
    actor: str = Field(min_length=1)
    # Required for every move back; optional otherwise.
    note: str | None = Field(default=None, min_length=1)
    # Required when moving to Delayed (reason and next action) or Cancelled (reason only).
    reason: str | None = Field(default=None, min_length=1)
    next_action: str | None = Field(default=None, min_length=1)


class CardMoved(SQLModel):
    id: int
    status_id: int
    status_name: str
