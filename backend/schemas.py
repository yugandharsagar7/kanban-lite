from datetime import date
from decimal import Decimal

from pydantic import computed_field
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
    model_config = {"str_strip_whitespace": True, "extra": "forbid"}
    quantity: Decimal = Field(gt=0, max_digits=10, decimal_places=3)
    actor: str = Field(min_length=1)


class CardUpdated(SQLModel):
    id: int