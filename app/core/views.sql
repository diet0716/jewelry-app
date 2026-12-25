-- 계산 뷰. 프로그램을 열 때마다 지우고 새로 만든다(계산 규칙이 바뀌어도 데이터는 그대로).
DROP VIEW IF EXISTS v_order_totals;
DROP VIEW IF EXISTS v_item_calc;

-- 품목별 계산
--   unit_price    = max(순금 시세 + 1돈당 조정, 0)
--   base_gold     = 반올림(unit_price × mg × 순도e4 / 37,500,000)
--   gold_value    = max(base_gold − 해리, 0)
--   판매 product_value = gold_value + 보석 값 + 공임 + 기타 값
--   매입 product_value = gold_value + 기타 값              (매입은 보석·공임 없음)
--   warn_*        = 입력 도중의 미완성 상태 표시(0/1)
CREATE VIEW v_item_calc AS
SELECT p.*, (p.product_value < 0) AS warn_negative
FROM (SELECT b.*,
             max(b.base_gold - b.deduction, 0) AS gold_value,
             max(b.base_gold - b.deduction, 0) + b.other_price
               + CASE WHEN b.item_type = 'SALE' THEN b.stone_price + b.labor_price ELSE 0 END AS product_value,
             (b.gold_weight_mg > 0 AND b.gold_price_per_don = 0) AS warn_no_gold_price,
             (b.gold_weight_mg > 0 AND b.gold_price_per_don > 0
                AND b.gold_price_per_don + b.don_adjust < 0) AS warn_unit_price,
             (b.deduction > b.base_gold) AS warn_deduction
      FROM (SELECT i.*, o.gold_price_per_don,
                   max(o.gold_price_per_don + i.don_adjust, 0) AS unit_price,
                   (2 * max(o.gold_price_per_don + i.don_adjust, 0) * i.gold_weight_mg * i.purity_e4 + 37500000)
                     / 75000000 AS base_gold
            FROM order_items i JOIN orders o ON o.order_id = i.order_id) b) p;

-- 주문별 합계
--   subtotal  = 판매 합계 − 매입 합계
--   total     = subtotal + 주문서 최종 기타 값(adjustment)   ← 합계금액
--   remaining = total − 입금
CREATE VIEW v_order_totals AS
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
             COALESCE(SUM(c.warn_no_gold_price OR c.warn_unit_price OR c.warn_deduction OR c.warn_negative), 0)
               AS warning_count
      FROM orders o LEFT JOIN v_item_calc c ON c.order_id = o.order_id
      GROUP BY o.order_id) s;
