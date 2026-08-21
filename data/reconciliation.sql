-- These queries are the independent baseline for Cube result reconciliation.
SELECT
    SUM(pay_amount - refund_amount) AS net_revenue,
    COUNT(DISTINCT order_id) AS order_count,
    SUM(pay_amount - refund_amount) / NULLIF(COUNT(DISTINCT order_id), 0) AS average_order_value
FROM analytics.sales_wide
WHERE order_status = 'completed'
  AND order_date BETWEEN '2026-07-01' AND '2026-07-31';

SELECT
    region,
    SUM(pay_amount - refund_amount) AS net_revenue,
    COUNT(DISTINCT order_id) AS order_count
FROM analytics.sales_wide
WHERE order_status = 'completed'
  AND order_date BETWEEN '2026-07-01' AND '2026-07-31'
GROUP BY region
ORDER BY net_revenue DESC;
