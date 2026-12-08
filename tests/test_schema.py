"""Live checks for the PulseCart PostgreSQL schema and its constraints."""

import os
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest
from dotenv import load_dotenv
from psycopg.errors import CheckViolation, ForeignKeyViolation, UniqueViolation

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "db" / "schema.sql"

load_dotenv(ROOT / ".env")

DATABASE_URL = os.environ.get(
    "DATABASE_URL",
    "postgresql://pulsecart:pulsecart_dev@localhost:5432/pulsecart",
)

REQUIRED_INDEXES = (
    "uq_customers_email_lower",
    "idx_customers_signup_date",
    "idx_products_category_active",
    "idx_subscriptions_customer_started",
    "idx_subscriptions_status_canceled",
    "uq_subscriptions_one_active_per_customer",
    "idx_orders_customer_date",
    "idx_orders_status_date",
    "idx_order_items_product_order",
    "idx_support_tickets_customer_opened",
    "idx_support_tickets_status_priority",
)

EXPECTED_COLUMNS = {
    "customers": [
        "customer_id",
        "email",
        "full_name",
        "country_code",
        "acquisition_channel",
        "signup_date",
        "created_at",
    ],
    "products": [
        "product_id",
        "sku",
        "product_name",
        "category",
        "unit_price",
        "unit_cost",
        "is_active",
        "created_at",
    ],
    "subscriptions": [
        "subscription_id",
        "customer_id",
        "plan_tier",
        "billing_cycle",
        "monthly_price",
        "status",
        "started_at",
        "canceled_at",
        "cancel_reason",
        "created_at",
    ],
    "orders": [
        "order_id",
        "customer_id",
        "order_date",
        "status",
        "discount_amount",
        "shipping_amount",
        "total_amount",
        "payment_method",
        "created_at",
    ],
    "order_items": [
        "order_item_id",
        "order_id",
        "product_id",
        "quantity",
        "unit_price_at_purchase",
        "line_total",
    ],
    "support_tickets": [
        "ticket_id",
        "customer_id",
        "order_id",
        "category",
        "priority",
        "status",
        "csat_score",
        "opened_at",
        "resolved_at",
        "created_at",
    ],
}

COLUMN_TYPES = {
    ("customers", "customer_id"): ("bigint", None, None),
    ("customers", "email"): ("character varying", 255, None),
    ("customers", "full_name"): ("character varying", 150, None),
    ("customers", "country_code"): ("character", 2, None),
    ("customers", "acquisition_channel"): ("character varying", 50, None),
    ("customers", "signup_date"): ("timestamp with time zone", None, None),
    ("customers", "created_at"): ("timestamp with time zone", None, None),
    ("products", "product_id"): ("bigint", None, None),
    ("products", "sku"): ("character varying", 64, None),
    ("products", "product_name"): ("character varying", 200, None),
    ("products", "category"): ("character varying", 80, None),
    ("products", "unit_price"): ("numeric", 10, 2),
    ("products", "unit_cost"): ("numeric", 10, 2),
    ("products", "is_active"): ("boolean", None, None),
    ("products", "created_at"): ("timestamp with time zone", None, None),
    ("subscriptions", "subscription_id"): ("bigint", None, None),
    ("subscriptions", "customer_id"): ("bigint", None, None),
    ("subscriptions", "plan_tier"): ("character varying", 30, None),
    ("subscriptions", "billing_cycle"): ("character varying", 20, None),
    ("subscriptions", "monthly_price"): ("numeric", 10, 2),
    ("subscriptions", "status"): ("character varying", 20, None),
    ("subscriptions", "started_at"): ("timestamp with time zone", None, None),
    ("subscriptions", "canceled_at"): ("timestamp with time zone", None, None),
    ("subscriptions", "cancel_reason"): ("character varying", 100, None),
    ("subscriptions", "created_at"): ("timestamp with time zone", None, None),
    ("orders", "order_id"): ("bigint", None, None),
    ("orders", "customer_id"): ("bigint", None, None),
    ("orders", "order_date"): ("timestamp with time zone", None, None),
    ("orders", "status"): ("character varying", 20, None),
    ("orders", "discount_amount"): ("numeric", 10, 2),
    ("orders", "shipping_amount"): ("numeric", 10, 2),
    ("orders", "total_amount"): ("numeric", 12, 2),
    ("orders", "payment_method"): ("character varying", 30, None),
    ("orders", "created_at"): ("timestamp with time zone", None, None),
    ("order_items", "order_item_id"): ("bigint", None, None),
    ("order_items", "order_id"): ("bigint", None, None),
    ("order_items", "product_id"): ("bigint", None, None),
    ("order_items", "quantity"): ("integer", None, None),
    ("order_items", "unit_price_at_purchase"): ("numeric", 10, 2),
    ("order_items", "line_total"): ("numeric", 12, 2),
    ("support_tickets", "ticket_id"): ("bigint", None, None),
    ("support_tickets", "customer_id"): ("bigint", None, None),
    ("support_tickets", "order_id"): ("bigint", None, None),
    ("support_tickets", "category"): ("character varying", 40, None),
    ("support_tickets", "priority"): ("character varying", 20, None),
    ("support_tickets", "status"): ("character varying", 20, None),
    ("support_tickets", "csat_score"): ("smallint", None, None),
    ("support_tickets", "opened_at"): ("timestamp with time zone", None, None),
    ("support_tickets", "resolved_at"): ("timestamp with time zone", None, None),
    ("support_tickets", "created_at"): ("timestamp with time zone", None, None),
}


def _split_sql(script: str) -> list[str]:
    """Split a DDL script into statements psycopg can execute one at a time."""
    statements: list[str] = []
    current: list[str] = []
    for line in script.splitlines():
        stripped = line.strip()
        if stripped.startswith("--"):
            continue
        current.append(line)
        if stripped.endswith(";"):
            statement = "\n".join(current).strip()
            if statement:
                statements.append(statement)
            current = []
    trailing = "\n".join(current).strip()
    if trailing:
        statements.append(trailing)
    return statements


def _expect_error(conn, error_type, sql, params=None):
    with pytest.raises(error_type):
        with conn.transaction():
            conn.execute(sql, params)


@pytest.fixture
def conn():
    connection = psycopg.connect(DATABASE_URL)
    try:
        yield connection
    finally:
        connection.rollback()
        connection.close()


def _insert_customer(
    conn,
    email="alice@example.com",
    full_name="Alice Example",
    country_code="US",
    acquisition_channel="organic",
    signup_date=None,
):
    if signup_date is None:
        signup_date = datetime(2024, 1, 15, tzinfo=timezone.utc)
    row = conn.execute(
        """
        INSERT INTO customers (
            email, full_name, country_code, acquisition_channel, signup_date
        )
        VALUES (%s, %s, %s, %s, %s)
        RETURNING customer_id
        """,
        (email, full_name, country_code, acquisition_channel, signup_date),
    ).fetchone()
    return row[0]


def _insert_product(
    conn,
    sku="SKU-001",
    product_name="Pulse Lamp",
    category="home",
    unit_price=Decimal("19.99"),
    unit_cost=Decimal("8.00"),
    is_active=True,
):
    row = conn.execute(
        """
        INSERT INTO products (
            sku, product_name, category, unit_price, unit_cost, is_active
        )
        VALUES (%s, %s, %s, %s, %s, %s)
        RETURNING product_id
        """,
        (sku, product_name, category, unit_price, unit_cost, is_active),
    ).fetchone()
    return row[0]


def _insert_order(
    conn,
    customer_id,
    status="paid",
    discount_amount=Decimal("0.00"),
    shipping_amount=Decimal("0.00"),
    total_amount=Decimal("59.97"),
    payment_method="card",
    order_date=None,
):
    if order_date is None:
        order_date = datetime(2024, 2, 1, tzinfo=timezone.utc)
    row = conn.execute(
        """
        INSERT INTO orders (
            customer_id, order_date, status, discount_amount, shipping_amount,
            total_amount, payment_method
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        RETURNING order_id
        """,
        (
            customer_id,
            order_date,
            status,
            discount_amount,
            shipping_amount,
            total_amount,
            payment_method,
        ),
    ).fetchone()
    return row[0]


def _insert_order_item(conn, order_id, product_id, quantity=3, unit_price=Decimal("19.99")):
    row = conn.execute(
        """
        INSERT INTO order_items (order_id, product_id, quantity, unit_price_at_purchase)
        VALUES (%s, %s, %s, %s)
        RETURNING order_item_id, line_total
        """,
        (order_id, product_id, quantity, unit_price),
    ).fetchone()
    return row[0], row[1]


def _insert_subscription(
    conn,
    customer_id,
    status="active",
    started_at=None,
    canceled_at=None,
    plan_tier="plus",
    billing_cycle="monthly",
    monthly_price=Decimal("12.00"),
    cancel_reason=None,
):
    if started_at is None:
        started_at = datetime(2024, 1, 1, tzinfo=timezone.utc)
    row = conn.execute(
        """
        INSERT INTO subscriptions (
            customer_id, plan_tier, billing_cycle, monthly_price, status,
            started_at, canceled_at, cancel_reason
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING subscription_id
        """,
        (
            customer_id,
            plan_tier,
            billing_cycle,
            monthly_price,
            status,
            started_at,
            canceled_at,
            cancel_reason,
        ),
    ).fetchone()
    return row[0]


def _insert_ticket(
    conn,
    customer_id,
    order_id=None,
    category="billing",
    priority="medium",
    status="open",
    csat_score=None,
    opened_at=None,
    resolved_at=None,
):
    if opened_at is None:
        opened_at = datetime(2024, 3, 1, tzinfo=timezone.utc)
    row = conn.execute(
        """
        INSERT INTO support_tickets (
            customer_id, order_id, category, priority, status, csat_score,
            opened_at, resolved_at
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING ticket_id
        """,
        (
            customer_id,
            order_id,
            category,
            priority,
            status,
            csat_score,
            opened_at,
            resolved_at,
        ),
    ).fetchone()
    return row[0]


def test_schema_tables_and_columns_exist(conn):
    tables = conn.execute(
        """
        SELECT table_name
        FROM information_schema.tables
        WHERE table_schema = 'public' AND table_type = 'BASE TABLE'
        ORDER BY table_name
        """
    ).fetchall()
    found = {row[0] for row in tables}
    assert set(EXPECTED_COLUMNS) <= found

    rows = conn.execute(
        """
        SELECT table_name, column_name, data_type, character_maximum_length,
               numeric_precision, numeric_scale, is_nullable, is_identity,
               identity_generation, is_generated
        FROM information_schema.columns
        WHERE table_schema = 'public'
          AND table_name = ANY(%s)
        ORDER BY table_name, ordinal_position
        """,
        (list(EXPECTED_COLUMNS),),
    ).fetchall()

    by_table: dict[str, list[str]] = {name: [] for name in EXPECTED_COLUMNS}
    details = {}
    for row in rows:
        table_name, column_name = row[0], row[1]
        by_table[table_name].append(column_name)
        details[(table_name, column_name)] = row

    for table_name, columns in EXPECTED_COLUMNS.items():
        assert by_table[table_name] == columns

    identity_columns = {
        "customers": "customer_id",
        "products": "product_id",
        "subscriptions": "subscription_id",
        "orders": "order_id",
        "order_items": "order_item_id",
        "support_tickets": "ticket_id",
    }
    for (table_name, column_name), (data_type, length, scale) in COLUMN_TYPES.items():
        row = details[(table_name, column_name)]
        assert row[2] == data_type
        if length is not None and data_type != "numeric":
            assert row[3] == length
        if data_type == "numeric":
            assert row[4] == length
            assert row[5] == scale
        if column_name == identity_columns.get(table_name):
            assert row[7] == "YES"
            assert row[8] == "ALWAYS"

    generated = details[("order_items", "line_total")]
    assert generated[9] == "ALWAYS"


def test_schema_sql_is_idempotent(conn):
    script = SCHEMA_PATH.read_text(encoding="utf-8")
    statements = _split_sql(script)
    assert statements, "db/schema.sql did not contain any statements"
    for statement in statements:
        conn.execute(statement)


def test_required_indexes_exist(conn):
    rows = conn.execute(
        """
        SELECT indexname
        FROM pg_indexes
        WHERE schemaname = 'public'
        """
    ).fetchall()
    found = {row[0] for row in rows}
    missing = [name for name in REQUIRED_INDEXES if name not in found]
    assert missing == []

    row = conn.execute(
        """
        SELECT i.indisunique, pg_get_expr(i.indpred, i.indrelid) AS predicate
        FROM pg_index i
        JOIN pg_class c ON c.oid = i.indexrelid
        WHERE c.relname = 'uq_subscriptions_one_active_per_customer'
        """
    ).fetchone()
    assert row is not None
    assert row[0] is True
    assert row[1] is not None
    # Postgres prints the predicate with type casts, e.g. ((status)::text = 'active'::text).
    predicate = re.sub(
        r"::[A-Za-z_][A-Za-z0-9_]*(?: [A-Za-z_][A-Za-z0-9_]*)*",
        "",
        row[1],
    )
    predicate = predicate.replace("(", "").replace(")", "")
    predicate = re.sub(r"\s+", " ", predicate).strip()
    assert predicate == "status = 'active'"


def test_happy_path_and_generated_line_total(conn):
    customer_id = _insert_customer(conn)
    product_id = _insert_product(conn)
    started = datetime(2024, 1, 1, tzinfo=timezone.utc)
    _insert_subscription(conn, customer_id, status="active", started_at=started)
    order_id = _insert_order(conn, customer_id)
    quantity = 3
    unit_price = Decimal("19.99")
    _item_id, line_total = _insert_order_item(
        conn, order_id, product_id, quantity=quantity, unit_price=unit_price
    )
    opened = datetime(2024, 3, 1, tzinfo=timezone.utc)
    resolved = opened + timedelta(days=2)
    _insert_ticket(
        conn,
        customer_id,
        order_id=order_id,
        status="resolved",
        csat_score=5,
        opened_at=opened,
        resolved_at=resolved,
    )

    assert line_total == Decimal(quantity) * unit_price
    counts = {}
    for table_name in EXPECTED_COLUMNS:
        counts[table_name] = conn.execute(f"SELECT COUNT(*) FROM {table_name}").fetchone()[0]
    assert all(count == 1 for count in counts.values())


def test_customers_reject_bad_email(conn):
    _expect_error(
        conn,
        CheckViolation,
        """
        INSERT INTO customers (
            email, full_name, country_code, acquisition_channel, signup_date
        )
        VALUES (%s, %s, %s, %s, %s)
        """,
        ("not-an-email", "Alice Example", "US", "organic", datetime(2024, 1, 15, tzinfo=timezone.utc)),
    )


def test_customers_reject_case_insensitive_duplicate_email(conn):
    _insert_customer(conn, email="alice@example.com")
    _expect_error(
        conn,
        UniqueViolation,
        """
        INSERT INTO customers (
            email, full_name, country_code, acquisition_channel, signup_date
        )
        VALUES (%s, %s, %s, %s, %s)
        """,
        (
            "Alice@Example.com",
            "Alice Other",
            "US",
            "referral",
            datetime(2024, 2, 1, tzinfo=timezone.utc),
        ),
    )


def test_customers_reject_bad_country_code(conn):
    _expect_error(
        conn,
        CheckViolation,
        """
        INSERT INTO customers (
            email, full_name, country_code, acquisition_channel, signup_date
        )
        VALUES (%s, %s, %s, %s, %s)
        """,
        ("bob@example.com", "Bob Example", "us", "organic", datetime(2024, 1, 15, tzinfo=timezone.utc)),
    )


def test_customers_reject_bad_acquisition_channel(conn):
    _expect_error(
        conn,
        CheckViolation,
        """
        INSERT INTO customers (
            email, full_name, country_code, acquisition_channel, signup_date
        )
        VALUES (%s, %s, %s, %s, %s)
        """,
        ("bob@example.com", "Bob Example", "US", "tv", datetime(2024, 1, 15, tzinfo=timezone.utc)),
    )


def test_customers_reject_blank_full_name(conn):
    _expect_error(
        conn,
        CheckViolation,
        """
        INSERT INTO customers (
            email, full_name, country_code, acquisition_channel, signup_date
        )
        VALUES (%s, %s, %s, %s, %s)
        """,
        ("bob@example.com", "   ", "US", "organic", datetime(2024, 1, 15, tzinfo=timezone.utc)),
    )


def test_products_reject_duplicate_sku(conn):
    _insert_product(conn, sku="SKU-001")
    _expect_error(
        conn,
        UniqueViolation,
        """
        INSERT INTO products (sku, product_name, category, unit_price, unit_cost)
        VALUES (%s, %s, %s, %s, %s)
        """,
        ("SKU-001", "Other Lamp", "electronics", Decimal("10.00"), Decimal("4.00")),
    )


def test_products_reject_nonpositive_unit_price(conn):
    _expect_error(
        conn,
        CheckViolation,
        """
        INSERT INTO products (sku, product_name, category, unit_price, unit_cost)
        VALUES (%s, %s, %s, %s, %s)
        """,
        ("SKU-ZERO", "Free Lamp", "home", Decimal("0.00"), Decimal("1.00")),
    )
    _expect_error(
        conn,
        CheckViolation,
        """
        INSERT INTO products (sku, product_name, category, unit_price, unit_cost)
        VALUES (%s, %s, %s, %s, %s)
        """,
        ("SKU-NEG", "Bad Lamp", "home", Decimal("-1.00"), Decimal("1.00")),
    )


def test_products_reject_negative_unit_cost(conn):
    _expect_error(
        conn,
        CheckViolation,
        """
        INSERT INTO products (sku, product_name, category, unit_price, unit_cost)
        VALUES (%s, %s, %s, %s, %s)
        """,
        ("SKU-COST", "Costly Lamp", "home", Decimal("10.00"), Decimal("-0.01")),
    )


def test_products_reject_bad_category(conn):
    _expect_error(
        conn,
        CheckViolation,
        """
        INSERT INTO products (sku, product_name, category, unit_price, unit_cost)
        VALUES (%s, %s, %s, %s, %s)
        """,
        ("SKU-CAT", "Mystery", "furniture", Decimal("10.00"), Decimal("1.00")),
    )


def test_subscriptions_reject_canceled_before_start(conn):
    customer_id = _insert_customer(conn)
    started = datetime(2024, 6, 1, tzinfo=timezone.utc)
    canceled = datetime(2024, 5, 1, tzinfo=timezone.utc)
    _expect_error(
        conn,
        CheckViolation,
        """
        INSERT INTO subscriptions (
            customer_id, plan_tier, billing_cycle, monthly_price, status,
            started_at, canceled_at
        )
        VALUES (%s, 'basic', 'monthly', 9.00, 'canceled', %s, %s)
        """,
        (customer_id, started, canceled),
    )


def test_subscriptions_reject_inconsistent_canceled_status(conn):
    customer_id = _insert_customer(conn)
    started = datetime(2024, 1, 1, tzinfo=timezone.utc)
    _expect_error(
        conn,
        CheckViolation,
        """
        INSERT INTO subscriptions (
            customer_id, plan_tier, billing_cycle, monthly_price, status, started_at
        )
        VALUES (%s, 'basic', 'monthly', 9.00, 'canceled', %s)
        """,
        (customer_id, started),
    )
    _expect_error(
        conn,
        CheckViolation,
        """
        INSERT INTO subscriptions (
            customer_id, plan_tier, billing_cycle, monthly_price, status,
            started_at, canceled_at
        )
        VALUES (%s, 'basic', 'monthly', 9.00, 'active', %s, %s)
        """,
        (customer_id, started, datetime(2024, 2, 1, tzinfo=timezone.utc)),
    )


def test_subscriptions_reject_two_active_for_same_customer(conn):
    customer_id = _insert_customer(conn)
    _insert_subscription(conn, customer_id, status="active")
    _expect_error(
        conn,
        UniqueViolation,
        """
        INSERT INTO subscriptions (
            customer_id, plan_tier, billing_cycle, monthly_price, status, started_at
        )
        VALUES (%s, 'pro', 'annual', 30.00, 'active', %s)
        """,
        (customer_id, datetime(2024, 2, 1, tzinfo=timezone.utc)),
    )


def test_subscriptions_allow_canceled_plus_active(conn):
    customer_id = _insert_customer(conn)
    started = datetime(2023, 1, 1, tzinfo=timezone.utc)
    canceled = datetime(2023, 12, 1, tzinfo=timezone.utc)
    canceled_id = _insert_subscription(
        conn,
        customer_id,
        status="canceled",
        started_at=started,
        canceled_at=canceled,
        cancel_reason="too expensive",
    )
    active_id = _insert_subscription(
        conn,
        customer_id,
        status="active",
        started_at=datetime(2024, 1, 1, tzinfo=timezone.utc),
        plan_tier="pro",
    )
    assert canceled_id != active_id
    count = conn.execute(
        "SELECT COUNT(*) FROM subscriptions WHERE customer_id = %s",
        (customer_id,),
    ).fetchone()[0]
    assert count == 2


def test_orders_reject_negative_amounts_and_bad_status_or_payment(conn):
    customer_id = _insert_customer(conn)
    order_date = datetime(2024, 2, 1, tzinfo=timezone.utc)
    base = (
        "INSERT INTO orders ("
        "customer_id, order_date, status, discount_amount, shipping_amount, "
        "total_amount, payment_method"
        ") VALUES (%s, %s, %s, %s, %s, %s, %s)"
    )
    _expect_error(
        conn,
        CheckViolation,
        base,
        (customer_id, order_date, "paid", Decimal("-0.01"), Decimal("0.00"), Decimal("1.00"), "card"),
    )
    _expect_error(
        conn,
        CheckViolation,
        base,
        (customer_id, order_date, "paid", Decimal("0.00"), Decimal("-0.01"), Decimal("1.00"), "card"),
    )
    _expect_error(
        conn,
        CheckViolation,
        base,
        (customer_id, order_date, "paid", Decimal("0.00"), Decimal("0.00"), Decimal("-0.01"), "card"),
    )
    _expect_error(
        conn,
        CheckViolation,
        base,
        (customer_id, order_date, "returned", Decimal("0.00"), Decimal("0.00"), Decimal("1.00"), "card"),
    )
    _expect_error(
        conn,
        CheckViolation,
        base,
        (customer_id, order_date, "paid", Decimal("0.00"), Decimal("0.00"), Decimal("1.00"), "cash"),
    )


def test_order_items_reject_bad_quantity_price_duplicate_and_missing_fk(conn):
    customer_id = _insert_customer(conn)
    product_id = _insert_product(conn)
    order_id = _insert_order(conn, customer_id)
    second_product = _insert_product(conn, sku="SKU-002", product_name="Pulse Cord")

    insert_item = (
        "INSERT INTO order_items (order_id, product_id, quantity, unit_price_at_purchase) "
        "VALUES (%s, %s, %s, %s)"
    )
    _expect_error(
        conn,
        CheckViolation,
        insert_item,
        (order_id, second_product, 0, Decimal("19.99")),
    )
    _expect_error(
        conn,
        CheckViolation,
        insert_item,
        (order_id, second_product, -1, Decimal("19.99")),
    )
    _expect_error(
        conn,
        CheckViolation,
        insert_item,
        (order_id, second_product, 1, Decimal("0.00")),
    )
    _expect_error(
        conn,
        CheckViolation,
        insert_item,
        (order_id, second_product, 1, Decimal("-5.00")),
    )
    _insert_order_item(conn, order_id, product_id)
    _expect_error(
        conn,
        UniqueViolation,
        insert_item,
        (order_id, product_id, 1, Decimal("19.99")),
    )
    _expect_error(
        conn,
        ForeignKeyViolation,
        insert_item,
        (order_id, 999999, 1, Decimal("19.99")),
    )


def test_deleting_order_cascades_to_order_items(conn):
    customer_id = _insert_customer(conn)
    product_id = _insert_product(conn)
    order_id = _insert_order(conn, customer_id)
    _insert_order_item(conn, order_id, product_id)
    conn.execute("DELETE FROM orders WHERE order_id = %s", (order_id,))
    remaining = conn.execute(
        "SELECT COUNT(*) FROM order_items WHERE order_id = %s",
        (order_id,),
    ).fetchone()[0]
    assert remaining == 0


def test_deleting_customer_with_orders_is_restricted(conn):
    customer_id = _insert_customer(conn)
    _insert_order(conn, customer_id)
    _expect_error(
        conn,
        ForeignKeyViolation,
        "DELETE FROM customers WHERE customer_id = %s",
        (customer_id,),
    )


def test_support_tickets_reject_resolved_before_open(conn):
    customer_id = _insert_customer(conn)
    opened = datetime(2024, 4, 2, tzinfo=timezone.utc)
    resolved = datetime(2024, 4, 1, tzinfo=timezone.utc)
    _expect_error(
        conn,
        CheckViolation,
        """
        INSERT INTO support_tickets (
            customer_id, category, priority, status, opened_at, resolved_at
        )
        VALUES (%s, 'shipping', 'low', 'resolved', %s, %s)
        """,
        (customer_id, opened, resolved),
    )


def test_support_tickets_reject_inconsistent_resolved_status(conn):
    customer_id = _insert_customer(conn)
    opened = datetime(2024, 4, 1, tzinfo=timezone.utc)
    _expect_error(
        conn,
        CheckViolation,
        """
        INSERT INTO support_tickets (
            customer_id, category, priority, status, opened_at
        )
        VALUES (%s, 'account', 'high', 'resolved', %s)
        """,
        (customer_id, opened),
    )
    _expect_error(
        conn,
        CheckViolation,
        """
        INSERT INTO support_tickets (
            customer_id, category, priority, status, opened_at, resolved_at
        )
        VALUES (%s, 'account', 'high', 'open', %s, %s)
        """,
        (customer_id, opened, opened + timedelta(hours=1)),
    )


@pytest.mark.parametrize("score", [0, 6])
def test_support_tickets_reject_csat_outside_range(conn, score):
    customer_id = _insert_customer(conn, email=f"csat{score}@example.com")
    _expect_error(
        conn,
        CheckViolation,
        """
        INSERT INTO support_tickets (
            customer_id, category, priority, status, csat_score, opened_at
        )
        VALUES (%s, 'other', 'low', 'open', %s, %s)
        """,
        (customer_id, score, datetime(2024, 4, 1, tzinfo=timezone.utc)),
    )


def test_deleting_order_sets_ticket_order_id_null(conn):
    customer_id = _insert_customer(conn)
    order_id = _insert_order(conn, customer_id)
    ticket_id = _insert_ticket(conn, customer_id, order_id=order_id, status="open")
    conn.execute("DELETE FROM orders WHERE order_id = %s", (order_id,))
    row = conn.execute(
        "SELECT order_id FROM support_tickets WHERE ticket_id = %s",
        (ticket_id,),
    ).fetchone()
    assert row is not None
    assert row[0] is None
