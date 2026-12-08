-- Analytical views over the PulseCart warehouse.
-- Month bounds use UTC explicitly. Recognized orders are paid, shipped, or delivered.
-- None of these definitions call NOW() or depend on the session TimeZone.

CREATE OR REPLACE VIEW vw_monthly_kpis AS
WITH events AS (
    SELECT signup_date AS ts FROM customers
    UNION ALL
    SELECT order_date FROM orders
    UNION ALL
    SELECT started_at FROM subscriptions
    UNION ALL
    SELECT canceled_at FROM subscriptions WHERE canceled_at IS NOT NULL
    UNION ALL
    SELECT opened_at FROM support_tickets
),
bounds AS (
    SELECT
        DATE_TRUNC('month', MIN(ts) AT TIME ZONE 'UTC')::DATE AS min_month,
        DATE_TRUNC('month', MAX(ts) AT TIME ZONE 'UTC')::DATE AS max_month
    FROM events
),
-- Contiguous month spine from the earliest observed UTC month through the latest.
months AS (
    SELECT gs::DATE AS month_start
    FROM bounds
    JOIN LATERAL GENERATE_SERIES(
        bounds.min_month::TIMESTAMP,
        bounds.max_month::TIMESTAMP,
        INTERVAL '1 month'
    ) AS gs ON bounds.min_month IS NOT NULL
),
month_bounds AS (
    SELECT
        month_start,
        month_start::TIMESTAMP AT TIME ZONE 'UTC' AS month_start_ts,
        (month_start + INTERVAL '1 month')::TIMESTAMP AT TIME ZONE 'UTC' AS month_end_ts
    FROM months
),
signups AS (
    SELECT
        mb.month_start,
        COUNT(c.customer_id)::BIGINT AS new_customers
    FROM month_bounds mb
    LEFT JOIN customers c
        ON c.signup_date >= mb.month_start_ts
       AND c.signup_date < mb.month_end_ts
    GROUP BY mb.month_start
),
-- Active at month-end: started before the next month, not yet canceled, and not paused.
active_end AS (
    SELECT
        mb.month_start,
        COUNT(s.subscription_id)::BIGINT AS active_subscribers,
        COALESCE(SUM(s.monthly_price), 0)::NUMERIC(12, 2) AS mrr
    FROM month_bounds mb
    LEFT JOIN subscriptions s
        ON s.started_at < mb.month_end_ts
       AND (s.canceled_at IS NULL OR s.canceled_at >= mb.month_end_ts)
       AND s.status <> 'paused'
    GROUP BY mb.month_start
),
-- Denominator for churn: subscriptions already active as the month opened.
active_start AS (
    SELECT
        mb.month_start,
        COUNT(s.subscription_id)::BIGINT AS start_active
    FROM month_bounds mb
    LEFT JOIN subscriptions s
        ON s.started_at < mb.month_start_ts
       AND (s.canceled_at IS NULL OR s.canceled_at >= mb.month_start_ts)
       AND s.status <> 'paused'
    GROUP BY mb.month_start
),
churned AS (
    SELECT
        mb.month_start,
        COUNT(s.subscription_id)::BIGINT AS churned_subscribers
    FROM month_bounds mb
    LEFT JOIN subscriptions s
        ON s.status = 'canceled'
       AND s.canceled_at >= mb.month_start_ts
       AND s.canceled_at < mb.month_end_ts
    GROUP BY mb.month_start
),
recognized_orders AS (
    SELECT
        mb.month_start,
        COUNT(o.order_id)::BIGINT AS order_count,
        COALESCE(SUM(o.total_amount), 0)::NUMERIC(12, 2) AS order_revenue
    FROM month_bounds mb
    LEFT JOIN orders o
        ON o.status IN ('paid', 'shipped', 'delivered')
       AND o.order_date >= mb.month_start_ts
       AND o.order_date < mb.month_end_ts
    GROUP BY mb.month_start
),
ticket_stats AS (
    SELECT
        mb.month_start,
        COUNT(t.ticket_id)::BIGINT AS support_ticket_count,
        ROUND(AVG(t.csat_score)::NUMERIC, 2)::NUMERIC(4, 2) AS avg_csat
    FROM month_bounds mb
    LEFT JOIN support_tickets t
        ON t.opened_at >= mb.month_start_ts
       AND t.opened_at < mb.month_end_ts
    GROUP BY mb.month_start
),
joined AS (
    SELECT
        mb.month_start,
        su.new_customers,
        ae.active_subscribers,
        ae.mrr,
        ch.churned_subscribers,
        ROUND(
            ch.churned_subscribers::NUMERIC / NULLIF(ast.start_active, 0),
            4
        )::NUMERIC(6, 4) AS monthly_churn_rate,
        ro.order_count,
        ro.order_revenue,
        (ro.order_revenue + ae.mrr)::NUMERIC(12, 2) AS total_revenue,
        ROUND(ro.order_revenue / NULLIF(ro.order_count, 0), 2)::NUMERIC(10, 2) AS aov,
        tk.support_ticket_count,
        tk.avg_csat
    FROM month_bounds mb
    JOIN signups su ON su.month_start = mb.month_start
    JOIN active_end ae ON ae.month_start = mb.month_start
    JOIN active_start ast ON ast.month_start = mb.month_start
    JOIN churned ch ON ch.month_start = mb.month_start
    JOIN recognized_orders ro ON ro.month_start = mb.month_start
    JOIN ticket_stats tk ON tk.month_start = mb.month_start
)
SELECT
    month_start,
    new_customers,
    active_subscribers,
    mrr,
    churned_subscribers,
    monthly_churn_rate,
    order_count,
    order_revenue,
    total_revenue,
    aov,
    ROUND(
        100.0 * (total_revenue - LAG(total_revenue) OVER (ORDER BY month_start))
        / NULLIF(LAG(total_revenue) OVER (ORDER BY month_start), 0),
        2
    )::NUMERIC(8, 2) AS mom_revenue_growth_pct,
    ROUND(
        AVG(total_revenue) OVER (
            ORDER BY month_start
            ROWS BETWEEN 2 PRECEDING AND CURRENT ROW
        ),
        2
    )::NUMERIC(12, 2) AS rolling_3m_revenue,
    support_ticket_count,
    avg_csat
FROM joined;

CREATE OR REPLACE VIEW vw_cohort_retention AS
WITH events AS (
    SELECT signup_date AS ts FROM customers
    UNION ALL
    SELECT order_date FROM orders
    UNION ALL
    SELECT started_at FROM subscriptions
    UNION ALL
    SELECT canceled_at FROM subscriptions WHERE canceled_at IS NOT NULL
    UNION ALL
    SELECT opened_at FROM support_tickets
),
bounds AS (
    SELECT
        DATE_TRUNC('month', MIN(ts) AT TIME ZONE 'UTC')::DATE AS min_month,
        DATE_TRUNC('month', MAX(ts) AT TIME ZONE 'UTC')::DATE AS max_month
    FROM events
),
customer_cohort AS (
    SELECT
        customer_id,
        DATE_TRUNC('month', signup_date AT TIME ZONE 'UTC')::DATE AS cohort_month
    FROM customers
),
cohorts AS (
    SELECT cohort_month, COUNT(*)::BIGINT AS cohort_size
    FROM customer_cohort
    GROUP BY cohort_month
),
-- One row per cohort month and each later month that exists in the dataset.
grid AS (
    SELECT
        c.cohort_month,
        c.cohort_size,
        gs.months_since_signup::INTEGER AS months_since_signup,
        -- Month bounds are dates converted to UTC. Adding an interval to
        -- activity_start would follow the session TimeZone.
        (
            (c.cohort_month + make_interval(months => gs.months_since_signup))::DATE
        )::TIMESTAMP AT TIME ZONE 'UTC' AS activity_start,
        (
            (
                (c.cohort_month + make_interval(months => gs.months_since_signup))::DATE
                + INTERVAL '1 month'
            )::TIMESTAMP AT TIME ZONE 'UTC'
        ) AS activity_end
    FROM cohorts c
    CROSS JOIN bounds b
    JOIN LATERAL GENERATE_SERIES(
        0,
        (
            (EXTRACT(YEAR FROM b.max_month)::INT - EXTRACT(YEAR FROM c.cohort_month)::INT) * 12
            + (EXTRACT(MONTH FROM b.max_month)::INT - EXTRACT(MONTH FROM c.cohort_month)::INT)
        )
    ) AS gs(months_since_signup)
        ON b.max_month IS NOT NULL
       AND c.cohort_month <= b.max_month
),
-- Recognized revenue from the cohort during the relative activity month.
revenue AS (
    SELECT
        cc.cohort_month,
        (
            (
                EXTRACT(YEAR FROM DATE_TRUNC('month', o.order_date AT TIME ZONE 'UTC'))::INT
                - EXTRACT(YEAR FROM cc.cohort_month)::INT
            ) * 12
            + (
                EXTRACT(MONTH FROM DATE_TRUNC('month', o.order_date AT TIME ZONE 'UTC'))::INT
                - EXTRACT(MONTH FROM cc.cohort_month)::INT
            )
        ) AS months_since_signup,
        COALESCE(SUM(o.total_amount), 0)::NUMERIC(12, 2) AS cohort_revenue
    FROM orders o
    JOIN customer_cohort cc ON cc.customer_id = o.customer_id
    WHERE o.status IN ('paid', 'shipped', 'delivered')
    GROUP BY 1, 2
),
retained AS (
    SELECT
        g.cohort_month,
        g.months_since_signup,
        CASE
            -- Month 0 is the signup month: the whole cohort is active by definition.
            WHEN g.months_since_signup = 0 THEN g.cohort_size
            ELSE (
                SELECT COUNT(*)::BIGINT
                FROM customer_cohort cc
                WHERE cc.cohort_month = g.cohort_month
                  AND (
                      EXISTS (
                          SELECT 1
                          FROM orders o
                          WHERE o.customer_id = cc.customer_id
                            AND o.status IN ('paid', 'shipped', 'delivered')
                            AND o.order_date >= g.activity_start
                            AND o.order_date < g.activity_end
                      )
                      OR EXISTS (
                          SELECT 1
                          FROM subscriptions s
                          WHERE s.customer_id = cc.customer_id
                            AND s.status <> 'paused'
                            AND s.started_at < g.activity_end
                            AND (s.canceled_at IS NULL OR s.canceled_at >= g.activity_start)
                      )
                  )
            )
        END AS active_customers
    FROM grid g
)
SELECT
    g.cohort_month,
    g.cohort_size,
    g.months_since_signup,
    r.active_customers,
    ROUND(
        100.0 * r.active_customers / NULLIF(g.cohort_size, 0),
        2
    )::NUMERIC(5, 2) AS retention_rate_pct,
    COALESCE(rev.cohort_revenue, 0)::NUMERIC(12, 2) AS cohort_revenue
FROM grid g
JOIN retained r
    ON r.cohort_month = g.cohort_month
   AND r.months_since_signup = g.months_since_signup
LEFT JOIN revenue rev
    ON rev.cohort_month = g.cohort_month
   AND rev.months_since_signup = g.months_since_signup;

CREATE OR REPLACE VIEW vw_customer_rfm AS
WITH as_of AS (
    -- Fixed reference: latest observed order or signup, never NOW().
    SELECT GREATEST(
        COALESCE(
            (SELECT MAX(order_date) FROM orders),
            TIMESTAMPTZ '2025-12-31 23:59:59+00'
        ),
        COALESCE(
            (SELECT MAX(signup_date) FROM customers),
            TIMESTAMPTZ '2025-12-31 23:59:59+00'
        )
    ) AS as_of_date
),
recognized AS (
    SELECT
        customer_id,
        MAX(order_date) AS last_order_date,
        COUNT(*)::BIGINT AS frequency,
        COALESCE(SUM(total_amount), 0)::NUMERIC(12, 2) AS monetary
    FROM orders
    WHERE status IN ('paid', 'shipped', 'delivered')
    GROUP BY customer_id
),
base AS (
    SELECT
        c.customer_id,
        c.email,
        c.full_name,
        c.country_code,
        c.acquisition_channel,
        c.signup_date,
        r.last_order_date,
        CASE
            WHEN COALESCE(r.frequency, 0) = 0 THEN NULL
            ELSE EXTRACT(DAY FROM (a.as_of_date - r.last_order_date))::INT
        END AS recency_days,
        COALESCE(r.frequency, 0)::BIGINT AS frequency,
        COALESCE(r.monetary, 0)::NUMERIC(12, 2) AS monetary
    FROM customers c
    CROSS JOIN as_of a
    LEFT JOIN recognized r ON r.customer_id = c.customer_id
),
scored AS (
    SELECT
        b.customer_id,
        b.email,
        b.full_name,
        b.country_code,
        b.acquisition_channel,
        b.signup_date,
        b.last_order_date,
        b.recency_days,
        b.frequency,
        b.monetary,
        CASE
            WHEN b.frequency = 0 THEN 1
            -- Smaller recency (more recent) sorts last and receives the higher score.
            ELSE NTILE(5) OVER (
                PARTITION BY (b.frequency = 0)
                ORDER BY b.recency_days DESC, b.customer_id ASC
            )
        END AS r_score,
        CASE
            WHEN b.frequency = 0 THEN 1
            ELSE NTILE(5) OVER (
                PARTITION BY (b.frequency = 0)
                ORDER BY b.frequency ASC, b.monetary ASC, b.customer_id ASC
            )
        END AS f_score,
        CASE
            WHEN b.frequency = 0 THEN 1
            ELSE NTILE(5) OVER (
                PARTITION BY (b.frequency = 0)
                ORDER BY b.monetary ASC, b.frequency ASC, b.customer_id ASC
            )
        END AS m_score
    FROM base b
)
SELECT
    customer_id,
    email,
    full_name,
    country_code,
    acquisition_channel,
    signup_date,
    last_order_date,
    recency_days,
    frequency,
    monetary,
    r_score,
    f_score,
    m_score,
    (r_score + f_score + m_score)::INT AS rfm_score,
    CASE
        WHEN frequency = 0 THEN 'No Orders'
        WHEN r_score >= 4 AND f_score >= 4 AND m_score >= 4 THEN 'Champions'
        WHEN f_score >= 4 AND r_score >= 3 THEN 'Loyal'
        WHEN r_score >= 4 AND f_score IN (2, 3) THEN 'Potential Loyalist'
        WHEN r_score >= 4 AND f_score = 1 THEN 'New Customers'
        WHEN r_score <= 2 AND (f_score >= 3 OR m_score >= 3) THEN 'At Risk'
        WHEN r_score <= 2 AND f_score <= 2 THEN 'Hibernating'
        ELSE 'Needs Attention'
    END::VARCHAR(30) AS rfm_segment
FROM scored;
