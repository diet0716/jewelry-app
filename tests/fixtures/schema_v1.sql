-- 귀금속 거래관리 DB 스키마 v1
-- 단위: 금액 = 원(INTEGER), 금중량 = mg(INTEGER), 순도 = 1/10000(INTEGER)
-- 계산값(금 값, 제품 값, 합계, 남은 금액, 완불 여부)은 저장하지 않고 뷰에서 계산한다.
-- 화면에서 항목을 입력하면 그 항목만 즉시 저장된다(필드 단위 트랜잭션).

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS schema_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS customers (
    customer_id   INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_name TEXT    NOT NULL CHECK (length(trim(customer_name)) > 0),
    phone         TEXT    NOT NULL DEFAULT '',
    memo          TEXT    NOT NULL DEFAULT '',   -- 고객 비고(고객별 메모)
    created_at    TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','localtime')),
    updated_at    TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','localtime'))
);
CREATE INDEX IF NOT EXISTS ix_customers_name  ON customers(customer_name);
CREATE INDEX IF NOT EXISTS ix_customers_phone ON customers(phone);

CREATE TABLE IF NOT EXISTS orders (
    order_id           INTEGER PRIMARY KEY AUTOINCREMENT,
    order_no           TEXT    NOT NULL UNIQUE,              -- 화면 표시용 주문번호 예: 20261111-003
    customer_id        INTEGER NOT NULL REFERENCES customers(customer_id) ON DELETE RESTRICT,
    order_date         TEXT    NOT NULL CHECK (order_date GLOB '[0-9][0-9][0-9][0-9]-[0-1][0-9]-[0-3][0-9]'),
    completion_date    TEXT    CHECK (completion_date IS NULL OR completion_date GLOB '[0-9][0-9][0-9][0-9]-[0-1][0-9]-[0-3][0-9]'),
    gold_price_per_don INTEGER NOT NULL DEFAULT 0 CHECK (gold_price_per_don >= 0),  -- 순금(24K) 1돈 시세
    paid_amount        INTEGER NOT NULL DEFAULT 0 CHECK (paid_amount >= 0),
    order_note         TEXT    NOT NULL DEFAULT '',
    adjustment         INTEGER NOT NULL DEFAULT 0,           -- 주문서 최종 기타 값(+/−). 합계금액 = 제품 소계 + adjustment
    version            INTEGER NOT NULL DEFAULT 1,           -- 주문·품목이 바뀔 때마다 +1 (화면 갱신 감지용)
    created_at         TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','localtime')),
    updated_at         TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','localtime'))
);
CREATE INDEX IF NOT EXISTS ix_orders_date     ON orders(order_date);
CREATE INDEX IF NOT EXISTS ix_orders_customer ON orders(customer_id);

CREATE TABLE IF NOT EXISTS order_items (
    item_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id       INTEGER NOT NULL REFERENCES orders(order_id) ON DELETE CASCADE,
    line_no        INTEGER NOT NULL CHECK (line_no >= 1),
    item_type      TEXT    NOT NULL DEFAULT 'SALE' CHECK (item_type IN ('SALE','BUYBACK')),
    product_name   TEXT    NOT NULL DEFAULT '',
    purity_code    TEXT    NOT NULL CHECK (purity_code IN ('14K','18K','24K','24K_LUMP','24K_PRODUCT','24K_BAR','OTHER')),
    purity_e4      INTEGER NOT NULL CHECK (purity_e4 > 0 AND purity_e4 <= 15000), -- 적용 순도 스냅샷
    deduction      INTEGER NOT NULL DEFAULT 0 CHECK (deduction >= 0),     -- 해리: 제품 1개당 빼는 금액(원) 스냅샷
    gold_weight_mg INTEGER NOT NULL DEFAULT 0 CHECK (gold_weight_mg >= 0),
    color          TEXT    NOT NULL DEFAULT '',
    size           TEXT    NOT NULL DEFAULT '',
    gemstone       TEXT    NOT NULL DEFAULT '' CHECK (item_type = 'SALE' OR gemstone = ''),       -- 매입은 보석 없음
    gemstone_note  TEXT    NOT NULL DEFAULT '' CHECK (item_type = 'SALE' OR gemstone_note = ''),
    stone_price    INTEGER NOT NULL DEFAULT 0 CHECK (stone_price >= 0 AND (item_type = 'SALE' OR stone_price = 0)),
    labor_price    INTEGER NOT NULL DEFAULT 0 CHECK (labor_price >= 0 AND (item_type = 'SALE' OR labor_price = 0)), -- 매입은 공임 없음
    other_price    INTEGER NOT NULL DEFAULT 0,  -- 기타 값(+/−). 제품 값을 직접 고치면 차액이 여기에 자동 입력
    note           TEXT    NOT NULL DEFAULT '',
    created_at     TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','localtime')),
    updated_at     TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','localtime')),
    UNIQUE (order_id, line_no)
);
CREATE INDEX IF NOT EXISTS ix_items_order   ON order_items(order_id);
CREATE INDEX IF NOT EXISTS ix_items_product ON order_items(product_name);

-- 순도 기본값: (구분, 순도 종류)별 순도와 제품당 해리.
-- 사용자가 제품 행에서 순도·해리를 직접 고치면 최근값으로 갱신된다.
CREATE TABLE IF NOT EXISTS purity_presets (
    item_type      TEXT    NOT NULL CHECK (item_type IN ('SALE','BUYBACK')),
    purity_code    TEXT    NOT NULL,
    purity_e4      INTEGER NOT NULL CHECK (purity_e4 > 0 AND purity_e4 <= 15000),
    deduction      INTEGER NOT NULL DEFAULT 0 CHECK (deduction >= 0),
    updated_at     TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','localtime')),
    PRIMARY KEY (item_type, purity_code)
);
INSERT OR IGNORE INTO purity_presets (item_type, purity_code, purity_e4, deduction) VALUES
    ('SALE',    '14K',          6500,     0),
    ('SALE',    '18K',          8300,     0),
    ('SALE',    '24K',         10000,     0),
    ('SALE',    'OTHER',       10000,     0),
    ('BUYBACK', '14K',          5200,     0),
    ('BUYBACK', '18K',          6800,     0),
    ('BUYBACK', '24K_LUMP',    10000, 10000),
    ('BUYBACK', '24K_PRODUCT', 10000, 20000),
    ('BUYBACK', '24K_BAR',     10000,     0),
    ('BUYBACK', 'OTHER',       10000,     0);

CREATE TABLE IF NOT EXISTS change_logs (
    log_id         INTEGER PRIMARY KEY AUTOINCREMENT,
    entity_type    TEXT NOT NULL CHECK (entity_type IN ('customer','order','item','preset')),
    entity_id      INTEGER NOT NULL,
    action         TEXT NOT NULL CHECK (action IN ('insert','update','delete')),
    changed_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','localtime')),
    previous_value TEXT,   -- JSON
    new_value      TEXT    -- JSON
);
CREATE INDEX IF NOT EXISTS ix_logs_entity ON change_logs(entity_type, entity_id);

-- 품목별 계산 뷰
--   base_gold     = 반올림(시세 × mg × 순도e4 / 37,500,000)
--   gold_value    = max(base_gold − 해리, 0)
--   판매 product_value = gold_value + 보석 값 + 공임 + 기타 값
--   매입 product_value = gold_value + 기타 값              (매입은 보석·공임 없음)
--   warn_*        = 입력 도중의 미완성 상태 표시(0/1)
CREATE VIEW IF NOT EXISTS v_item_calc AS
SELECT p.*, (p.product_value < 0) AS warn_negative
FROM (SELECT b.*,
             max(b.base_gold - b.deduction, 0) AS gold_value,
             max(b.base_gold - b.deduction, 0) + b.other_price
               + CASE WHEN b.item_type = 'SALE' THEN b.stone_price + b.labor_price ELSE 0 END AS product_value,
             (b.gold_weight_mg > 0 AND b.gold_price_per_don = 0) AS warn_no_gold_price,
             (b.deduction > b.base_gold) AS warn_deduction
      FROM (SELECT i.*, o.gold_price_per_don,
                   (2 * o.gold_price_per_don * i.gold_weight_mg * i.purity_e4 + 37500000) / 75000000 AS base_gold
            FROM order_items i JOIN orders o ON o.order_id = i.order_id) b) p;

-- 주문별 합계 뷰
--   subtotal  = 판매 합계 − 매입 합계
--   total     = subtotal + 주문서 최종 기타 값(adjustment)   ← 합계금액
--   remaining = total − 입금
CREATE VIEW IF NOT EXISTS v_order_totals AS
SELECT s.*,
       s.subtotal + s.adjustment AS total,
       s.subtotal + s.adjustment - s.paid_amount AS remaining
FROM (SELECT o.order_id,
             COALESCE(SUM(CASE WHEN c.item_type='SALE'    THEN c.gold_weight_mg END), 0) AS sale_weight_mg,
             COALESCE(SUM(CASE WHEN c.item_type='BUYBACK' THEN c.gold_weight_mg END), 0) AS buyback_weight_mg,
             COALESCE(SUM(CASE WHEN c.item_type='SALE'    THEN c.product_value END), 0)  AS sale_total,
             COALESCE(SUM(CASE WHEN c.item_type='BUYBACK' THEN c.product_value END), 0)  AS buyback_total,
             COALESCE(SUM(CASE WHEN c.item_type='SALE' THEN c.product_value ELSE -c.product_value END), 0) AS subtotal,
             o.adjustment,
             o.paid_amount,
             COUNT(c.item_id) AS item_count,
             COALESCE(SUM(c.warn_no_gold_price OR c.warn_deduction OR c.warn_negative), 0) AS warning_count
      FROM orders o LEFT JOIN v_item_calc c ON c.order_id = o.order_id
      GROUP BY o.order_id) s;
