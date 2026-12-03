from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException
from sqlmodel import Session, func, select
from fastapi.middleware.cors import CORSMiddleware
from database import create_db_and_tables, get_session
from settings import FRONTEND_ORIGINS, bakery_today
from models import CardAction, CardEvent, Ingredient, RestockCard, RestockStatus, Supplier
from schemas import CardCreate, CardCreated, CardOut, ColumnOut, StatusOut, CardUpdate, CardUpdated

# Columns where a late delivery counts as overdue (docs/requirements.md, "Board display").
OVERDUE_COLUMNS = {"Ordered", "Delayed"}


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Runs once when the app starts: create any tables that don't exist yet."""
    create_db_and_tables()
    yield


app = FastAPI(lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=FRONTEND_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
)


def is_overdue(card, status, today):
    """Expected delivery date is before the bakery's today, in Ordered or Delayed."""
    return (
        status.name in OVERDUE_COLUMNS
        and card.expected_delivery_date is not None
        and card.expected_delivery_date < today
    )


def is_awaiting_payment(card, status):
    """In the final column (Restocked) but not marked paid yet."""
    return status.is_final and card.paid_at is None


def needs_delivery_date(card, status):
    """In Ordered without an expected delivery date (docs/requirements.md, "Board display")."""
    return status.name == "Ordered" and card.expected_delivery_date is None


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/statuses", response_model=list[StatusOut])
def list_statuses(session: Session = Depends(get_session)):
    query = select(RestockStatus).order_by(RestockStatus.position)
    return session.exec(query).all()


@app.get("/board", response_model=list[ColumnOut])
def get_board(session: Session = Depends(get_session)):
    statuses = session.exec(select(RestockStatus).order_by(RestockStatus.position)).all()
    ingredients = {i.id: i for i in session.exec(select(Ingredient)).all()}
    suppliers = {s.id: s for s in session.exec(select(Supplier)).all()}
    cards = session.exec(
        select(RestockCard)
        .where(RestockCard.deleted_at.is_(None))
        .order_by(RestockCard.position, RestockCard.id)
    ).all()

    today = bakery_today()
    board = []
    for status in statuses:
        column_cards = []
        for card in cards:
            if card.status_id == status.id:
                ingredient = ingredients[card.ingredient_id]
                column_cards.append(
                    CardOut(
                        id=card.id,
                        ingredient=ingredient.name,
                        unit=ingredient.unit,
                        quantity=card.quantity,
                        unit_price=card.unit_price,
                        estimated_total=card.quantity * card.unit_price,
                        supplier=suppliers[card.supplier_id].name,
                        expected_delivery_date=card.expected_delivery_date,
                        is_paid=card.paid_at is not None,
                        delay_reason=card.delay_reason,
                        delay_next_action=card.delay_next_action,
                        is_overdue=is_overdue(card, status, today),
                        awaiting_payment=is_awaiting_payment(card, status),
                        delivery_date_needed=needs_delivery_date(card, status),
                    )
                )
        board.append(
            ColumnOut(
                id=status.id,
                name=status.name,
                position=status.position,
                responsible_role=status.responsible_role,
                is_final=status.is_final,
                cards=column_cards,
            )
        )
    return board



@app.post("/cards", status_code=201, response_model=CardCreated)
def create_card(data: CardCreate, session: Session = Depends(get_session)):
    ingredient = session.get(Ingredient, data.ingredient_id)
    if ingredient is None:
        raise HTTPException(status_code=404, detail="Ingredient not found")

    first_column = session.exec(select(RestockStatus).order_by(RestockStatus.position)).first()
    if first_column is None:
        raise HTTPException(status_code=409, detail="The board has no columns yet")

    # New cards go to the end of the column: one past its highest position.
    highest_position = session.exec(
        select(func.max(RestockCard.position)).where(RestockCard.status_id == first_column.id)
    ).one()
    position = 0 if highest_position is None else highest_position + 1

    card = RestockCard(
        ingredient_id=ingredient.id,
        status_id=first_column.id,
        supplier_id=ingredient.supplier_id,
        unit_price=ingredient.price_per_unit,
        quantity=data.quantity if data.quantity is not None else ingredient.regular_restock_qty,
        position=position,
    )
    session.add(card)
    session.flush()

    session.add(
        CardEvent(
            card_id=card.id,
            action=CardAction.created,
            to_status_id=first_column.id,
            actor=data.actor,
        )
    )
    session.commit()
    return CardCreated(id=card.id)



# Which columns each field can be edited in (docs/requirements.md, "Card movement rules").
# The order here is also the order changes are listed in the "edited" event.
EDITABLE_IN = {
    "quantity": {"Running low", "Manager review"},
    "unit_price": {"Manager review"},
    "supplier_id": {"Manager review"},
    "expected_delivery_date": {"Ordered", "Delayed"},
    "delay_reason": {"Delayed"},
    "delay_next_action": {"Delayed"},
}

# How each field is named in error messages and in the card history.
FIELD_LABELS = {
    "quantity": "quantity",
    "unit_price": "unit price",
    "supplier_id": "supplier",
    "expected_delivery_date": "expected delivery date",
    "delay_reason": "delay reason",
    "delay_next_action": "delay next action",
}


def describe(field, value, session):
    """A value as it appears in the card history, e.g. "12.000" or a supplier's name."""
    if field == "quantity":
        return f"{value:.3f}"
    if field == "unit_price":
        return f"{value:.4f}"
    if field == "supplier_id":
        return session.get(Supplier, value).name
    if field == "expected_delivery_date":
        return "none" if value is None else value.isoformat()
    return f'"{value}"'


@app.patch("/cards/{card_id}", response_model=CardUpdated)
def update_card(card_id: int, data: CardUpdate, session: Session = Depends(get_session)):
    card = session.get(RestockCard, card_id)
    if card is None or card.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Card not found")

    # Check everything before changing anything, so a rejected edit changes nothing.
    status = session.get(RestockStatus, card.status_id)
    requested = data.requested_changes()
    not_allowed = [
        FIELD_LABELS[field]
        for field in EDITABLE_IN
        if field in requested and status.name not in EDITABLE_IN[field]
    ]
    if not_allowed:
        raise HTTPException(
            status_code=409,
            detail=f"Can't edit {', '.join(not_allowed)} in {status.name}",
        )
    if "supplier_id" in requested and session.get(Supplier, requested["supplier_id"]) is None:
        raise HTTPException(status_code=404, detail="Supplier not found")

    # Apply the changes, listing each real change (old -> new) for the history.
    changes = []
    for field in EDITABLE_IN:
        if field not in requested:
            continue
        old, new = getattr(card, field), requested[field]
        if old == new:
            continue  # same as now: not a change
        changes.append(
            f"{FIELD_LABELS[field]}: {describe(field, old, session)} -> {describe(field, new, session)}"
        )
        setattr(card, field, new)

    if changes:
        session.add(card)
        session.add(
            CardEvent(
                card_id=card.id,
                action=CardAction.edited,
                actor=data.actor,
                note="; ".join(changes),
            )
        )
        session.commit()
    return CardUpdated(id=card.id)