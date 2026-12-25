"""금액 자동 계산 규칙 (단일 기준 구현).

모든 금액은 원 단위 정수, 금중량은 mg 정수, 순도는 1/10000 단위 정수로 다룬다.
부동소수점을 쓰지 않으므로 화면·DB·엑셀 내보내기 어디서 계산해도 결과가 같다.

    적용 시세   = 순금시세 + 1돈당 조정(제품별 +/−)          (0 미만이면 0, '확인 필요' 표시)
    기본 금 값 = 반올림(적용 시세 × 금중량(g) ÷ 3.75 × 순도)
              = round(price × weight_mg × purity_e4 ÷ (3750 × 10000))
    금 값     = 기본 금 값 − 해리(제품당)       (0 미만이면 0, '확인 필요' 표시)
    판매 제품 값 = 금 값 + 보석 값 + 공임 + 기타 값
    매입 제품 값 = 금 값 + 기타 값                (매입은 보석·공임 없음)
    제품 소계   = 판매 제품 값 합 − 매입 제품 값 합
    합계금액   = 제품 소계 + 주문서 최종 기타 값
    기타 값(제품·주문서)은 +/− 모두 가능. 사용자가 제품 값이나 합계금액을 직접 고치면
    목표 금액이 되도록 차액을 기타 값에 자동으로 넣는다(other_for_target, adjustment_for_target).

입력 즉시 저장 방식이므로 입력 도중의 미완성 상태(예: 해리만 들어가고 중량은 아직 0)도
저장될 수 있다. 이런 상태는 오류로 막지 않고 '확인 필요' 경고로 표시한다.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

DON_MG = 3750            # 1돈 = 3.75g = 3750mg
PURITY_SCALE = 10000     # 0.585 -> 5850
GOLD_DIVISOR = DON_MG * PURITY_SCALE

SALE = "SALE"            # 판매 제품
BUYBACK = "BUYBACK"      # 매입(고객이 가져온 금)
TYPE_LABELS = {SALE: "판매", BUYBACK: "매입"}

# 구분별로 고를 수 있는 순도 종류와 화면 표시 이름
PURITY_LABELS = {
    "14K": "14K", "18K": "18K", "24K": "순금(24K)",
    "24K_LUMP": "순금 덩어리", "24K_PRODUCT": "순금 제품", "24K_BAR": "골드바",
    "OTHER": "기타",
}
PURITY_CHOICES = {
    SALE: ("14K", "18K", "24K", "OTHER"),
    BUYBACK: ("14K", "18K", "24K_LUMP", "24K_PRODUCT", "24K_BAR", "OTHER"),
}
PURITY_CODES = tuple(PURITY_LABELS)

# 경고 문구
W_NO_GOLD_PRICE = "금중량이 있는데 금 시세가 0입니다"
W_DEDUCTION = "해리가 금 값보다 큽니다"
W_NEGATIVE = "제품 값이 0보다 작습니다"
W_UNIT_PRICE = "시세 + 1돈당 조정이 0보다 작습니다"


def round_half_up_div(numerator: int, denominator: int) -> int:
    """음이 아닌 정수 나눗셈을 원 단위 반올림(0.5 올림)한다."""
    if numerator < 0 or denominator <= 0:
        raise ValueError("음수 금액/중량은 허용되지 않습니다.")
    return (2 * numerator + denominator) // (2 * denominator)


def base_gold_value(gold_price_per_don: int, weight_mg: int, purity_e4: int) -> int:
    return round_half_up_div(gold_price_per_don * weight_mg * purity_e4, GOLD_DIVISOR)


def gold_value(gold_price_per_don: int, weight_mg: int, purity_e4: int, deduction: int = 0,
               don_adjust: int = 0) -> int:
    return max(base_gold_value(max(gold_price_per_don + don_adjust, 0), weight_mg, purity_e4) - deduction, 0)


@dataclass(frozen=True)
class ItemCalc:
    item_type: str
    weight_mg: int
    gold: int
    product: int
    warnings: tuple[str, ...] = ()


def calc_item(item_type: str, gold_price_per_don: int, weight_mg: int, purity_e4: int,
              stone: int, other: int, labor: int, deduction: int = 0, don_adjust: int = 0) -> ItemCalc:
    if item_type == BUYBACK:
        labor = stone = 0
    base = base_gold_value(max(gold_price_per_don + don_adjust, 0), weight_mg, purity_e4)
    gold = max(base - deduction, 0)
    product = gold + stone + other + labor
    w = []
    if weight_mg > 0 and gold_price_per_don == 0:
        w.append(W_NO_GOLD_PRICE)
    elif weight_mg > 0 and gold_price_per_don + don_adjust < 0:
        w.append(W_UNIT_PRICE)
    if deduction > base:
        w.append(W_DEDUCTION)
    if product < 0:
        w.append(W_NEGATIVE)
    return ItemCalc(item_type, weight_mg, gold, product, tuple(w))


@dataclass(frozen=True)
class OrderTotals:
    sale_weight_mg: int
    buyback_weight_mg: int
    sale_total: int
    buyback_total: int
    subtotal: int       # 제품 소계 = 판매 합계 − 매입 합계
    adjustment: int     # 주문서 최종 기타 값
    total: int          # 합계금액 = 제품 소계 + 주문서 최종 기타 값
    paid: int
    remaining: int      # 남은 금액 = 합계금액 − 입금
    status: str         # 미완불 / 완불 / 초과입금
    warning_count: int = 0


def status_of(remaining: int) -> str:
    return "완불" if remaining == 0 else ("미완불" if remaining > 0 else "초과입금")


def calc_order(items: list[ItemCalc], paid: int, adjustment: int = 0) -> OrderTotals:
    sale = [i for i in items if i.item_type == SALE]
    buy = [i for i in items if i.item_type == BUYBACK]
    sale_total = sum(i.product for i in sale)
    buy_total = sum(i.product for i in buy)
    subtotal = sale_total - buy_total
    total = subtotal + adjustment
    remaining = total - paid
    return OrderTotals(sum(i.weight_mg for i in sale), sum(i.weight_mg for i in buy),
                       sale_total, buy_total, subtotal, adjustment, total, paid, remaining, status_of(remaining),
                       sum(1 for i in items if i.warnings))


def full_paid_change(paid: int, before: int | None, total: int, on: bool) -> tuple[int, int | None]:
    """완불 체크/해제. (새 입금 금액, 완불 전 입금 금액 기록)을 돌려준다.
    체크: 입금 = 합계금액, 그 전 입금 금액을 기록(이미 기록이 있으면 처음 기록 유지).
    해제: 기록해 둔 입금 금액으로 되돌리고 기록을 지운다."""
    if on:
        if total < 0:
            raise ValueError("매입 금액이 더 커서 고객에게 돌려줄 돈이 있는 주문입니다. 완불로 바꿀 수 없습니다.")
        return total, (paid if before is None else before)
    if before is None:
        raise ValueError("완불 전 입금 금액 기록이 없습니다(입금 금액을 직접 입력해 완불된 주문). "
                         "입금 금액을 직접 고쳐 주세요.")
    return before, None


def other_for_target(target_product_value: int, current_product_value: int, current_other: int) -> int:
    """제품 값을 target으로 만들기 위한 기타 값. 예: 계산 200,000 → 190,000으로 수정 = 기타 값 −10,000."""
    return current_other + (target_product_value - current_product_value)


def adjustment_for_target(target_total: int, subtotal: int) -> int:
    """합계금액을 target으로 만들기 위한 주문서 최종 기타 값."""
    return target_total - subtotal


# ---- 입력 문자열 변환 (화면 공용) ----

def _to_decimal(text, label: str) -> Decimal:
    try:
        return Decimal(str(text).strip())
    except (InvalidOperation, ValueError):
        raise ValueError(f"{label} 값이 숫자가 아닙니다: {text!r}") from None


def parse_weight_g(text) -> int:
    """'3.75' -> 3750 (mg). 빈 값은 0. 소수 셋째 자리까지 허용."""
    if text is None or str(text).strip() == "":
        return 0
    mg = _to_decimal(text, "금중량") * 1000
    if mg != mg.to_integral_value():
        raise ValueError("금중량은 소수 셋째 자리(0.001g)까지 입력할 수 있습니다.")
    if mg < 0:
        raise ValueError("금중량은 0 이상이어야 합니다.")
    return int(mg)


def parse_weight_don(text) -> int:
    """'1' -> 3750 (mg). 돈 단위 입력, 소수 셋째 자리까지. 1돈 = 3.75g, 0.001g 단위로 반올림해 저장."""
    if text is None or str(text).strip() == "":
        return 0
    don = _to_decimal(text, "금중량(돈)")
    if don != don.quantize(Decimal("0.001")):
        raise ValueError("금중량(돈)은 소수 셋째 자리(0.001돈)까지 입력할 수 있습니다.")
    if don < 0:
        raise ValueError("금중량은 0 이상이어야 합니다.")
    return int((don * DON_MG).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def parse_purity(text) -> int:
    """'0.585' -> 5850. 0 초과 1.5 이하, 소수 넷째 자리까지."""
    e4 = _to_decimal(text, "순도") * PURITY_SCALE
    if e4 != e4.to_integral_value():
        raise ValueError("순도는 소수 넷째 자리까지 입력할 수 있습니다.")
    if not (0 < e4 <= 15000):
        raise ValueError("순도는 0보다 크고 1.5 이하여야 합니다.")
    return int(e4)


def parse_won(text, allow_negative: bool = False) -> int:
    """'1,234,000' -> 1234000. 빈 값은 0. allow_negative=True면 '-50,000'도 허용."""
    if text is None or str(text).strip() == "":
        return 0
    d = _to_decimal(str(text).replace(",", "").replace("원", "").replace("₩", ""), "금액")
    if d != d.to_integral_value():
        raise ValueError("금액은 원 단위 정수로 입력해야 합니다.")
    if d < 0 and not allow_negative:
        raise ValueError("금액은 0 이상이어야 합니다.")
    return int(d)


def fmt_weight(mg: int) -> str:
    """g, 소수 셋째 자리까지 항상 표시: 3750 -> '3.750'"""
    return f"{Decimal(mg) / 1000:.3f}"


def fmt_don(mg: int) -> str:
    """돈, 소수 셋째 자리(반올림)까지 항상 표시: 3750 -> '1.000', 4628 -> '1.234'"""
    return str((Decimal(mg) / DON_MG).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP))


def fmt_purity(e4: int) -> str:
    return f"{Decimal(e4) / PURITY_SCALE:.4f}".rstrip("0").rstrip(".")


def fmt_won(v: int) -> str:
    return f"{v:,}"
