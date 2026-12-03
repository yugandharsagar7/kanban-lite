"""Tests for the API endpoints in main.py.

Every test uses a fresh in-memory database. Two things keep kanban.db safe:
- endpoints get the test database through app.dependency_overrides, and
- the app's start-up hook is swapped (with monkeypatch) for one that creates
  the tables in the test database.
All data comes from seed.py, so it is all made up.
"""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, select

import main
from database import get_session, make_engine
from models import (
    CardAction,
    CardEvent,
    Ingredient,
    RestockCard,
    RestockStatus,
    Supplier,
    Unit,
)
from seed import seed


# ---------------------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------------------


@pytest.fixture
def engine():
    """One shared in-memory database (StaticPool), with the app's foreign-key setting."""
    engine = make_engine("sqlite://", poolclass=StaticPool)
    yield engine
    engine.dispose()


@pytest.fixture
def client(engine, monkeypatch):
    """The app, running against the test database. Tables exist but are empty."""

    def test_session():
        with Session(engine) as session:
            yield session

    # monkeypatch swaps something for one test and puts it back afterwards.
    # Here: the start-up hook creates tables in the test database, never kanban.db.
    monkeypatch.setattr(main, "create_db_and_tables", lambda: SQLModel.metadata.create_all(engine))
    main.app.dependency_overrides[get_session] = test_session
    with TestClient(main.app) as client:  # "with" runs the (swapped) start-up hook
        yield client
    main.app.dependency_overrides.clear()


@pytest.fixture
def seeded_client(engine, client):
    """The app, with the full Sunrise Bakery demo data from seed.py."""
    seed(engine)
    return client


def get_board(client):
    response = client.get("/board")
    assert response.status_code == 200
    return response.json()


def column(board, name):
    """One column of the board, found by its name."""
    return next(col for col in board if col["name"] == name)


def card(board, column_name, ingredient):
    """The card for this ingredient in this column."""
    return next(c for c in column(board, column_name)["cards"] if c["ingredient"] == ingredient)


def all_cards(board):
    return [c for col in board for c in col["cards"]]


def find_card(engine, column_name, ingredient_name):
    """Look up a card's id in the database, by its column and ingredient."""
    with Session(engine) as session:
        return session.exec(
            select(RestockCard.id)
            .join(RestockStatus, RestockCard.status_id == RestockStatus.id)
            .join(Ingredient, RestockCard.ingredient_id == Ingredient.id)
            .where(RestockStatus.name == column_name, Ingredient.name == ingredient_name)
        ).one()


def update_card(engine, card_id, **changes):
    """Change fields on one card in the test database, then save."""
    with Session(engine) as session:
        row = session.get(RestockCard, card_id)
        for field, value in changes.items():
            setattr(row, field, value)
        session.add(row)
        session.commit()


# ---------------------------------------------------------------------------
# /health and /statuses
# ---------------------------------------------------------------------------


def test_health_says_ok(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_statuses_come_in_board_order_with_their_roles(seeded_client):
    response = seeded_client.get("/statuses")
    assert response.status_code == 200
    # Written out from "Board columns" in docs/requirements.md.
    assert [
        (s["name"], s["responsible_role"], s["responsible_role_name"], s["is_final"])
        for s in response.json()
    ] == [
        ("Running low", "head_chef", "Head Chef", False),
        ("Manager review", "bakery_manager", "Bakery Manager", False),
        ("Owner review", "owner", "Owner", False),
        ("Ordered", "bakery_manager", "Bakery Manager", False),
        ("Restocked", None, None, True),
        ("Delayed", "bakery_manager", "Bakery Manager", False),
    ]


# ---------------------------------------------------------------------------
# /board: columns and cards
# ---------------------------------------------------------------------------


def test_board_has_six_columns_with_the_seeded_cards(seeded_client):
    board = get_board(seeded_client)
    assert [(col["name"], len(col["cards"])) for col in board] == [
        ("Running low", 2),
        ("Manager review", 2),
        ("Owner review", 1),
        ("Ordered", 2),
        ("Restocked", 1),
        ("Delayed", 1),
    ]


def test_deleted_card_is_not_on_the_board(seeded_client, engine):
    with Session(engine) as session:
        deleted_id = session.exec(
            select(RestockCard.id).where(RestockCard.deleted_at.is_not(None))
        ).one()
    board = get_board(seeded_client)
    assert deleted_id not in [c["id"] for c in all_cards(board)]


def test_card_keeps_its_own_price_and_supplier(seeded_client, engine):
    # Change the ingredient's price and supplier after the card was created.
    with Session(engine) as session:
        saffron = session.exec(select(Ingredient).where(Ingredient.name == "Saffron")).one()
        other_supplier = session.exec(
            select(Supplier).where(Supplier.name == "Golden Mill Supplies")
        ).one()
        saffron.price_per_unit = Decimal("9999.0000")
        saffron.supplier_id = other_supplier.id
        session.add(saffron)
        session.commit()

    saffron_card = card(get_board(seeded_client), "Manager review", "Saffron")
    assert Decimal(saffron_card["unit_price"]) == Decimal("4250.0000")
    assert saffron_card["supplier"] == "Orchard Spice Traders"


def test_estimated_total_is_exact(seeded_client):
    saffron_card = card(get_board(seeded_client), "Manager review", "Saffron")
    # 0.125 kg x 4250.0000 per kg, calculated in Python, no rounding.
    assert Decimal(saffron_card["estimated_total"]) == Decimal("531.25")


def test_only_the_paid_card_is_marked_paid(seeded_client):
    board = get_board(seeded_client)
    paid = [(col["name"], c["ingredient"]) for col in board for c in col["cards"] if c["is_paid"]]
    assert paid == [("Restocked", "Bread flour")]


def test_cards_in_a_column_follow_position_then_id(seeded_client, engine):
    cream = find_card(engine, "Ordered", "Heavy cream")
    eggs = find_card(engine, "Ordered", "Free-range eggs")

    # Different positions: the lower position comes first.
    update_card(engine, eggs, position=0)
    update_card(engine, cream, position=1)
    assert [c["id"] for c in column(get_board(seeded_client), "Ordered")["cards"]] == [eggs, cream]

    # Same position: the lower id comes first, every time.
    update_card(engine, eggs, position=3)
    update_card(engine, cream, position=3)
    for _ in range(3):
        ids = [c["id"] for c in column(get_board(seeded_client), "Ordered")["cards"]]
        assert ids == sorted([eggs, cream])


def test_empty_database_gives_empty_lists(client):
    # No seed: the tables exist only because the start-up hook created them.
    assert client.get("/statuses").json() == []
    assert client.get("/board").json() == []


# ---------------------------------------------------------------------------
# Overdue
# ---------------------------------------------------------------------------

FIXED_TODAY = date(2026, 11, 20)


@pytest.mark.parametrize(
    "column_name, due_in_days, expected",
    [
        ("Ordered", -1, True),
        ("Ordered", 0, False),
        ("Ordered", 1, False),
        ("Delayed", -1, True),
        ("Restocked", -1, False),
        ("Running low", -1, False),
        ("Ordered", None, False),
    ],
    ids=[
        "ordered, due yesterday",
        "ordered, due today",
        "ordered, due tomorrow",
        "delayed, due yesterday",
        "restocked, due yesterday",
        "running low, due yesterday",
        "ordered, no date",
    ],
)
def test_overdue_rule(column_name, due_in_days, expected):
    due = None if due_in_days is None else FIXED_TODAY + timedelta(days=due_in_days)
    status = RestockStatus(name=column_name, position=1)
    restock_card = RestockCard(expected_delivery_date=due)
    assert main.is_overdue(restock_card, status, FIXED_TODAY) is expected


def test_board_marks_overdue_cards(seeded_client):
    board = get_board(seeded_client)
    assert card(board, "Ordered", "Free-range eggs")["is_overdue"] is True  # due 2 days ago
    assert card(board, "Ordered", "Heavy cream")["is_overdue"] is False  # due in 2 days
    assert card(board, "Restocked", "Bread flour")["is_overdue"] is False  # already delivered
    assert card(board, "Delayed", "Vanilla pods")["is_overdue"] is False  # due in 2 days


def test_overdue_uses_the_bakery_date(seeded_client, monkeypatch):
    eggs_due = date.fromisoformat(
        card(get_board(seeded_client), "Ordered", "Free-range eggs")["expected_delivery_date"]
    )

    # On the due date itself, the eggs are not overdue yet ...
    monkeypatch.setattr(main, "bakery_today", lambda: eggs_due)
    assert card(get_board(seeded_client), "Ordered", "Free-range eggs")["is_overdue"] is False

    # ... and the day after, they are.
    monkeypatch.setattr(main, "bakery_today", lambda: eggs_due + timedelta(days=1))
    assert card(get_board(seeded_client), "Ordered", "Free-range eggs")["is_overdue"] is True


def test_overdue_columns_exist(seeded_client):
    # If a column were renamed, overdue marks would silently stop. This catches it.
    names = {s["name"] for s in seeded_client.get("/statuses").json()}
    assert main.OVERDUE_COLUMNS <= names  # <= means "every one of these is in names"


# ---------------------------------------------------------------------------
# Delay details and awaiting payment
# ---------------------------------------------------------------------------


def test_delayed_card_shows_reason_and_next_action(seeded_client):
    board = get_board(seeded_client)
    vanilla = card(board, "Delayed", "Vanilla pods")
    assert vanilla["delay_reason"] == "Supplier out of stock"
    assert vanilla["delay_next_action"] == "Try another supplier"
    for other in all_cards(board):
        if other["id"] != vanilla["id"]:
            assert other["delay_reason"] is None
            assert other["delay_next_action"] is None


def test_unpaid_restocked_card_is_awaiting_payment(seeded_client, engine):
    restocked = find_card(engine, "Restocked", "Bread flour")
    update_card(engine, restocked, paid_at=None, paid_by=None)

    bread = card(get_board(seeded_client), "Restocked", "Bread flour")
    assert bread["is_paid"] is False
    assert bread["awaiting_payment"] is True


def test_paid_restocked_card_is_not_awaiting_payment(seeded_client):
    board = get_board(seeded_client)
    assert card(board, "Restocked", "Bread flour")["awaiting_payment"] is False
    # Most other cards are unpaid too, but they aren't in Restocked, so none waits for payment.
    assert [c["ingredient"] for c in all_cards(board) if c["awaiting_payment"]] == []


# ---------------------------------------------------------------------------
# POST /cards: creating a restock card
# ---------------------------------------------------------------------------


def ingredient_id(engine, name):
    """Look up an ingredient's id by its name."""
    with Session(engine) as session:
        return session.exec(select(Ingredient.id).where(Ingredient.name == name)).one()


def count_rows(engine):
    """How many cards and events are saved, to check a rejected request saved nothing."""
    with Session(engine) as session:
        cards = len(session.exec(select(RestockCard.id)).all())
        events = len(session.exec(select(CardEvent.id)).all())
    return cards, events


def test_new_card_starts_in_running_low_with_a_snapshot(seeded_client, engine):
    flour = ingredient_id(engine, "Bread flour")
    response = seeded_client.post("/cards", json={"ingredient_id": flour, "actor": "Kitchen Jo"})
    assert response.status_code == 201

    with Session(engine) as session:
        new_card = session.get(RestockCard, response.json()["id"])
        ingredient = session.get(Ingredient, flour)
        assert session.get(RestockStatus, new_card.status_id).name == "Running low"
        assert new_card.unit_price == ingredient.price_per_unit
        assert new_card.supplier_id == ingredient.supplier_id


def test_new_card_appears_on_the_board(seeded_client, engine):
    flour = ingredient_id(engine, "Bread flour")
    new_id = seeded_client.post("/cards", json={"ingredient_id": flour, "actor": "Kitchen Jo"}).json()["id"]
    assert new_id in [c["id"] for c in column(get_board(seeded_client), "Running low")["cards"]]


def test_new_card_without_quantity_uses_regular_restock_quantity(seeded_client, engine):
    flour = ingredient_id(engine, "Bread flour")
    new_id = seeded_client.post("/cards", json={"ingredient_id": flour, "actor": "Kitchen Jo"}).json()["id"]
    with Session(engine) as session:
        assert session.get(RestockCard, new_id).quantity == Decimal("25")


def test_new_card_keeps_the_quantity_given(seeded_client, engine):
    saffron = ingredient_id(engine, "Saffron")
    response = seeded_client.post(
        "/cards", json={"ingredient_id": saffron, "quantity": "0.125", "actor": "Kitchen Jo"}
    )
    with Session(engine) as session:
        assert session.get(RestockCard, response.json()["id"]).quantity == Decimal("0.125")


def test_new_card_records_a_created_event_with_the_actor(seeded_client, engine):
    flour = ingredient_id(engine, "Bread flour")
    new_id = seeded_client.post("/cards", json={"ingredient_id": flour, "actor": "Kitchen Jo"}).json()["id"]
    with Session(engine) as session:
        running_low = session.get(RestockCard, new_id).status_id
        events = session.exec(select(CardEvent).where(CardEvent.card_id == new_id)).all()
    assert [(e.action, e.from_status_id, e.to_status_id, e.actor) for e in events] == [
        (CardAction.created, None, running_low, "Kitchen Jo")
    ]


@pytest.mark.parametrize(
    "quantity",
    ["0.1255", "0", "-1", "12345678.123", "abc"],
    ids=["4 decimal places", "zero", "negative", "too many digits", "not a number"],
)
def test_invalid_quantity_is_rejected(seeded_client, engine, quantity):
    before = count_rows(engine)
    response = seeded_client.post(
        "/cards",
        json={"ingredient_id": ingredient_id(engine, "Bread flour"), "quantity": quantity, "actor": "Kitchen Jo"},
    )
    assert response.status_code == 422
    assert count_rows(engine) == before


def test_unknown_ingredient_gives_404(seeded_client, engine):
    before = count_rows(engine)
    response = seeded_client.post("/cards", json={"ingredient_id": 999, "actor": "Kitchen Jo"})
    assert response.status_code == 404
    assert response.json()["detail"] == "Ingredient not found"
    assert count_rows(engine) == before


@pytest.mark.parametrize(
    "actor_field",
    [{"actor": ""}, {"actor": "   "}, {}],
    ids=["empty", "only spaces", "missing"],
)
def test_missing_or_blank_actor_is_rejected(seeded_client, engine, actor_field):
    before = count_rows(engine)
    body = {"ingredient_id": ingredient_id(engine, "Bread flour"), **actor_field}
    assert seeded_client.post("/cards", json=body).status_code == 422
    assert count_rows(engine) == before


def test_actor_is_saved_without_extra_spaces(seeded_client, engine):
    flour = ingredient_id(engine, "Bread flour")
    new_id = seeded_client.post("/cards", json={"ingredient_id": flour, "actor": "  Kitchen Jo  "}).json()["id"]
    with Session(engine) as session:
        event = session.exec(select(CardEvent).where(CardEvent.card_id == new_id)).one()
    assert event.actor == "Kitchen Jo"


def test_price_sent_by_the_client_is_rejected(seeded_client, engine):
    before = count_rows(engine)
    response = seeded_client.post(
        "/cards",
        json={"ingredient_id": ingredient_id(engine, "Bread flour"), "actor": "Kitchen Jo", "unit_price": "0.01"},
    )
    assert response.status_code == 422
    assert count_rows(engine) == before


def test_misspelled_field_is_rejected(seeded_client, engine):
    before = count_rows(engine)
    response = seeded_client.post(
        "/cards",
        json={"ingredient_id": ingredient_id(engine, "Bread flour"), "actor": "Kitchen Jo", "quantiy": "5"},
    )
    assert response.status_code == 422
    assert count_rows(engine) == before


def test_creating_a_card_without_columns_gives_a_clear_error(client, engine):
    # Tables exist but nothing is seeded: one supplier and ingredient, no columns.
    with Session(engine) as session:
        supplier = Supplier(name="Test Mill", phone="(212) 555-0199", address="1 Test Street")
        session.add(supplier)
        session.flush()
        flour = Ingredient(
            name="Bread flour",
            unit=Unit.kg,
            price_per_unit=Decimal("0.8800"),
            regular_restock_qty=Decimal("25"),
            usual_delivery_days=3,
            supplier_id=supplier.id,
        )
        session.add(flour)
        session.commit()
        flour_id = flour.id

    response = client.post("/cards", json={"ingredient_id": flour_id, "actor": "Kitchen Jo"})
    assert response.status_code == 409
    assert response.json()["detail"] == "The board has no columns yet"


def test_new_card_goes_to_the_end_of_running_low(seeded_client, engine):
    flour = ingredient_id(engine, "Bread flour")
    first = seeded_client.post("/cards", json={"ingredient_id": flour, "actor": "Kitchen Jo"}).json()["id"]
    second = seeded_client.post("/cards", json={"ingredient_id": flour, "actor": "Kitchen Jo"}).json()["id"]

    # On the board, the two new cards come last, in the order they were created.
    ids = [c["id"] for c in column(get_board(seeded_client), "Running low")["cards"]]
    assert ids[-2:] == [first, second]

    # In the database, each new card is one position past the previous highest.
    with Session(engine) as session:
        running_low = session.get(RestockCard, first).status_id
        positions = {
            card.id: card.position
            for card in session.exec(select(RestockCard).where(RestockCard.status_id == running_low))
        }
    older = [p for card_id, p in positions.items() if card_id not in (first, second)]
    assert positions[first] == max(older) + 1
    assert positions[second] == positions[first] + 1


# ---------------------------------------------------------------------------
# PATCH /cards/{id}: editing a card
# ---------------------------------------------------------------------------


def supplier_id(engine, name):
    """Look up a supplier's id by its name."""
    with Session(engine) as session:
        return session.exec(select(Supplier.id).where(Supplier.name == name)).one()


def saved_card(engine, card_id):
    """The card as it is saved in the database right now."""
    with Session(engine) as session:
        return session.get(RestockCard, card_id)


def edited_events(engine, card_id):
    with Session(engine) as session:
        return session.exec(
            select(CardEvent)
            .where(CardEvent.card_id == card_id, CardEvent.action == CardAction.edited)
            .order_by(CardEvent.id)
        ).all()


def test_quantity_can_be_edited_in_running_low(seeded_client, engine):
    flour = find_card(engine, "Running low", "Bread flour")
    response = seeded_client.patch(f"/cards/{flour}", json={"quantity": "30", "actor": "Chef Sam"})
    assert response.status_code == 200
    assert saved_card(engine, flour).quantity == Decimal("30")


def test_quantity_price_and_supplier_can_be_edited_in_manager_review(seeded_client, engine):
    sugar = find_card(engine, "Manager review", "Granulated sugar")
    dairy = supplier_id(engine, "Meadow Lane Dairy")
    response = seeded_client.patch(
        f"/cards/{sugar}",
        json={"quantity": "12", "unit_price": "1.2345", "supplier_id": dairy, "actor": "Manager Alex"},
    )
    assert response.status_code == 200
    card_now = saved_card(engine, sugar)
    assert (card_now.quantity, card_now.unit_price, card_now.supplier_id) == (
        Decimal("12"),
        Decimal("1.2345"),
        dairy,
    )


@pytest.mark.parametrize(
    "column_name, ingredient",
    [("Ordered", "Heavy cream"), ("Delayed", "Vanilla pods")],
)
def test_expected_delivery_date_can_be_edited_in_ordered_and_delayed(
    seeded_client, engine, column_name, ingredient
):
    card_id = find_card(engine, column_name, ingredient)
    response = seeded_client.patch(
        f"/cards/{card_id}", json={"expected_delivery_date": "2026-12-24", "actor": "Manager Alex"}
    )
    assert response.status_code == 200
    assert saved_card(engine, card_id).expected_delivery_date == date(2026, 12, 24)


def test_delay_details_can_be_edited_in_delayed(seeded_client, engine):
    vanilla = find_card(engine, "Delayed", "Vanilla pods")
    response = seeded_client.patch(
        f"/cards/{vanilla}",
        json={
            "delay_reason": "Second supplier also out of stock",
            "delay_next_action": "Collect from the warehouse",
            "actor": "Manager Alex",
        },
    )
    assert response.status_code == 200
    card_now = saved_card(engine, vanilla)
    assert card_now.delay_reason == "Second supplier also out of stock"
    assert card_now.delay_next_action == "Collect from the warehouse"


@pytest.mark.parametrize(
    "column_name, ingredient, change, field_label",
    [
        ("Owner review", "Unsalted butter", {"quantity": "6"}, "quantity"),
        ("Running low", "Whole milk", {"unit_price": "1"}, "unit price"),
        ("Ordered", "Heavy cream", {"supplier_id": 1}, "supplier"),
        ("Manager review", "Saffron", {"expected_delivery_date": "2026-12-24"}, "expected delivery date"),
        ("Ordered", "Free-range eggs", {"delay_reason": "Late"}, "delay reason"),
        ("Ordered", "Free-range eggs", {"delay_next_action": "Call them"}, "delay next action"),
        ("Restocked", "Bread flour", {"expected_delivery_date": "2026-12-24"}, "expected delivery date"),
    ],
    ids=[
        "quantity in owner review",
        "price in running low",
        "supplier in ordered",
        "date in manager review",
        "delay reason in ordered",
        "next action in ordered",
        "date in restocked",
    ],
)
def test_field_edited_in_the_wrong_column_gives_409(
    seeded_client, engine, column_name, ingredient, change, field_label
):
    card_id = find_card(engine, column_name, ingredient)
    before = count_rows(engine)
    response = seeded_client.patch(f"/cards/{card_id}", json={**change, "actor": "Manager Alex"})
    assert response.status_code == 409
    assert field_label in response.json()["detail"]
    assert column_name in response.json()["detail"]
    assert count_rows(engine) == before


def test_every_wrong_field_is_named(seeded_client, engine):
    cream = find_card(engine, "Ordered", "Heavy cream")
    response = seeded_client.patch(
        f"/cards/{cream}", json={"unit_price": "1", "supplier_id": 1, "actor": "Manager Alex"}
    )
    assert response.status_code == 409
    assert response.json()["detail"] == "Can't edit unit price, supplier in Ordered"


def test_one_edited_event_lists_every_change(seeded_client, engine):
    sugar = find_card(engine, "Manager review", "Granulated sugar")
    seeded_client.patch(
        f"/cards/{sugar}",
        json={
            "quantity": "12",
            "unit_price": "1.2345",
            "supplier_id": supplier_id(engine, "Meadow Lane Dairy"),
            "actor": "Manager Alex",
        },
    )
    events = edited_events(engine, sugar)
    assert len(events) == 1
    assert events[0].actor == "Manager Alex"
    assert events[0].note == (
        "quantity: 10.000 -> 12.000; unit price: 1.1500 -> 1.2345; "
        "supplier: Golden Mill Supplies -> Meadow Lane Dairy"
    )


def test_unchanged_value_is_not_recorded(seeded_client, engine):
    flour = find_card(engine, "Running low", "Bread flour")
    response = seeded_client.patch(f"/cards/{flour}", json={"quantity": "25", "actor": "Chef Sam"})
    assert response.status_code == 200
    assert edited_events(engine, flour) == []


def test_editing_a_deleted_card_gives_404(seeded_client, engine):
    with Session(engine) as session:
        deleted = session.exec(select(RestockCard.id).where(RestockCard.deleted_at.is_not(None))).one()
    response = seeded_client.patch(f"/cards/{deleted}", json={"quantity": "5", "actor": "Chef Sam"})
    assert response.status_code == 404


def test_editing_an_unknown_card_gives_404(seeded_client):
    response = seeded_client.patch("/cards/999", json={"quantity": "5", "actor": "Chef Sam"})
    assert response.status_code == 404


def test_unknown_supplier_gives_404_and_changes_nothing(seeded_client, engine):
    sugar = find_card(engine, "Manager review", "Granulated sugar")
    before = count_rows(engine)
    response = seeded_client.patch(
        f"/cards/{sugar}", json={"quantity": "12", "supplier_id": 999, "actor": "Manager Alex"}
    )
    assert response.status_code == 404
    assert response.json()["detail"] == "Supplier not found"
    assert saved_card(engine, sugar).quantity == Decimal("10")  # the quantity wasn't changed either
    assert count_rows(engine) == before


@pytest.mark.parametrize(
    "body",
    [
        {"actor": "Chef Sam"},
        {"quantity": None, "actor": "Chef Sam"},
        {"expected_delivery_date": None, "actor": "Manager Alex"},
        {"delay_reason": "   ", "actor": "Manager Alex"},
        {"unit_price": "1.23456", "actor": "Manager Alex"},
        {"unit_price": "-1", "actor": "Manager Alex"},
        {"quantity": "0", "actor": "Chef Sam"},
        {"quantity": "5", "actor": "   "},
        {"quantity": "5"},
        {"ingredient_id": 2, "actor": "Chef Sam"},
    ],
    ids=[
        "nothing to change",
        "quantity sent as empty",
        "date sent as empty",
        "blank delay reason",
        "price with 5 decimal places",
        "negative price",
        "zero quantity",
        "blank actor",
        "missing actor",
        "unknown field",
    ],
)
def test_invalid_edit_is_rejected(seeded_client, engine, body):
    card_id = find_card(engine, "Running low", "Bread flour")
    before = count_rows(engine)
    assert seeded_client.patch(f"/cards/{card_id}", json=body).status_code == 422
    assert count_rows(engine) == before


# ---------------------------------------------------------------------------
# Delivery date needed
# ---------------------------------------------------------------------------


def test_ordered_card_without_a_date_needs_one(seeded_client, engine):
    cream = find_card(engine, "Ordered", "Heavy cream")
    update_card(engine, cream, expected_delivery_date=None)
    board = get_board(seeded_client)
    assert card(board, "Ordered", "Heavy cream")["delivery_date_needed"] is True
    assert card(board, "Ordered", "Free-range eggs")["delivery_date_needed"] is False


def test_only_ordered_cards_can_need_a_delivery_date(seeded_client):
    # Running low, Manager review and Owner review cards have no date, but don't need one yet.
    board = get_board(seeded_client)
    assert [c["ingredient"] for c in all_cards(board) if c["delivery_date_needed"]] == []
