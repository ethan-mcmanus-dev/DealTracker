-- Analytics views for Power BI
-- These flatten the normalized tables into analysis-ready formats

-- VIEW 1: Current Deals (main dashboard)
CREATE OR REPLACE VIEW vw_current_deals AS
SELECT
    p.id AS product_id,
    p.name AS product_name,
    p.category,
    p.original_price,
    p.discount_price,
    p.discount_percent,
    p.quantity_available,
    p.expiry_date,
    p.image_url,
    p.first_seen,
    p.last_seen,
    s.id AS store_id,
    s.name AS store_name,
    s.address AS store_address,
    s.city,
    s.latitude,
    s.longitude,
    (p.original_price - p.discount_price) AS savings_amount,
    EXTRACT(DAY FROM (p.last_seen - p.first_seen)) AS deal_age_days
FROM product p
JOIN store s ON p.store_id = s.id
WHERE p.quantity_available > 0;

-- VIEW 2: Price Trends (time-series line charts)
CREATE OR REPLACE VIEW vw_price_trends AS
SELECT
    ph.id AS history_id,
    ph.recorded_at,
    ph.recorded_at::date AS recorded_date,
    ph.price,
    ph.quantity_available,
    p.id AS product_id,
    p.name AS product_name,
    p.category,
    p.original_price,
    p.discount_percent,
    s.name AS store_name,
    s.city,
    (p.original_price - ph.price) AS savings_at_time
FROM price_history ph
JOIN product p ON ph.product_id = p.id
JOIN store s ON p.store_id = s.id;

-- VIEW 3: Store Summary (store comparison bar charts)
CREATE OR REPLACE VIEW vw_store_summary AS
SELECT
    s.id AS store_id,
    s.name AS store_name,
    s.address,
    s.city,
    s.latitude,
    s.longitude,
    COUNT(p.id) AS total_deals,
    COUNT(p.id) FILTER (WHERE p.quantity_available > 0) AS active_deals,
    ROUND(AVG(p.discount_percent)) AS avg_discount_percent,
    ROUND(MAX(p.discount_percent)) AS best_discount_percent,
    ROUND(AVG(p.discount_price)::numeric, 2) AS avg_deal_price,
    ROUND(MIN(p.discount_price)::numeric, 2) AS cheapest_deal_price,
    ROUND(SUM(p.original_price - p.discount_price)::numeric, 2) AS total_potential_savings
FROM store s
LEFT JOIN product p ON p.store_id = s.id
GROUP BY s.id, s.name, s.address, s.city, s.latitude, s.longitude;

-- VIEW 4: Category Summary (pie charts, category comparison)
CREATE OR REPLACE VIEW vw_category_summary AS
SELECT
    p.category,
    COUNT(*) AS total_products,
    COUNT(*) FILTER (WHERE p.quantity_available > 0) AS in_stock,
    ROUND(AVG(p.discount_percent)) AS avg_discount_percent,
    ROUND(AVG(p.original_price)::numeric, 2) AS avg_original_price,
    ROUND(AVG(p.discount_price)::numeric, 2) AS avg_discount_price,
    ROUND(AVG(p.original_price - p.discount_price)::numeric, 2) AS avg_savings,
    COUNT(DISTINCT p.store_id) AS stores_with_category
FROM product p
GROUP BY p.category;

-- VIEW 5: Daily Snapshot (trend tracking over weeks/months)
CREATE OR REPLACE VIEW vw_daily_snapshot AS
SELECT
    ph.recorded_at::date AS snapshot_date,
    s.city,
    COUNT(DISTINCT p.id) AS products_seen,
    COUNT(DISTINCT p.store_id) AS stores_active,
    ROUND(AVG(ph.price)::numeric, 2) AS avg_price,
    ROUND(AVG(p.discount_percent)) AS avg_discount_percent,
    SUM(ph.quantity_available) AS total_units_available
FROM price_history ph
JOIN product p ON ph.product_id = p.id
JOIN store s ON p.store_id = s.id
GROUP BY ph.recorded_at::date, s.city;