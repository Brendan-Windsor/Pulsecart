"""Live checks for the deterministic seeder and the analytical views."""

from __future__ import annotations

import importlib.util
import os
import sys
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
VIEWS_PATH = ROOT / "db" / "views.sql"
load_dotenv(ROOT / ".env")

DATABASE_URL = os.environ.get(
    "DATABASE_URL",
    "postgresql://pulsecart:pulsecart_dev@localhost:5432/pulsecart",
)

_SPEC = importlib.util.spec_from_file_location("pulsecart_seed", ROOT / "db" / "seed.py")
seed_mod = importlib.util.module_from_spec(_SPEC)
sys.modules["pulsecart_seed"] = seed_mod
_SPEC.loader.exec_module(seed_mod)

UTC = timezone.utc
REFERENCE = datetime(2025, 12, 31, 23, 59, 59, tzinfo=UTC)

VIEW_COLUMNS = {
    "vw_monthly_kpis": [
        "month_start",
        "new_customers",
        "active_subscribers",
        "mrr",
        "churned_subscribers",
        "monthly_churn_rate",
        "order_count",
        "order_revenue",
        "total_revenue",
        "aov",
        "mom_revenue_growth_pct",
        "rolling_3m_revenue",
        "support_ticket_count",
        "avg_csat",
    ],
    "vw_cohort_retention": [
        "cohort_month",
        "cohort_size",
        "months_since_signup",
        "active_customers",
        "retention_rate_pct",
        "cohort_revenue",
    ],
    "vw_customer_rfm": [
        "customer_id",
        "email",
        "full_name",
        "country_code",
        "acquisition_channel",
        "signup_date",
        "last_order_date",
        "recency_days",
        "frequency",
        "monetary",
        "r_score",
        "f_score",
        "m_score",
        "rfm_score",
        "rfm_segment",
    ],
}

# Hand-calculated from the fixture inserted by test_view_math_on_small_fixture.
EXPECTED_KPIS = [
    (
        date(2024, 1, 1),
        2,
        2,
        Decimal("30.00"),
        0,
        None,
        1,
        Decimal("100.00"),
        Decimal("130.00"),
        Decimal("100.00"),
        None,
        Decimal("130.00"),
        2,
        Decimal("5.00"),
    ),
    (
        date(2024, 2, 1),
        1,
        1,
        Decimal("10.00"),
        1,
        Decimal("0.5000"),
        2,
        Decimal("65.00"),
        Decimal("75.00"),
        Decimal("32.50"),
        Decimal("-42.31"),
        Decimal("102.50"),
        2,
        Decimal("3.00"),
    ),
    (
        date(2024, 3, 1),
        1,
        2,
        Decimal("50.00"),
        0,
        Decimal("0.0000"),
        0,
        Decimal("0.00"),
        Decimal("50.00"),
        None,
        Decimal("-33.33"),
        Decimal("85.00"),
        0,
        None,
    ),
]

EXPECTED_COHORTS = [
    (date(2024, 1, 1), 2, 0, 2, Decimal("100.00"), Decimal("100.00")),
    (date(2024, 1, 1), 2, 1, 2, Decimal("100.00"), Decimal("40.00")),
    (date(2024, 1, 1), 2, 2, 1, Decimal("50.00"), Decimal("0.00")),
    (date(2024, 2, 1), 1, 0, 1, Decimal("100.00"), Decimal("25.00")),
    (date(2024, 2, 1), 1, 1, 0, Decimal("0.00"), Decimal("0.00")),
    (date(2024, 3, 1), 1, 0, 1, Decimal("100.00"), Decimal("0.00")),
]


def _split_sql(script: str) -> list[str]:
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


@pytest.fixture
def conn():
    connection = psycopg.connect(DATABASE_URL)
    try:
        yield connection
    finally:
        connection.rollback()
        connection.close()


def _ts(year, month, day, hour=0, minute=0, second=0):
    return datetime(year, month, day, hour, minute, second, tzinfo=UTC)


def _insert_customer(conn, email, full_name, country, channel, signup):
    row = conn.execute(
        """
        INSERT INTO customers (
            email, full_name, country_code, acquisition_channel, signup_date
        )
        VALUES (%s, %s, %s, %s, %s)
        RETURNING customer_id
        """,
        (email, full_name, country, channel, signup),
    ).fetchone()
    return row[0]


def _insert_subscription(
    conn, customer_id, price, status, started, canceled=None, reason=None, plan="plus", cycle="monthly"
):
    conn.execute(
        """
        INSERT INTO subscriptions (
            customer_id, plan_tier, billing_cycle, monthly_price, status,
            started_at, canceled_at, cancel_reason
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (customer_id, plan, cycle, price, status, started, canceled, reason),
    )


def _insert_order(conn, customer_id, when, status, total, payment="card"):
    conn.execute(
        """
        INSERT INTO orders (
            customer_id, order_date, status, discount_amount, shipping_amount,
            total_amount, payment_method
        )
        VALUES (%s, %s, %s, 0, 0, %s, %s)
        """,
        (customer_id, when, status, total, payment),
    )


def _insert_ticket(conn, customer_id, opened, status, resolved=None, csat=None, category="billing", priority="low"):
    conn.execute(
        """
        INSERT INTO support_tickets (
            customer_id, category, priority, status, csat_score, opened_at, resolved_at
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        """,
        (customer_id, category, priority, status, csat, opened, resolved),
    )


def _load_fixture(conn):
    ann = _insert_customer(conn, "ann@example.com", "Ann Example", "US", "organic", _ts(2024, 1, 10))
    bob = _insert_customer(conn, "bob@example.com", "Bob Example", "CA", "paid_search", _ts(2024, 1, 20))
    cam = _insert_customer(conn, "cam@example.com", "Cam Example", "GB", "social", _ts(2024, 2, 5))
    dee = _insert_customer(conn, "dee@example.com", "Dee Example", "DE", "referral", _ts(2024, 3, 1))

    _insert_subscription(conn, ann, Decimal("10.00"), "active", _ts(2024, 1, 10))
    _insert_subscription(
        conn,
        bob,
        Decimal("20.00"),
        "canceled",
        _ts(2024, 1, 15),
        canceled=_ts(2024, 2, 15),
        reason="price_too_high",
        plan="basic",
    )
    _insert_subscription(
        conn, cam, Decimal("30.00"), "paused", _ts(2024, 2, 5), plan="pro", cycle="annual"
    )
    _insert_subscription(
        conn, dee, Decimal("40.00"), "active", _ts(2024, 3, 15), plan="enterprise"
    )

    _insert_order(conn, ann, _ts(2024, 1, 15), "delivered", Decimal("100.00"))
    _insert_order(conn, ann, _ts(2024, 1, 20), "pending", Decimal("999.00"), payment="paypal")
    _insert_order(conn, bob, _ts(2024, 1, 25), "canceled", Decimal("50.00"), payment="apple_pay")
    _insert_order(conn, bob, _ts(2024, 2, 10), "refunded", Decimal("80.00"), payment="bank_transfer")
    _insert_order(conn, ann, _ts(2024, 2, 10), "paid", Decimal("40.00"))
    _insert_order(conn, cam, _ts(2024, 2, 20), "shipped", Decimal("25.00"))

    _insert_ticket(
        conn, ann, _ts(2024, 1, 16), "resolved", resolved=_ts(2024, 1, 18), csat=5, category="shipping"
    )
    _insert_ticket(conn, ann, _ts(2024, 1, 22), "open", category="account", priority="medium")
    _insert_ticket(
        conn, bob, _ts(2024, 2, 2), "resolved", resolved=_ts(2024, 2, 4), csat=4, priority="medium"
    )
    _insert_ticket(
        conn,
        cam,
        _ts(2024, 2, 12),
        "closed",
        resolved=_ts(2024, 2, 13),
        csat=2,
        category="product_defect",
        priority="high",
    )


def _checksum(conn):
    counts = {}
    for table in (
        "customers",
        "products",
        "subscriptions",
        "orders",
        "order_items",
        "support_tickets",
    ):
        counts[table] = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    total_amount = conn.execute("SELECT COALESCE(SUM(total_amount), 0) FROM orders").fetchone()[0]
    monthly_price = conn.execute(
        "SELECT COALESCE(SUM(monthly_price), 0) FROM subscriptions"
    ).fetchone()[0]
    order_status = dict(
        conn.execute(
            "SELECT status, COUNT(*) FROM orders GROUP BY status ORDER BY status"
        ).fetchall()
    )
    subscription_status = dict(
        conn.execute(
            "SELECT status, COUNT(*) FROM subscriptions GROUP BY status ORDER BY status"
        ).fetchall()
    )
    return counts, total_amount, monthly_price, order_status, subscription_status


def test_views_exist_and_sql_is_idempotent(conn):
    found = {
        row[0]
        for row in conn.execute(
            """
            SELECT table_name
            FROM information_schema.views
            WHERE table_schema = 'public'
            """
        )
    }
    assert set(VIEW_COLUMNS) <= found

    for view, columns in VIEW_COLUMNS.items():
        rows = conn.execute(
            """
            SELECT column_name
            FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = %s
            ORDER BY ordinal_position
            """,
            (view,),
        ).fetchall()
        assert [row[0] for row in rows] == columns

    statements = _split_sql(VIEWS_PATH.read_text(encoding="utf-8"))
    assert len(statements) == 3
    for statement in statements:
        conn.execute(statement)

    found_after = {
        row[0]
        for row in conn.execute(
            """
            SELECT table_name
            FROM information_schema.views
            WHERE table_schema = 'public'
            """
        )
    }
    assert set(VIEW_COLUMNS) <= found_after


def test_view_math_on_small_fixture(conn):
    _load_fixture(conn)

    kpi_sql = "SELECT " + ", ".join(VIEW_COLUMNS["vw_monthly_kpis"]) + " FROM vw_monthly_kpis ORDER BY month_start"
    kpis = conn.execute(kpi_sql).fetchall()
    assert kpis == EXPECTED_KPIS

    cohort_sql = (
        "SELECT "
        + ", ".join(VIEW_COLUMNS["vw_cohort_retention"])
        + " FROM vw_cohort_retention ORDER BY cohort_month, months_since_signup"
    )
    cohorts = conn.execute(cohort_sql).fetchall()
    assert cohorts == EXPECTED_COHORTS

    rfm = conn.execute(
        """
        SELECT email, last_order_date, recency_days, frequency, monetary,
               r_score, f_score, m_score, rfm_score, rfm_segment
        FROM vw_customer_rfm
        ORDER BY email
        """
    ).fetchall()
    by_email = {row[0]: row for row in rfm}
    assert set(by_email) == {
        "ann@example.com",
        "bob@example.com",
        "cam@example.com",
        "dee@example.com",
    }

    ann = by_email["ann@example.com"]
    cam = by_email["cam@example.com"]
    assert ann[1] == _ts(2024, 2, 10)
    assert ann[2] == 20
    assert ann[3] == 2
    assert ann[4] == Decimal("140.00")
    assert cam[1] == _ts(2024, 2, 20)
    assert cam[2] == 10
    assert cam[3] == 1
    assert cam[4] == Decimal("25.00")
    assert cam[5] > ann[5]

    for email in ("bob@example.com", "dee@example.com"):
        row = by_email[email]
        assert row[1] is None
        assert row[2] is None
        assert row[3] == 0
        assert row[4] == Decimal("0.00")
        assert row[5:8] == (1, 1, 1)
        assert row[8] == 3
        assert row[9] == "No Orders"

    for row in rfm:
        assert row[8] == row[5] + row[6] + row[7]
        assert row[9]


def test_seeder_is_deterministic_and_respects_constraints(conn, capsys):
    first = seed_mod.seed_database(conn, seed=42, customers=150, reset=True, commit=False)
    assert first["skipped"] is False
    assert first["customers"] == 150
    original = _checksum(conn)

    capsys.readouterr()
    skipped = seed_mod.seed_database(conn, seed=42, customers=150, reset=False, commit=False)
    message = capsys.readouterr().out
    assert skipped["skipped"] is True
    assert skipped["customers"] == 150
    assert "150" in message
    assert _checksum(conn) == original

    seed_mod.seed_database(conn, seed=42, customers=150, reset=True, commit=False)
    assert _checksum(conn) == original

    mismatches = conn.execute(
        """
        SELECT COUNT(*)
        FROM orders o
        WHERE o.total_amount IS DISTINCT FROM GREATEST(
            0::numeric,
            COALESCE(
                (SELECT SUM(i.line_total) FROM order_items i WHERE i.order_id = o.order_id),
                0
            ) - o.discount_amount + o.shipping_amount
        )
        """
    ).fetchone()[0]
    assert mismatches == 0

    violations = conn.execute(
        """
        SELECT
            (
                SELECT COUNT(*)
                FROM orders o
                JOIN customers c ON c.customer_id = o.customer_id
                WHERE o.order_date < c.signup_date
                   OR o.order_date > TIMESTAMPTZ '2025-12-31 23:59:59+00'
            )
            + (
                SELECT COUNT(*)
                FROM subscriptions s
                JOIN customers c ON c.customer_id = s.customer_id
                WHERE s.started_at < c.signup_date
                   OR s.started_at > TIMESTAMPTZ '2025-12-31 23:59:59+00'
                   OR (
                       s.status = 'canceled'
                       AND (
                           s.canceled_at IS NULL
                           OR s.canceled_at < s.started_at
                           OR s.canceled_at > TIMESTAMPTZ '2025-12-31 23:59:59+00'
                           OR s.cancel_reason IS NULL
                       )
                   )
                   OR (
                       s.status <> 'canceled'
                       AND (s.canceled_at IS NOT NULL OR s.cancel_reason IS NOT NULL)
                   )
            )
            + (
                SELECT COUNT(*)
                FROM support_tickets t
                JOIN customers c ON c.customer_id = t.customer_id
                LEFT JOIN orders o ON o.order_id = t.order_id
                WHERE t.opened_at < c.signup_date
                   OR t.opened_at > TIMESTAMPTZ '2025-12-31 23:59:59+00'
                   OR (
                       t.order_id IS NOT NULL
                       AND (
                           o.order_id IS NULL
                           OR o.customer_id <> t.customer_id
                           OR o.order_date > t.opened_at
                       )
                   )
                   OR (
                       t.status IN ('resolved', 'closed')
                       AND (
                           t.resolved_at IS NULL
                           OR t.resolved_at < t.opened_at
                           OR t.resolved_at > TIMESTAMPTZ '2025-12-31 23:59:59+00'
                       )
                   )
                   OR (t.status IN ('open', 'in_progress') AND t.resolved_at IS NOT NULL)
            )
        """
    ).fetchone()[0]
    assert violations == 0


def test_churn_signals_on_at_least_500_customers(conn):
    seeded = seed_mod.seed_database(conn, seed=42, customers=800, reset=True, commit=False)
    assert seeded["customers"] == 800
    assert seeded["customers"] >= 500

    overall = conn.execute(
        """
        SELECT COUNT(*) FILTER (WHERE status = 'canceled')::numeric / COUNT(*)
        FROM subscriptions
        """
    ).fetchone()[0]
    assert Decimal("0.15") <= overall <= Decimal("0.45")

    rates = dict(
        conn.execute(
            """
            SELECT billing_cycle,
                   COUNT(*) FILTER (WHERE status = 'canceled')::numeric / COUNT(*)
            FROM subscriptions
            GROUP BY billing_cycle
            """
        ).fetchall()
    )
    assert rates["monthly"] > rates["annual"]

    cancel_tickets, cancel_csat, active_tickets, active_csat = conn.execute(
        """
        WITH cancel_stats AS (
            SELECT AVG(ticket_n)::numeric AS avg_tickets,
                   AVG(mean_csat)::numeric AS avg_csat
            FROM (
                SELECT c.customer_id,
                       COUNT(t.ticket_id) AS ticket_n,
                       AVG(t.csat_score) FILTER (WHERE t.csat_score IS NOT NULL) AS mean_csat
                FROM (
                    SELECT customer_id, MIN(canceled_at) AS canceled_at
                    FROM subscriptions
                    WHERE status = 'canceled'
                    GROUP BY customer_id
                ) c
                LEFT JOIN support_tickets t
                    ON t.customer_id = c.customer_id
                   AND t.opened_at < c.canceled_at
                GROUP BY c.customer_id
            ) s
        ),
        active_stats AS (
            SELECT AVG(ticket_n)::numeric AS avg_tickets,
                   AVG(mean_csat)::numeric AS avg_csat
            FROM (
                SELECT s.customer_id,
                       COUNT(t.ticket_id) AS ticket_n,
                       AVG(t.csat_score) FILTER (WHERE t.csat_score IS NOT NULL) AS mean_csat
                FROM subscriptions s
                LEFT JOIN support_tickets t ON t.customer_id = s.customer_id
                WHERE s.status = 'active'
                  AND NOT EXISTS (
                      SELECT 1
                      FROM subscriptions canceled
                      WHERE canceled.customer_id = s.customer_id
                        AND canceled.status = 'canceled'
                  )
                GROUP BY s.customer_id
            ) s
        )
        SELECT c.avg_tickets, c.avg_csat, a.avg_tickets, a.avg_csat
        FROM cancel_stats c
        CROSS JOIN active_stats a
        """
    ).fetchone()
    assert cancel_tickets > active_tickets
    assert cancel_csat < active_csat


def test_seeded_views_cover_the_reporting_window(conn):
    seeded = seed_mod.seed_database(conn, seed=42, customers=2500, reset=True, commit=False)
    assert seeded["customers"] == 2500

    months = conn.execute(
        """
        SELECT month_start, mrr, order_revenue
        FROM vw_monthly_kpis
        ORDER BY month_start
        """
    ).fetchall()
    assert len(months) == 24
    assert months[0][0] == date(2024, 1, 1)
    assert months[-1][0] == date(2025, 12, 1)
    assert all(mrr > 0 and revenue > 0 for _month, mrr, revenue in months)

    retention = conn.execute(
        """
        SELECT
            COUNT(*) FILTER (
                WHERE retention_rate_pct < 0 OR retention_rate_pct > 100
            ),
            COUNT(*) FILTER (
                WHERE months_since_signup = 0 AND retention_rate_pct <> 100.00
            ),
            COUNT(*)
        FROM vw_cohort_retention
        """
    ).fetchone()
    assert retention[0] == 0
    assert retention[1] == 0
    assert retention[2] > 0

    rfm = conn.execute(
        """
        SELECT COUNT(*),
               COUNT(*) FILTER (WHERE rfm_segment IS NULL),
               COUNT(DISTINCT rfm_segment)
        FROM vw_customer_rfm
        """
    ).fetchone()
    assert rfm[0] == seeded["customers"]
    assert rfm[1] == 0
    assert rfm[2] >= 3


def test_analytical_views_do_not_depend_on_session_timezone(conn):
    seeded = seed_mod.seed_database(conn, seed=42, customers=2500, reset=True, commit=False)
    assert seeded["customers"] == 2500

    for statement in _split_sql(VIEWS_PATH.read_text(encoding="utf-8")):
        conn.execute(statement)
    conn.execute("ANALYZE")

    # Copy each view under both session time zones, then EXCEPT the copies.
    # timestamptz equality is by instant, so a session TimeZone label cannot
    # hide a real row difference.
    conn.execute("SET TIME ZONE 'UTC'")
    for view in VIEW_COLUMNS:
        conn.execute(f"CREATE TEMP TABLE snap_utc_{view} AS SELECT * FROM {view}")

    conn.execute("SET TIME ZONE 'America/Chicago'")
    for view in VIEW_COLUMNS:
        conn.execute(f"CREATE TEMP TABLE snap_chi_{view} AS SELECT * FROM {view}")
        utc_rows, chicago_rows, differing_rows = conn.execute(
            f"""
            SELECT
                (SELECT COUNT(*) FROM snap_utc_{view}),
                (SELECT COUNT(*) FROM snap_chi_{view}),
                (
                    SELECT COUNT(*) FROM (
                        SELECT * FROM snap_utc_{view}
                        EXCEPT
                        SELECT * FROM snap_chi_{view}
                    ) utc_only
                ) + (
                    SELECT COUNT(*) FROM (
                        SELECT * FROM snap_chi_{view}
                        EXCEPT
                        SELECT * FROM snap_utc_{view}
                    ) chicago_only
                )
            """
        ).fetchone()
        assert utc_rows > 0
        assert utc_rows == chicago_rows
        assert differing_rows == 0
