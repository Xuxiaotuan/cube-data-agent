CREATE SCHEMA IF NOT EXISTS analytics;

CREATE TABLE IF NOT EXISTS analytics.sales_wide (
    order_id TEXT PRIMARY KEY,
    order_date DATE NOT NULL,
    order_status TEXT NOT NULL CHECK (order_status IN ('completed', 'cancelled', 'pending')),
    pay_amount NUMERIC(14, 2) NOT NULL,
    refund_amount NUMERIC(14, 2) NOT NULL DEFAULT 0,
    region TEXT NOT NULL,
    channel TEXT NOT NULL,
    product_category TEXT NOT NULL,
    product_name TEXT NOT NULL,
    customer_id TEXT NOT NULL
);

INSERT INTO analytics.sales_wide (
    order_id, order_date, order_status, pay_amount, refund_amount,
    region, channel, product_category, product_name, customer_id
)
SELECT
    format('ORD-%s-%s-%s-%s-%s', d.order_date, r.region_code, c.channel_code, p.category_code, n),
    d.order_date,
    CASE WHEN n % 17 = 0 THEN 'cancelled'
         WHEN n % 19 = 0 THEN 'pending'
         ELSE 'completed' END,
    (100 + ((EXTRACT(DOY FROM d.order_date)::int * 13 + r.region_idx * 17
             + c.channel_idx * 7 + p.category_idx * 29 + n * 11) % 900))::numeric(14, 2),
    CASE WHEN n % 13 = 0 THEN
         (100 + ((EXTRACT(DOY FROM d.order_date)::int * 13 + r.region_idx * 17
             + c.channel_idx * 7 + p.category_idx * 29 + n * 11) % 900)) * 0.10
         ELSE 0 END,
    r.region_name,
    c.channel_name,
    p.category_name,
    p.product_name,
    format('CUS-%s', ((EXTRACT(DOY FROM d.order_date)::int * 31 + n * 7) % 500))
FROM generate_series('2026-01-01'::date, '2026-08-31'::date, '1 day') AS d(order_date)
CROSS JOIN (VALUES
    (1, '华南', 'CN', 1), (2, '华东', 'CE', 2),
    (3, '华北', 'NB', 3), (4, '西部', 'CW', 4)
) AS r(region_idx, region_name, region_code, region_order)
CROSS JOIN (VALUES
    (1, '线上', 'ON'), (2, '门店', 'ST')
) AS c(channel_idx, channel_name, channel_code)
CROSS JOIN (VALUES
    (1, '服饰', '服饰', '服饰-A'), (2, '家居', '家居', '家居-A')
) AS p(category_idx, category_name, category_code, product_name)
CROSS JOIN generate_series(1, 2) AS numbers(n)
ON CONFLICT (order_id) DO NOTHING;

CREATE INDEX IF NOT EXISTS idx_sales_wide_order_date ON analytics.sales_wide(order_date);
CREATE INDEX IF NOT EXISTS idx_sales_wide_region ON analytics.sales_wide(region);
CREATE INDEX IF NOT EXISTS idx_sales_wide_status ON analytics.sales_wide(order_status);

CREATE TABLE IF NOT EXISTS analytics.inventory_wide (
    snapshot_date DATE NOT NULL,
    region TEXT NOT NULL,
    product_category TEXT NOT NULL,
    product_name TEXT NOT NULL,
    stock_on_hand INTEGER NOT NULL,
    stock_reserved INTEGER NOT NULL,
    reorder_point INTEGER NOT NULL,
    PRIMARY KEY (snapshot_date, region, product_category, product_name)
);

INSERT INTO analytics.inventory_wide (
    snapshot_date, region, product_category, product_name,
    stock_on_hand, stock_reserved, reorder_point
)
SELECT
    d.snapshot_date,
    r.region_name,
    p.category_name,
    p.product_name,
    100 + ((EXTRACT(DOY FROM d.snapshot_date)::int * 3 + r.region_idx * 11 + p.category_idx * 17) % 250),
    10 + ((EXTRACT(DOY FROM d.snapshot_date)::int + r.region_idx * 5 + p.category_idx * 7) % 40),
    80 + p.category_idx * 20
FROM generate_series('2026-01-01'::date, '2026-08-31'::date, '1 day') AS d(snapshot_date)
CROSS JOIN (VALUES
    (1, '华南'), (2, '华东'), (3, '华北'), (4, '西部')
) AS r(region_idx, region_name)
CROSS JOIN (VALUES
    (1, '服饰', '服饰-A'), (2, '家居', '家居-A')
) AS p(category_idx, category_name, product_name)
ON CONFLICT (snapshot_date, region, product_category, product_name) DO NOTHING;

CREATE INDEX IF NOT EXISTS idx_inventory_snapshot ON analytics.inventory_wide(snapshot_date);
