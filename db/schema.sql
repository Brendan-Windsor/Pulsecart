-- Customers: people who sign up and can place orders, hold subscriptions, and open tickets.
CREATE TABLE IF NOT EXISTS customers (
    customer_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    email VARCHAR(255) NOT NULL,
    full_name VARCHAR(150) NOT NULL,
    country_code CHAR(2) NOT NULL,
    acquisition_channel VARCHAR(50) NOT NULL,
    signup_date TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT chk_customers_email_format CHECK (email ~* '^[^@\s]+@[^@\s]+\.[^@\s]+$'),
    CONSTRAINT chk_customers_full_name_nonempty CHECK (char_length(trim(full_name)) > 0),
    CONSTRAINT chk_customers_country_code_iso2 CHECK (country_code ~ '^[A-Z]{2}$'),
    CONSTRAINT chk_customers_acquisition_channel CHECK (
        acquisition_channel IN ('organic', 'paid_search', 'social', 'referral', 'email', 'partner')
    )
);

-- Products: sellable catalog items with a stable SKU and a stored unit price and cost.
CREATE TABLE IF NOT EXISTS products (
    product_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    sku VARCHAR(64) NOT NULL UNIQUE,
    product_name VARCHAR(200) NOT NULL,
    category VARCHAR(80) NOT NULL,
    unit_price NUMERIC(10, 2) NOT NULL,
    unit_cost NUMERIC(10, 2) NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT chk_products_sku_nonempty CHECK (char_length(trim(sku)) > 0),
    CONSTRAINT chk_products_name_nonempty CHECK (char_length(trim(product_name)) > 0),
    CONSTRAINT chk_products_category CHECK (
        category IN ('electronics', 'home', 'apparel', 'wellness', 'accessories', 'digital')
    ),
    CONSTRAINT chk_products_unit_price_positive CHECK (unit_price > 0),
    CONSTRAINT chk_products_unit_cost_nonneg CHECK (unit_cost >= 0)
);

-- Subscriptions: a customer's plan. At most one row per customer may be active.
CREATE TABLE IF NOT EXISTS subscriptions (
    subscription_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    customer_id BIGINT NOT NULL REFERENCES customers (customer_id) ON DELETE RESTRICT,
    plan_tier VARCHAR(30) NOT NULL,
    billing_cycle VARCHAR(20) NOT NULL,
    monthly_price NUMERIC(10, 2) NOT NULL,
    status VARCHAR(20) NOT NULL,
    started_at TIMESTAMPTZ NOT NULL,
    canceled_at TIMESTAMPTZ NULL,
    cancel_reason VARCHAR(100) NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT chk_subscriptions_plan_tier CHECK (
        plan_tier IN ('basic', 'plus', 'pro', 'enterprise')
    ),
    CONSTRAINT chk_subscriptions_billing_cycle CHECK (billing_cycle IN ('monthly', 'annual')),
    CONSTRAINT chk_subscriptions_monthly_price_positive CHECK (monthly_price > 0),
    CONSTRAINT chk_subscriptions_status CHECK (
        status IN ('active', 'paused', 'canceled', 'past_due')
    ),
    CONSTRAINT chk_subscriptions_canceled_after_start CHECK (
        canceled_at IS NULL OR canceled_at >= started_at
    ),
    CONSTRAINT chk_subscriptions_status_canceled_consistency CHECK (
        (status = 'canceled' AND canceled_at IS NOT NULL)
        OR (status <> 'canceled' AND canceled_at IS NULL)
    )
);

-- Orders: a purchase placed by a customer. Line items live in order_items.
CREATE TABLE IF NOT EXISTS orders (
    order_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    customer_id BIGINT NOT NULL REFERENCES customers (customer_id) ON DELETE RESTRICT,
    order_date TIMESTAMPTZ NOT NULL,
    status VARCHAR(20) NOT NULL,
    discount_amount NUMERIC(10, 2) NOT NULL DEFAULT 0.00,
    shipping_amount NUMERIC(10, 2) NOT NULL DEFAULT 0.00,
    total_amount NUMERIC(12, 2) NOT NULL,
    payment_method VARCHAR(30) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT chk_orders_status CHECK (
        status IN ('pending', 'paid', 'shipped', 'delivered', 'canceled', 'refunded')
    ),
    CONSTRAINT chk_orders_discount_nonneg CHECK (discount_amount >= 0),
    CONSTRAINT chk_orders_shipping_nonneg CHECK (shipping_amount >= 0),
    CONSTRAINT chk_orders_total_nonneg CHECK (total_amount >= 0),
    CONSTRAINT chk_orders_payment_method CHECK (
        payment_method IN ('card', 'paypal', 'apple_pay', 'bank_transfer')
    )
);

-- Order items: one product line on an order. line_total is quantity times the price paid.
CREATE TABLE IF NOT EXISTS order_items (
    order_item_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    order_id BIGINT NOT NULL REFERENCES orders (order_id) ON DELETE CASCADE,
    product_id BIGINT NOT NULL REFERENCES products (product_id) ON DELETE RESTRICT,
    quantity INTEGER NOT NULL,
    unit_price_at_purchase NUMERIC(10, 2) NOT NULL,
    line_total NUMERIC(12, 2) GENERATED ALWAYS AS (quantity * unit_price_at_purchase) STORED,
    CONSTRAINT chk_order_items_quantity_positive CHECK (quantity > 0),
    CONSTRAINT chk_order_items_unit_price_positive CHECK (unit_price_at_purchase > 0),
    CONSTRAINT uq_order_items_order_product UNIQUE (order_id, product_id)
);

-- Support tickets: a customer request, optionally linked to an order.
CREATE TABLE IF NOT EXISTS support_tickets (
    ticket_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    customer_id BIGINT NOT NULL REFERENCES customers (customer_id) ON DELETE RESTRICT,
    order_id BIGINT NULL REFERENCES orders (order_id) ON DELETE SET NULL,
    category VARCHAR(40) NOT NULL,
    priority VARCHAR(20) NOT NULL,
    status VARCHAR(20) NOT NULL,
    csat_score SMALLINT NULL,
    opened_at TIMESTAMPTZ NOT NULL,
    resolved_at TIMESTAMPTZ NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT chk_support_tickets_category CHECK (
        category IN (
            'billing',
            'shipping',
            'product_defect',
            'account',
            'cancellation_request',
            'other'
        )
    ),
    CONSTRAINT chk_support_tickets_priority CHECK (
        priority IN ('low', 'medium', 'high', 'urgent')
    ),
    CONSTRAINT chk_support_tickets_status CHECK (
        status IN ('open', 'in_progress', 'resolved', 'closed')
    ),
    CONSTRAINT chk_support_tickets_csat_range CHECK (
        csat_score IS NULL OR csat_score BETWEEN 1 AND 5
    ),
    CONSTRAINT chk_support_tickets_resolved_after_open CHECK (
        resolved_at IS NULL OR resolved_at >= opened_at
    ),
    CONSTRAINT chk_support_tickets_status_resolved_consistency CHECK (
        (status IN ('resolved', 'closed') AND resolved_at IS NOT NULL)
        OR (status IN ('open', 'in_progress') AND resolved_at IS NULL)
    )
);

-- Case-insensitive email uniqueness. Not a column UNIQUE constraint.
CREATE UNIQUE INDEX IF NOT EXISTS uq_customers_email_lower ON customers (LOWER(email));

CREATE INDEX IF NOT EXISTS idx_customers_signup_date ON customers (signup_date);

CREATE INDEX IF NOT EXISTS idx_products_category_active ON products (category, is_active);

CREATE INDEX IF NOT EXISTS idx_subscriptions_customer_started
    ON subscriptions (customer_id, started_at DESC);

CREATE INDEX IF NOT EXISTS idx_subscriptions_status_canceled
    ON subscriptions (status, canceled_at);

CREATE UNIQUE INDEX IF NOT EXISTS uq_subscriptions_one_active_per_customer
    ON subscriptions (customer_id)
    WHERE status = 'active';

CREATE INDEX IF NOT EXISTS idx_orders_customer_date ON orders (customer_id, order_date DESC);

CREATE INDEX IF NOT EXISTS idx_orders_status_date ON orders (status, order_date);

CREATE INDEX IF NOT EXISTS idx_order_items_product_order ON order_items (product_id, order_id);

CREATE INDEX IF NOT EXISTS idx_support_tickets_customer_opened
    ON support_tickets (customer_id, opened_at DESC);

CREATE INDEX IF NOT EXISTS idx_support_tickets_status_priority
    ON support_tickets (status, priority);
