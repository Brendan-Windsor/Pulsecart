"""Deterministic synthetic data for the PulseCart warehouse.

The generator uses random.Random(seed) only. Business timestamps stay inside
2024-01-01 through REFERENCE_DATE and never call datetime.now().
"""

from __future__ import annotations

import argparse
import os
import random
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

import psycopg
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")

REFERENCE_DATE = datetime(2025, 12, 31, 23, 59, 59, tzinfo=timezone.utc)
WINDOW_START = datetime(2024, 1, 1, tzinfo=timezone.utc)
CENT = Decimal("0.01")
DEFAULT_DATABASE_URL = "postgresql://pulsecart:pulsecart_dev@localhost:5432/pulsecart"

PLAN_PRICE = {
    "basic": Decimal("9.99"),
    "plus": Decimal("19.99"),
    "pro": Decimal("39.99"),
    "enterprise": Decimal("99.99"),
}
# Annual monthly_price is 18% below the monthly list price (within 15-20%).
ANNUAL_FACTOR = Decimal("0.82")
CELL_CANCEL_RATE = {
    ("basic", "monthly"): 0.58,
    ("plus", "monthly"): 0.40,
    ("pro", "monthly"): 0.22,
    ("enterprise", "monthly"): 0.12,
    ("basic", "annual"): 0.14,
    ("plus", "annual"): 0.09,
    ("pro", "annual"): 0.05,
    ("enterprise", "annual"): 0.02,
}
CANCEL_REASONS = (
    "price_too_high",
    "low_usage",
    "poor_support",
    "switched_competitor",
    "missing_features",
    "budget_constraints",
)
COUNTRIES = ("US", "CA", "GB", "DE", "AU", "FR", "NL", "SG")
CHANNELS = ("organic", "paid_search", "social", "referral", "email", "partner")
CATEGORIES = (
    ("electronics", "ELEC", 8),
    ("home", "HOME", 8),
    ("apparel", "APPR", 8),
    ("wellness", "WELL", 7),
    ("accessories", "ACCS", 7),
    ("digital", "DIGI", 7),
)
PAYMENT_METHODS = ("card", "paypal", "apple_pay", "bank_transfer")
ORDER_STATUSES = ("delivered", "shipped", "paid", "pending", "canceled", "refunded")
ORDER_MIX = (0.72, 0.08, 0.07, 0.03, 0.05, 0.05)
RECOGNIZED_STATUSES = frozenset({"paid", "shipped", "delivered"})
NON_RECOGNIZED_STATUSES = ("pending", "canceled", "refunded")
TICKET_CATEGORIES = (
    "billing",
    "shipping",
    "product_defect",
    "account",
    "cancellation_request",
    "other",
)
SIGNAL_CATEGORIES = ("billing", "product_defect", "cancellation_request")
NORMAL_CATEGORIES = ("shipping", "account", "other", "billing")
TICKET_PRIORITIES = ("low", "medium", "high", "urgent")
TICKET_STATUSES = ("resolved", "closed", "open", "in_progress")
TICKET_STATUS_MIX = (0.42, 0.28, 0.18, 0.12)
SIGNAL_PRIORITIES = ("high", "urgent")
NORMAL_PRIORITIES = ("low", "medium")
TRUNCATE_SQL = (
    "TRUNCATE TABLE support_tickets, order_items, orders, subscriptions, "
    "products, customers RESTART IDENTITY CASCADE"
)
TABLES = (
    "customers",
    "products",
    "subscriptions",
    "orders",
    "order_items",
    "support_tickets",
)


def database_url() -> str:
    return os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL)


def plan_monthly_price(plan: str, cycle: str) -> Decimal:
    base = PLAN_PRICE[plan]
    if cycle == "annual":
        return (base * ANNUAL_FACTOR).quantize(CENT, rounding=ROUND_HALF_UP)
    return base


def allocate(total: int, weights: list[float]) -> list[int]:
    """Largest-remainder split. Deterministic for the same weights."""
    if total < 0:
        raise ValueError("total must be non-negative")
    if not weights:
        return []
    safe = [w if w > 0 else 0.0 for w in weights]
    weight_sum = sum(safe)
    if weight_sum <= 0:
        base, extra = divmod(total, len(safe))
        return [base + (1 if i < extra else 0) for i in range(len(safe))]
    exact = [total * w / weight_sum for w in safe]
    floors = [int(value) for value in exact]
    remainder = total - sum(floors)
    order = sorted(
        range(len(safe)),
        key=lambda index: (exact[index] - floors[index], -index),
        reverse=True,
    )
    for index in order[:remainder]:
        floors[index] += 1
    return floors


def expand(counts: list[int], labels: tuple[str, ...] | list[str]) -> list[str]:
    values: list[str] = []
    for label, count in zip(labels, counts):
        values.extend([label] * count)
    return values


def weighted_index(rng: random.Random, weights: list[float]) -> int:
    scaled = [max(1, int(weight * 1000)) for weight in weights]
    pick = rng.randrange(sum(scaled))
    cumulative = 0
    for index, weight in enumerate(scaled):
        cumulative += weight
        if pick < cumulative:
            return index
    return len(scaled) - 1


def random_ts_inclusive(rng: random.Random, start: datetime, end: datetime) -> datetime:
    if end < start:
        return start
    span = int((end - start).total_seconds())
    return start + timedelta(seconds=rng.randrange(span + 1))


def month_end(moment: datetime) -> datetime:
    if moment.month == 12:
        nxt = datetime(moment.year + 1, 1, 1, tzinfo=timezone.utc)
    else:
        nxt = datetime(moment.year, moment.month + 1, 1, tzinfo=timezone.utc)
    return min(REFERENCE_DATE, nxt - timedelta(seconds=1))


def iter_month_bounds():
    for index in range(24):
        year = 2024 + index // 12
        month = index % 12 + 1
        start = datetime(year, month, 1, tzinfo=timezone.utc)
        end = month_end(start)
        yield index, start, end


def signup_weights() -> list[float]:
    weights = []
    for index in range(24):
        base = 65 + (145 - 65) * (index / 23)
        month_number = index % 12 + 1
        if month_number in (10, 11, 12):
            base *= 1.12
        weights.append(base)
    return weights


def ensure_every_month(counts: list[int]) -> None:
    for index, count in enumerate(counts):
        if count == 0:
            donor = max(range(len(counts)), key=lambda item: counts[item])
            if counts[donor] > 1:
                counts[donor] -= 1
                counts[index] = 1


def months_overlapping(start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
    cursor = datetime(start.year, start.month, 1, tzinfo=timezone.utc)
    months = []
    while cursor <= end:
        if cursor.month == 12:
            nxt = datetime(cursor.year + 1, 1, 1, tzinfo=timezone.utc)
        else:
            nxt = datetime(cursor.year, cursor.month + 1, 1, tzinfo=timezone.utc)
        months.append((cursor, min(REFERENCE_DATE, nxt - timedelta(seconds=1))))
        cursor = nxt
    return months


def seasonal_date(rng: random.Random, start: datetime, end: datetime) -> datetime:
    if end < start:
        return start
    months = months_overlapping(start, end)
    weights = []
    for month_start, _month_end in months:
        index = (month_start.year - 2024) * 12 + (month_start.month - 1)
        index = max(0, min(23, index))
        weight = 1.0 + 0.9 * (index / 23)
        if month_start.month in (10, 11, 12):
            weight *= 1.5
        weights.append(weight)
    month_start, month_finish = months[weighted_index(rng, weights)]
    lo = max(start, month_start)
    hi = min(end, month_finish)
    return random_ts_inclusive(rng, lo, hi)


def cents_to_money(cents: int) -> Decimal:
    return (Decimal(cents) / Decimal(100)).quantize(CENT)


def drift_price(price: Decimal, rng: random.Random) -> Decimal:
    cents = int((price * 100).to_integral_value(rounding=ROUND_HALF_UP))
    basis_points = rng.randrange(500, 1001)
    sign = -1 if rng.randrange(2) == 0 else 1
    adjusted = cents * (10000 + sign * basis_points)
    new_cents = (adjusted + 5000) // 10000
    return cents_to_money(max(1, new_cents))


@dataclass
class Product:
    sku: str
    product_name: str
    category: str
    unit_price: Decimal
    unit_cost: Decimal
    is_active: bool


@dataclass
class Item:
    product_index: int
    quantity: int
    unit_price: Decimal


@dataclass
class Order:
    order_date: datetime
    status: str | None = None
    status_locked: bool = False
    discount: Decimal = Decimal("0.00")
    shipping: Decimal = Decimal("0.00")
    total: Decimal = Decimal("0.00")
    payment_method: str = "card"
    items: list[Item] = field(default_factory=list)
    low_spend: bool = False


@dataclass
class Subscription:
    plan_tier: str
    billing_cycle: str
    monthly_price: Decimal
    status: str
    started_at: datetime
    canceled_at: datetime | None
    cancel_reason: str | None


@dataclass
class Ticket:
    category: str
    priority: str
    status: str | None
    csat: int | None
    opened_at: datetime
    resolved_at: datetime | None
    signal: bool
    order: Order | None = None


@dataclass
class Customer:
    index: int
    email: str
    full_name: str
    country_code: str
    acquisition_channel: str
    signup_date: datetime
    is_anchor: bool = False
    no_recognized: bool = False
    plan: str | None = None
    cycle: str | None = None
    role: str | None = None
    subs: list[Subscription] = field(default_factory=list)
    orders: list[Order] = field(default_factory=list)
    tickets: list[Ticket] = field(default_factory=list)

    @property
    def is_churner(self) -> bool:
        return any(sub.status == "canceled" for sub in self.subs)

    @property
    def cancel_at(self) -> datetime | None:
        moments = [sub.canceled_at for sub in self.subs if sub.canceled_at is not None]
        return min(moments) if moments else None


@dataclass
class Dataset:
    products: list[Product]
    customers: list[Customer]


def build_products(rng: random.Random) -> list[Product]:
    products: list[Product] = []
    serial = 1
    for category, prefix, count in CATEGORIES:
        for _ in range(count):
            price_cents = rng.randrange(999, 50000)
            cost_pct = rng.randrange(35, 66)
            cost_cents = (price_cents * cost_pct + 50) // 100
            products.append(
                Product(
                    sku=f"PC-{prefix}-{serial:03d}",
                    product_name=f"Pulse {category.title()} {serial:03d}",
                    category=category,
                    unit_price=cents_to_money(price_cents),
                    unit_cost=cents_to_money(cost_cents),
                    is_active=True,
                )
            )
            serial += 1
    flags = [True] * 41 + [False] * 4
    rng.shuffle(flags)
    for product, is_active in zip(products, flags):
        product.is_active = is_active
    return products


def build_customers(rng: random.Random, n_customers: int) -> list[Customer]:
    counts = allocate(n_customers, signup_weights())
    if n_customers >= 24:
        ensure_every_month(counts)
    customers: list[Customer] = []
    for _month_index, start, end in iter_month_bounds():
        month_count = counts[_month_index]
        for offset in range(month_count):
            index = len(customers)
            customers.append(
                Customer(
                    index=index,
                    email=f"cust{index:04d}@pulsecart.example",
                    full_name=f"Synthetic User {index:04d}",
                    country_code="US",
                    acquisition_channel="organic",
                    signup_date=random_ts_inclusive(rng, start, end),
                    is_anchor=offset == 0,
                )
            )
    ranking = list(range(len(customers)))
    rng.shuffle(ranking)
    for rank, index in enumerate(ranking):
        customers[index].country_code = COUNTRIES[rank % len(COUNTRIES)]
        customers[index].acquisition_channel = CHANNELS[rank % len(CHANNELS)]
    pool = [customer for customer in customers if not customer.is_anchor]
    rng.shuffle(pool)
    no_recognized = round(0.045 * n_customers)
    for customer in pool[:no_recognized]:
        customer.no_recognized = True
    return customers


def schedule_start(customer: Customer, rng: random.Random) -> datetime:
    span = int((REFERENCE_DATE - customer.signup_date).total_seconds())
    if span <= 0:
        return customer.signup_date
    window = min(span, 45 * 24 * 3600)
    return customer.signup_date + timedelta(seconds=rng.randrange(window + 1))


def anchor_start(customer: Customer, rng: random.Random) -> datetime:
    latest = min(month_end(customer.signup_date), customer.signup_date + timedelta(days=3))
    return random_ts_inclusive(rng, customer.signup_date, latest)


def _take_weighted(rng: random.Random, items: list, k: int, weight_of) -> tuple[list, list]:
    pool = list(items)
    chosen = []
    for _ in range(min(k, len(pool))):
        weights = [max(1, int(weight_of(item))) for item in pool]
        pick = rng.randrange(sum(weights))
        cumulative = 0
        for index, weight in enumerate(weights):
            cumulative += weight
            if pick < cumulative:
                chosen.append(pool.pop(index))
                break
    return chosen, pool


def _triangular_seconds(rng: random.Random, low: int, high: int) -> int:
    """Average of two uniform draws, so mass sits mid-window instead of on the end date."""
    if high <= low:
        return low
    return (rng.randrange(low, high + 1) + rng.randrange(low, high + 1)) // 2


def schedule_canceled(customer: Customer, rng: random.Random) -> tuple[datetime, datetime]:
    signup = customer.signup_date
    remain_days = int((REFERENCE_DATE - signup).total_seconds() // 86400)
    if remain_days < 2:
        cancel = signup if signup <= REFERENCE_DATE else REFERENCE_DATE
        return signup, max(signup, cancel)
    start_delay = rng.randrange(0, min(20, remain_days))
    start = signup + timedelta(days=start_delay, hours=rng.randrange(0, 12))
    if start > REFERENCE_DATE:
        start = signup
    remain = int((REFERENCE_DATE - start).total_seconds())
    if remain <= 1:
        return start, REFERENCE_DATE
    # Stop short of the reference date so cancellations are not piled on the final month.
    if remain >= 120 * 86400:
        duration = _triangular_seconds(rng, 100 * 86400, max(100 * 86400, int(remain * 0.72)))
    elif remain >= 40 * 86400:
        duration = _triangular_seconds(rng, 30 * 86400, max(30 * 86400, int(remain * 0.72)))
    else:
        duration = _triangular_seconds(rng, 1, remain)
    cancel = min(REFERENCE_DATE, start + timedelta(seconds=duration))
    if cancel < start:
        cancel = start
    return start, cancel


def add_single(customer: Customer, rng: random.Random, status: str) -> None:
    price = plan_monthly_price(customer.plan, customer.cycle)
    if status == "canceled":
        start, cancel = schedule_canceled(customer, rng)
        customer.subs.append(
            Subscription(
                customer.plan,
                customer.cycle,
                price,
                "canceled",
                start,
                cancel,
                CANCEL_REASONS[rng.randrange(len(CANCEL_REASONS))],
            )
        )
        return
    start = anchor_start(customer, rng) if status == "anchor" else schedule_start(customer, rng)
    stored = "active" if status == "anchor" else status
    customer.subs.append(
        Subscription(customer.plan, customer.cycle, price, stored, start, None, None)
    )


def add_winback(customer: Customer, rng: random.Random) -> None:
    signup = customer.signup_date
    start_cap = min(REFERENCE_DATE, signup + timedelta(days=14))
    start1 = random_ts_inclusive(rng, signup, start_cap)
    latest_cancel = REFERENCE_DATE - timedelta(days=10)
    earliest_cancel = start1 + timedelta(days=40)
    price = plan_monthly_price(customer.plan, customer.cycle)
    reason = CANCEL_REASONS[rng.randrange(len(CANCEL_REASONS))]
    if earliest_cancel > latest_cancel:
        add_single(customer, rng, "canceled")
        return
    span = int((latest_cancel - earliest_cancel).total_seconds())
    cancel = earliest_cancel + timedelta(seconds=_triangular_seconds(rng, 0, span))
    start2 = cancel + timedelta(days=rng.randrange(1, 8))
    if start2 > REFERENCE_DATE:
        start2 = REFERENCE_DATE
    if start2 < cancel:
        start2 = cancel
    customer.subs.append(
        Subscription(customer.plan, customer.cycle, price, "canceled", start1, cancel, reason)
    )
    customer.subs.append(
        Subscription(customer.plan, customer.cycle, price, "active", start2, None, None)
    )


def assign_subscriptions(customers: list[Customer], rng: random.Random) -> None:
    anchors = [customer for customer in customers if customer.is_anchor]
    others = [customer for customer in customers if not customer.is_anchor]
    rng.shuffle(others)
    target = round(0.83 * len(customers))
    target = min(len(customers), max(target, len(anchors)))
    extras = others[: target - len(anchors)]

    rng.shuffle(extras)
    plans = expand(allocate(len(extras), [0.42, 0.28, 0.20, 0.10]), list(PLAN_PRICE))
    for customer, plan in zip(extras, plans):
        customer.plan = plan
    rng.shuffle(extras)
    cycles = expand(allocate(len(extras), [0.70, 0.30]), ["monthly", "annual"])
    for customer, cycle in zip(extras, cycles):
        customer.cycle = cycle

    for customer in anchors:
        customer.plan = "pro"
        customer.cycle = "monthly"
        customer.role = "anchor"

    long_tenure = [
        customer
        for customer in extras
        if (REFERENCE_DATE - customer.signup_date).days >= 200
    ]
    rng.shuffle(long_tenure)
    n_win = min(len(long_tenure), round(0.065 * (len(extras) + len(anchors))))
    for customer in long_tenure[:n_win]:
        customer.role = "winback"

    groups: dict[tuple[str, str], list[Customer]] = defaultdict(list)
    for customer in extras:
        if customer.role != "winback":
            groups[(customer.plan, customer.cycle)].append(customer)
    for key, members in groups.items():
        cancel_count = round(CELL_CANCEL_RATE[key] * len(members))
        # Longer-tenured customers are the ones who have had time to churn.
        chosen, retained_members = _take_weighted(
            rng,
            members,
            cancel_count,
            lambda customer: max(1, (REFERENCE_DATE - customer.signup_date).days),
        )
        for customer in chosen:
            customer.role = "canceled"
        for customer in retained_members:
            customer.role = "retained"

    retained = [customer for customer in extras if customer.role == "retained"]
    rng.shuffle(retained)
    parts = allocate(len(retained), [0.78, 0.12, 0.10])
    if len(retained) >= 3:
        for index in (1, 2):
            if parts[index] == 0 and parts[0] > 1:
                parts[0] -= 1
                parts[index] += 1
    labels = (["active"] * parts[0]) + (["paused"] * parts[1]) + (["past_due"] * parts[2])
    for customer, label in zip(retained, labels):
        customer.role = label

    for customer in customers:
        if customer.role == "anchor":
            add_single(customer, rng, "anchor")
        elif customer.role == "winback":
            add_winback(customer, rng)
        elif customer.role in ("active", "paused", "past_due", "canceled"):
            add_single(customer, rng, customer.role)


def churner_order_date(customer: Customer, rng: random.Random) -> datetime:
    start = customer.signup_date
    cancel = customer.cancel_at or REFERENCE_DATE
    end = REFERENCE_DATE
    boundary_90 = cancel - timedelta(days=90)
    boundary_60 = cancel - timedelta(days=60)
    roll = rng.randrange(100)

    def pick(lo: datetime, hi: datetime) -> datetime | None:
        if hi < lo:
            return None
        return random_ts_inclusive(rng, lo, hi)

    if roll < 6 and cancel < end:
        chosen = pick(cancel, end)
        if chosen:
            return chosen
    if roll < 80:
        chosen = pick(start, min(end, boundary_90 - timedelta(seconds=1)))
        if chosen:
            return chosen
    if roll < 94:
        chosen = pick(max(start, boundary_90), min(end, boundary_60 - timedelta(seconds=1)))
        if chosen:
            return chosen
    chosen = pick(max(start, boundary_60), min(end, cancel - timedelta(seconds=1)))
    if chosen:
        return chosen
    fallback = pick(start, min(end, cancel))
    return fallback or start


def is_low_spend(customer: Customer, when: datetime) -> bool:
    if customer.cancel_at is None:
        return False
    return customer.cancel_at - timedelta(days=90) <= when < customer.cancel_at


def build_items(products: list[Product], rng: random.Random, low_spend: bool) -> list[Item]:
    if low_spend:
        n_items = 1 if rng.randrange(100) < 75 else 2
        ranked = sorted(range(len(products)), key=lambda index: (products[index].unit_price, index))
        band = ranked[: max(8, len(products) // 3)]
        rng.shuffle(band)
        chosen = band[:n_items]
    else:
        n_items = rng.randrange(1, 5)
        chosen = rng.sample(range(len(products)), n_items)
    items = []
    for product_index in chosen:
        quantity = 1 if low_spend else rng.randrange(1, 4)
        items.append(Item(product_index, quantity, drift_price(products[product_index].unit_price, rng)))
    return items


def price_order(items: list[Item], rng: random.Random) -> tuple[Decimal, Decimal, Decimal]:
    subtotal = sum((Decimal(item.quantity) * item.unit_price for item in items), Decimal("0.00"))
    subtotal = subtotal.quantize(CENT)
    if rng.randrange(100) < 18:
        percent = 5 if rng.randrange(2) == 0 else 10
        discount = (subtotal * Decimal(percent) / Decimal(100)).quantize(CENT, rounding=ROUND_HALF_UP)
        if discount > subtotal:
            discount = subtotal
    else:
        discount = Decimal("0.00")
    roll = rng.randrange(100)
    if roll < 40:
        shipping = Decimal("0.00")
    elif roll < 75:
        shipping = Decimal("4.99")
    else:
        shipping = Decimal("9.99")
    total = subtotal - discount + shipping
    if total < 0:
        total = Decimal("0.00")
    return discount, shipping, total.quantize(CENT)


def make_order(
    customer: Customer,
    products: list[Product],
    rng: random.Random,
    when: datetime | None,
    locked_delivered: bool,
) -> None:
    if when is None:
        if customer.is_churner:
            when = churner_order_date(customer, rng)
        else:
            when = seasonal_date(rng, customer.signup_date, REFERENCE_DATE)
    if when < customer.signup_date:
        when = customer.signup_date
    if when > REFERENCE_DATE:
        when = REFERENCE_DATE
    low_spend = is_low_spend(customer, when)
    items = build_items(products, rng, low_spend)
    discount, shipping, total = price_order(items, rng)
    customer.orders.append(
        Order(
            order_date=when,
            status="delivered" if locked_delivered else None,
            status_locked=locked_delivered,
            discount=discount,
            shipping=shipping,
            total=total,
            payment_method=PAYMENT_METHODS[rng.randrange(len(PAYMENT_METHODS))],
            items=items,
            low_spend=low_spend,
        )
    )


def order_target(n_customers: int) -> int:
    return round(14000 * n_customers / 2500)


def ticket_target(n_customers: int) -> int:
    return round(3500 * n_customers / 2500)


def draw_status(quota: dict[str, int], preferred: tuple[str, ...] | list[str]) -> str:
    for status in preferred:
        if quota.get(status, 0) > 0:
            quota[status] -= 1
            return status
    for status, remaining in quota.items():
        if remaining > 0:
            quota[status] -= 1
            return status
    raise RuntimeError("order status quota exhausted")


def assign_statuses(customers: list[Customer], rng: random.Random) -> None:
    orders = [order for customer in customers for order in customer.orders]
    quota = dict(zip(ORDER_STATUSES, allocate(len(orders), list(ORDER_MIX))))
    for order in orders:
        if order.status_locked and order.status is not None:
            if quota[order.status] == 0:
                order.status_locked = False
                order.status = None
            else:
                quota[order.status] -= 1
    forced = [
        order
        for customer in customers
        if customer.no_recognized
        for order in customer.orders
        if not order.status_locked
    ]
    non_recognized_left = sum(quota[status] for status in NON_RECOGNIZED_STATUSES)
    if len(forced) > non_recognized_left:
        need = len(forced) - non_recognized_left
        move = min(need, quota["delivered"])
        quota["delivered"] -= move
        quota["pending"] += move
    churn = [
        order
        for customer in customers
        if customer.is_churner and not customer.no_recognized
        for order in customer.orders
        if not order.status_locked
    ]
    normal = [
        order
        for customer in customers
        if not customer.is_churner and not customer.no_recognized
        for order in customer.orders
        if not order.status_locked
    ]
    rng.shuffle(forced)
    rng.shuffle(churn)
    rng.shuffle(normal)
    reserved_bad = {
        "canceled": quota["canceled"] * 30 // 100,
        "refunded": quota["refunded"] * 30 // 100,
    }
    for status, reserved in reserved_bad.items():
        quota[status] -= reserved
    for order in forced:
        order.status = draw_status(quota, NON_RECOGNIZED_STATUSES)
    cut = len(churn) * 35 // 100
    for order in churn[:cut]:
        order.status = draw_status(
            quota, ("canceled", "refunded", "pending", "delivered", "shipped", "paid")
        )
    for status, reserved in reserved_bad.items():
        quota[status] += reserved
    for order in churn[cut:]:
        order.status = draw_status(quota, ORDER_STATUSES)
    for order in normal:
        order.status = draw_status(
            quota, ("delivered", "shipped", "paid", "pending", "canceled", "refunded")
        )
    if any(remaining for remaining in quota.values()):
        raise RuntimeError(f"unused order status quota: {quota}")


def build_orders(customers: list[Customer], products: list[Product], rng: random.Random) -> None:
    for customer in customers:
        if not customer.is_anchor:
            continue
        make_order(
            customer,
            products,
            rng,
            when=random_ts_inclusive(rng, customer.signup_date, month_end(customer.signup_date)),
            locked_delivered=True,
        )
    for customer in customers:
        if customer.is_anchor or customer.no_recognized or customer.orders:
            continue
        make_order(customer, products, rng, when=None, locked_delivered=True)
    current = sum(len(customer.orders) for customer in customers)
    remaining = max(0, order_target(len(customers)) - current)
    weights = []
    for customer in customers:
        tenure_months = max(1, (REFERENCE_DATE - customer.signup_date).days) / 30
        weight = tenure_months
        if customer.no_recognized:
            weight *= 0.25
        elif customer.is_churner:
            weight *= 0.7
        else:
            weight *= 1.15
        weights.append(weight)
    for customer, extra in zip(customers, allocate(remaining, weights)):
        for _ in range(extra):
            make_order(customer, products, rng, when=None, locked_delivered=False)
    assign_statuses(customers, rng)


def choose_opened(
    customer: Customer, rng: random.Random, latest: datetime, signal: bool
) -> tuple[datetime, Order | None]:
    earliest = customer.signup_date
    if latest < earliest:
        latest = earliest
    want_link = rng.randrange(100) < 58
    if want_link and customer.orders:
        eligible = [order for order in customer.orders if order.order_date <= latest]
        if eligible:
            order = eligible[rng.randrange(len(eligible))]
            opened = random_ts_inclusive(rng, max(earliest, order.order_date), latest)
            return opened, order
    opened = random_ts_inclusive(rng, earliest, latest)
    if signal:
        return opened, None
    eligible = [order for order in customer.orders if order.order_date <= opened]
    if eligible and rng.randrange(100) < 35:
        return opened, eligible[rng.randrange(len(eligible))]
    return opened, None


def build_tickets(customers: list[Customer], rng: random.Random) -> None:
    weights = [5.0 if customer.is_churner else 1.0 for customer in customers]
    counts = allocate(ticket_target(len(customers)), weights)
    created: list[tuple[Customer, Ticket]] = []
    for customer, count in zip(customers, counts):
        for _ in range(count):
            signal = bool(customer.is_churner and customer.cancel_at and rng.randrange(100) < 80)
            latest = REFERENCE_DATE
            if signal:
                latest = customer.cancel_at - timedelta(seconds=1)
                if latest < customer.signup_date:
                    signal = False
                    latest = REFERENCE_DATE
            if signal:
                category = SIGNAL_CATEGORIES[rng.randrange(len(SIGNAL_CATEGORIES))]
                priority = SIGNAL_PRIORITIES[rng.randrange(len(SIGNAL_PRIORITIES))]
            else:
                category = NORMAL_CATEGORIES[rng.randrange(len(NORMAL_CATEGORIES))]
                priority = NORMAL_PRIORITIES[rng.randrange(len(NORMAL_PRIORITIES))]
            opened, order = choose_opened(customer, rng, latest, signal)
            ticket = Ticket(category, priority, None, None, opened, None, signal, order)
            customer.tickets.append(ticket)
            created.append((customer, ticket))
    statuses = expand(allocate(len(created), list(TICKET_STATUS_MIX)), TICKET_STATUSES)
    rng.shuffle(statuses)
    resolved: list[tuple[Customer, Ticket]] = []
    for (customer, ticket), status in zip(created, statuses):
        ticket.status = status
        if status in ("resolved", "closed"):
            span = int((REFERENCE_DATE - ticket.opened_at).total_seconds())
            if span <= 0:
                ticket.resolved_at = ticket.opened_at
            else:
                ticket.resolved_at = ticket.opened_at + timedelta(seconds=rng.randrange(span + 1))
            resolved.append((customer, ticket))
        else:
            ticket.resolved_at = None
            ticket.csat = None
    rng.shuffle(resolved)
    scored = round(0.80 * len(resolved))
    for index, (_customer, ticket) in enumerate(resolved):
        if index >= scored:
            ticket.csat = None
            continue
        if ticket.signal:
            ticket.csat = 1 if rng.randrange(100) < 70 else 2
        else:
            roll = rng.randrange(100)
            ticket.csat = 4 if roll < 45 else 5 if roll < 90 else 3
    repair_links(customers, rng)
    repair_coverage(customers, rng)


def repair_links(customers: list[Customer], rng: random.Random) -> None:
    tickets = [ticket for customer in customers for ticket in customer.tickets]
    if not tickets:
        return
    target = round(0.55 * len(tickets))

    def eligible(customer: Customer, ticket: Ticket) -> list[Order]:
        upper = REFERENCE_DATE
        if ticket.signal and customer.cancel_at is not None:
            upper = min(upper, customer.cancel_at - timedelta(seconds=1))
        ready = [order for order in customer.orders if order.order_date <= ticket.opened_at]
        if ready:
            return ready
        movable = [
            order
            for order in customer.orders
            if customer.signup_date <= order.order_date <= upper
        ]
        if not movable:
            return []
        order = movable[rng.randrange(len(movable))]
        ticket.opened_at = order.order_date
        if ticket.resolved_at is not None and ticket.resolved_at < ticket.opened_at:
            ticket.resolved_at = min(REFERENCE_DATE, ticket.opened_at)
        return [order]

    linked = [ticket for ticket in tickets if ticket.order is not None]
    if len(linked) < round(0.50 * len(tickets)):
        pool: list[tuple[Ticket, list[Order]]] = []
        for customer in customers:
            for ticket in customer.tickets:
                if ticket.order is None:
                    choices = eligible(customer, ticket)
                    if choices:
                        pool.append((ticket, choices))
        rng.shuffle(pool)
        for ticket, choices in pool[: max(0, target - len(linked))]:
            ticket.order = choices[rng.randrange(len(choices))]
    linked = [ticket for ticket in tickets if ticket.order is not None]
    if len(linked) > round(0.60 * len(tickets)):
        rng.shuffle(linked)
        for ticket in linked[: len(linked) - target]:
            ticket.order = None
    # Signal tickets stay strictly before cancellation, including after link repair.
    for customer in customers:
        cancel_at = customer.cancel_at
        if cancel_at is None:
            continue
        for ticket in customer.tickets:
            if not ticket.signal or ticket.opened_at < cancel_at:
                continue
            adjusted = cancel_at - timedelta(seconds=1)
            if adjusted < customer.signup_date:
                ticket.signal = False
                continue
            ticket.opened_at = adjusted
            if ticket.order is not None and ticket.order.order_date > ticket.opened_at:
                ticket.order = None
            if ticket.resolved_at is not None and ticket.resolved_at < ticket.opened_at:
                ticket.resolved_at = ticket.opened_at


def repair_coverage(customers: list[Customer], rng: random.Random) -> None:
    tickets = [ticket for customer in customers for ticket in customer.tickets]
    orders = [order for customer in customers for order in customer.orders]

    def fill(items, values, required, getter, setter):
        present = {getter(item) for item in items}
        missing = [value for value in required if value not in present]
        if not missing or not items:
            return
        rng.shuffle(items)
        for value, item in zip(missing, items):
            setter(item, value)

    fill(orders, None, PAYMENT_METHODS, lambda order: order.payment_method, lambda order, value: setattr(order, "payment_method", value))
    fill(tickets, None, TICKET_CATEGORIES, lambda ticket: ticket.category, lambda ticket, value: setattr(ticket, "category", value))
    fill(tickets, None, TICKET_PRIORITIES, lambda ticket: ticket.priority, lambda ticket, value: setattr(ticket, "priority", value))
    fill(tickets, None, TICKET_STATUSES, lambda ticket: ticket.status, lambda ticket, value: setattr(ticket, "status", value))
    for ticket in tickets:
        if ticket.status in ("open", "in_progress"):
            ticket.resolved_at = None
            ticket.csat = None
        elif ticket.resolved_at is None:
            ticket.resolved_at = ticket.opened_at


def rate(numerator: int, denominator: int) -> float:
    if denominator == 0:
        return 0.0
    return numerator / denominator


def validate(dataset: Dataset, n_customers: int) -> None:
    customers = dataset.customers
    products = dataset.products
    if len(customers) != n_customers:
        raise RuntimeError(f"expected {n_customers} customers, built {len(customers)}")
    if len(products) != 45:
        raise RuntimeError(f"expected 45 products, built {len(products)}")
    emails = [customer.email.lower() for customer in customers]
    if len(emails) != len(set(emails)):
        raise RuntimeError("emails are not case-insensitively unique")
    if set(product.category for product in products) != {item[0] for item in CATEGORIES}:
        raise RuntimeError("product categories are incomplete")
    active_products = sum(1 for product in products if product.is_active)
    if not 0.85 <= active_products / len(products) <= 0.95:
        raise RuntimeError(f"active product ratio {active_products / len(products):.3f}")
    for product in products:
        if not Decimal("9.99") <= product.unit_price <= Decimal("499.99"):
            raise RuntimeError(f"price out of range: {product.unit_price}")
        ratio = product.unit_cost / product.unit_price
        if not Decimal("0.34") <= ratio <= Decimal("0.66"):
            raise RuntimeError(f"cost ratio {ratio} for {product.sku}")
    if set(customer.country_code for customer in customers) != set(COUNTRIES):
        raise RuntimeError("country coverage is incomplete")
    if set(customer.acquisition_channel for customer in customers) != set(CHANNELS):
        raise RuntimeError("acquisition channel coverage is incomplete")

    subs = [sub for customer in customers for sub in customer.subs]
    orders = [order for customer in customers for order in customer.orders]
    items = [item for order in orders for item in order.items]
    tickets = [ticket for customer in customers for ticket in customer.tickets]
    months = {(customer.signup_date.year, customer.signup_date.month) for customer in customers}
    if n_customers >= 24 and len(months) != 24:
        raise RuntimeError(f"signups cover {len(months)} months")

    for customer in customers:
        if not WINDOW_START <= customer.signup_date <= REFERENCE_DATE:
            raise RuntimeError(f"signup outside window: {customer.email}")
        active_subs = [sub for sub in customer.subs if sub.status == "active"]
        if len(active_subs) > 1:
            raise RuntimeError(f"multiple active subscriptions for {customer.email}")
        if len(customer.subs) == 2:
            if customer.subs[0].status != "canceled" or customer.subs[1].status != "active":
                raise RuntimeError(f"win-back shape invalid for {customer.email}")
            if customer.subs[1].started_at < customer.subs[0].canceled_at:
                raise RuntimeError(f"win-back starts before cancel for {customer.email}")
        recognized = 0
        for order in customer.orders:
            if not customer.signup_date <= order.order_date <= REFERENCE_DATE:
                raise RuntimeError(f"order date outside tenure for {customer.email}")
            if order.status not in ORDER_STATUSES:
                raise RuntimeError(f"bad order status {order.status}")
            product_ids = [item.product_index for item in order.items]
            if len(product_ids) != len(set(product_ids)) or not 1 <= len(product_ids) <= 4:
                raise RuntimeError(f"order items invalid for {customer.email}")
            subtotal = sum(
                (Decimal(item.quantity) * item.unit_price for item in order.items),
                Decimal("0.00"),
            ).quantize(CENT)
            expected = subtotal - order.discount + order.shipping
            if expected < 0:
                expected = Decimal("0.00")
            if order.total != expected.quantize(CENT):
                raise RuntimeError(f"total mismatch for {customer.email}: {order.total} != {expected}")
            if order.status in RECOGNIZED_STATUSES:
                recognized += 1
            for item in order.items:
                ratio = item.unit_price / products[item.product_index].unit_price
                if not (Decimal("0.89") <= ratio <= Decimal("0.955") or Decimal("1.045") <= ratio <= Decimal("1.11")):
                    raise RuntimeError(f"drift {ratio} outside 5-10%")
        if customer.no_recognized and recognized:
            raise RuntimeError(f"{customer.email} was marked no-recognized but has recognized orders")
        if not customer.no_recognized and recognized == 0:
            raise RuntimeError(f"{customer.email} has no recognized order")
        for sub in customer.subs:
            if not customer.signup_date <= sub.started_at <= REFERENCE_DATE:
                raise RuntimeError(f"subscription start outside tenure for {customer.email}")
            if sub.status == "canceled":
                if sub.canceled_at is None or sub.cancel_reason not in CANCEL_REASONS:
                    raise RuntimeError(f"canceled subscription missing metadata for {customer.email}")
                if not sub.started_at <= sub.canceled_at <= REFERENCE_DATE:
                    raise RuntimeError(f"canceled_at outside range for {customer.email}")
            elif sub.canceled_at is not None or sub.cancel_reason is not None:
                raise RuntimeError(f"non-canceled subscription has cancel metadata for {customer.email}")
        for ticket in customer.tickets:
            if not customer.signup_date <= ticket.opened_at <= REFERENCE_DATE:
                raise RuntimeError(f"ticket opened outside tenure for {customer.email}")
            if ticket.order is not None:
                if ticket.order not in customer.orders or ticket.order.order_date > ticket.opened_at:
                    raise RuntimeError(f"ticket linked to an ineligible order for {customer.email}")
            if ticket.signal and customer.cancel_at is not None and ticket.opened_at >= customer.cancel_at:
                raise RuntimeError(f"signal ticket is not strictly before cancel for {customer.email}")
            if ticket.status in ("resolved", "closed"):
                if ticket.resolved_at is None or not ticket.opened_at <= ticket.resolved_at <= REFERENCE_DATE:
                    raise RuntimeError(f"resolved_at invalid for {customer.email}")
            elif ticket.resolved_at is not None or ticket.csat is not None:
                raise RuntimeError(f"open ticket has resolution metadata for {customer.email}")
            if ticket.csat is not None and not 1 <= ticket.csat <= 5:
                raise RuntimeError(f"csat out of range for {customer.email}")

    if n_customers < 500:
        return

    sub_customers = sum(1 for customer in customers if customer.subs)
    churned_rows = sum(1 for sub in subs if sub.status == "canceled")
    churn = rate(churned_rows, len(subs))
    if n_customers == 2500:
        if not 0.80 * n_customers <= sub_customers <= 0.85 * n_customers:
            raise RuntimeError(f"subscriber customers {sub_customers}")
        if not 2000 <= len(subs) <= 2350:
            raise RuntimeError(f"subscription rows {len(subs)}")
        winbacks = sum(1 for customer in customers if len(customer.subs) == 2)
        if not 0.05 * sub_customers <= winbacks <= 0.08 * sub_customers:
            raise RuntimeError(f"win-backs {winbacks} of {sub_customers}")
        if not 0.22 <= churn <= 0.38:
            raise RuntimeError(f"overall churn {churn:.3f}")
        if not 10000 <= len(orders) <= 18000:
            raise RuntimeError(f"orders {len(orders)}")
        if not 20000 <= len(items) <= 40000:
            raise RuntimeError(f"order items {len(items)}")
        if not 2500 <= len(tickets) <= 4500:
            raise RuntimeError(f"tickets {len(tickets)}")
        zero_recognized = sum(
            1
            for customer in customers
            if not any(order.status in RECOGNIZED_STATUSES for order in customer.orders)
        )
        if not 0.03 * n_customers <= zero_recognized <= 0.06 * n_customers:
            raise RuntimeError(f"zero-recognized customers {zero_recognized}")
    if not 0.15 <= churn <= 0.45:
        raise RuntimeError(f"overall churn {churn:.3f}")

    def cycle_rate(cycle: str) -> float:
        rows = [sub for sub in subs if sub.billing_cycle == cycle]
        return rate(sum(1 for sub in rows if sub.status == "canceled"), len(rows))

    def plan_rate(plan: str) -> float:
        rows = [sub for sub in subs if sub.plan_tier == plan]
        return rate(sum(1 for sub in rows if sub.status == "canceled"), len(rows))

    monthly = cycle_rate("monthly")
    annual = cycle_rate("annual")
    if annual <= 0 or not monthly > annual:
        raise RuntimeError(f"monthly churn {monthly:.3f} is not above annual {annual:.3f}")
    if n_customers == 2500 and not 2.0 <= monthly / annual <= 3.0:
        raise RuntimeError(
            f"monthly/annual churn ratio {monthly / annual:.3f} "
            f"(monthly={monthly:.3f}, annual={annual:.3f}, overall={churn:.3f})"
        )
    if not plan_rate("basic") > plan_rate("pro"):
        raise RuntimeError("basic churn does not exceed pro")
    if not plan_rate("basic") > plan_rate("enterprise"):
        raise RuntimeError("basic churn does not exceed enterprise")
    if len({sub.status for sub in subs}) != 4:
        raise RuntimeError("subscription statuses are incomplete")
    if len({order.status for order in orders}) != 6:
        raise RuntimeError("order statuses are incomplete")
    if tickets:
        linked = sum(1 for ticket in tickets if ticket.order is not None)
        link_ratio = linked / len(tickets)
        if not 0.50 <= link_ratio <= 0.60:
            raise RuntimeError(f"ticket link rate {link_ratio:.3f}")
        closed = [ticket for ticket in tickets if ticket.status in ("resolved", "closed")]
        if closed:
            scored = sum(1 for ticket in closed if ticket.csat is not None)
            csat_ratio = scored / len(closed)
            if not 0.75 <= csat_ratio <= 0.85:
                raise RuntimeError(f"csat coverage {csat_ratio:.3f}")


def build_dataset(seed: int, n_customers: int) -> Dataset:
    rng = random.Random(seed)
    products = build_products(rng)
    customers = build_customers(rng, n_customers)
    assign_subscriptions(customers, rng)
    build_orders(customers, products, rng)
    build_tickets(customers, rng)
    dataset = Dataset(products, customers)
    validate(dataset, n_customers)
    return dataset


def _counts(conn) -> dict[str, int]:
    counts = {}
    for table in TABLES:
        counts[table] = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    return counts


def _log(counts: dict[str, int]) -> None:
    print("Seed complete.")
    for table in TABLES:
        print(f"{table}: {counts[table]}")


def _copy(conn, sql: str, rows: list[tuple]) -> None:
    with conn.cursor() as cur:
        with cur.copy(sql) as copy:
            for row in rows:
                copy.write_row(row)


def _insert(conn, dataset: Dataset) -> None:
    _copy(
        conn,
        """
        COPY products (
            sku, product_name, category, unit_price, unit_cost, is_active, created_at
        ) FROM STDIN
        """,
        [
            (
                product.sku,
                product.product_name,
                product.category,
                product.unit_price,
                product.unit_cost,
                product.is_active,
                REFERENCE_DATE,
            )
            for product in dataset.products
        ],
    )
    _copy(
        conn,
        """
        COPY customers (
            email, full_name, country_code, acquisition_channel, signup_date, created_at
        ) FROM STDIN
        """,
        [
            (
                customer.email,
                customer.full_name,
                customer.country_code,
                customer.acquisition_channel,
                customer.signup_date,
                REFERENCE_DATE,
            )
            for customer in dataset.customers
        ],
    )
    email_to_id = {
        email: customer_id
        for customer_id, email in conn.execute("SELECT customer_id, email FROM customers")
    }
    sku_to_id = {
        sku: product_id
        for product_id, sku in conn.execute("SELECT product_id, sku FROM products")
    }
    subscription_rows = []
    for customer in dataset.customers:
        customer_id = email_to_id[customer.email]
        for sub in customer.subs:
            subscription_rows.append(
                (
                    customer_id,
                    sub.plan_tier,
                    sub.billing_cycle,
                    sub.monthly_price,
                    sub.status,
                    sub.started_at,
                    sub.canceled_at,
                    sub.cancel_reason,
                    REFERENCE_DATE,
                )
            )
    _copy(
        conn,
        """
        COPY subscriptions (
            customer_id, plan_tier, billing_cycle, monthly_price, status,
            started_at, canceled_at, cancel_reason, created_at
        ) FROM STDIN
        """,
        subscription_rows,
    )
    flat_orders: list[tuple[Customer, Order]] = []
    order_rows = []
    for customer in dataset.customers:
        customer_id = email_to_id[customer.email]
        for order in customer.orders:
            flat_orders.append((customer, order))
            order_rows.append(
                (
                    customer_id,
                    order.order_date,
                    order.status,
                    order.discount,
                    order.shipping,
                    order.total,
                    order.payment_method,
                    REFERENCE_DATE,
                )
            )
    _copy(
        conn,
        """
        COPY orders (
            customer_id, order_date, status, discount_amount, shipping_amount,
            total_amount, payment_method, created_at
        ) FROM STDIN
        """,
        order_rows,
    )
    order_ids = [row[0] for row in conn.execute("SELECT order_id FROM orders ORDER BY order_id")]
    if len(order_ids) != len(flat_orders):
        raise RuntimeError("order id count does not match inserted orders")
    order_to_id = {id(order): order_id for (_customer, order), order_id in zip(flat_orders, order_ids)}
    item_rows = []
    ticket_rows = []
    for (customer, order), order_id in zip(flat_orders, order_ids):
        for item in order.items:
            product = dataset.products[item.product_index]
            item_rows.append(
                (
                    order_id,
                    sku_to_id[product.sku],
                    item.quantity,
                    item.unit_price,
                )
            )
    for customer in dataset.customers:
        customer_id = email_to_id[customer.email]
        for ticket in customer.tickets:
            order_id = None if ticket.order is None else order_to_id[id(ticket.order)]
            ticket_rows.append(
                (
                    customer_id,
                    order_id,
                    ticket.category,
                    ticket.priority,
                    ticket.status,
                    ticket.csat,
                    ticket.opened_at,
                    ticket.resolved_at,
                    REFERENCE_DATE,
                )
            )
    _copy(
        conn,
        """
        COPY order_items (order_id, product_id, quantity, unit_price_at_purchase) FROM STDIN
        """,
        item_rows,
    )
    _copy(
        conn,
        """
        COPY support_tickets (
            customer_id, order_id, category, priority, status, csat_score,
            opened_at, resolved_at, created_at
        ) FROM STDIN
        """,
        ticket_rows,
    )


def seed_database(
    conn=None,
    *,
    seed: int = 42,
    customers: int = 2500,
    reset: bool = False,
    commit: bool = True,
) -> dict:
    """Insert one deterministic dataset.

    When ``commit`` is false the caller owns the transaction and can roll it
    back. A non-reset call against a non-empty customer table inserts nothing.
    """
    own_conn = conn is None
    if own_conn:
        conn = psycopg.connect(database_url())
    try:
        existing = conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0]
        if not reset and existing > 0:
            print(f"Database already seeded ({existing} customers); skipping insert.")
            if commit and own_conn:
                conn.rollback()
            return {"skipped": True, "customers": existing}
        if reset:
            conn.execute(TRUNCATE_SQL)
        dataset = build_dataset(seed, customers)
        _insert(conn, dataset)
        counts = _counts(conn)
        _log(counts)
        if commit:
            conn.commit()
        return {"skipped": False, **counts}
    except Exception:
        conn.rollback()
        raise
    finally:
        if own_conn:
            conn.close()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Seed PulseCart with deterministic synthetic data")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--customers", type=int, default=2500)
    parser.add_argument("--reset", action="store_true")
    args = parser.parse_args(argv)
    seed_database(seed=args.seed, customers=args.customers, reset=args.reset, commit=True)


if __name__ == "__main__":
    main()
