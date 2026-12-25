"""제품별 보석 세부 목록 규칙 (영수증·거래 목록 공용).

보석 한 줄 = 보석명, 가격(1개당, 빈칸 가능), 수량(빈칸 가능), 합산
- 가격이나 수량을 고치면: 합산 = 가격 × 수량 (수량 빈칸 = 0으로 계산, 가격이 빈칸이면 합산은 그대로)
  · 가격이 빈칸인데 수량을 넣으면: 가격 = 합산 ÷ 수량 (합산이 있을 때)
- 합산을 직접 고치면: 가격 = 합산 ÷ 수량 (원 단위 반올림). 수량이 0이거나 빈칸이면 가격은 빈칸.
- 제품의 보석 값 = 그 제품 보석들의 합산 합계(자동).
- 제품의 보석 값을 직접 고치면 합산을 고친 것과 같이 처리:
  보석이 없으면 '보석' 한 줄을 만들고, 1개면 그 보석의 합산을 고친다. 2개 이상이면 어느 보석을 고칠지 알 수 없으므로
  세부 목록에서 고치도록 안내한다.
- 매입에는 보석이 없다.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

STONE_FIELDS = ("stone_name", "unit_price", "quantity", "total")


@dataclass
class DraftStone:
    stone_id: int | None = None
    stone_name: str = ""
    unit_price: int | None = None     # 1개당 가격(빈칸 = None)
    quantity: int | None = None       # 수량(빈칸 = None)
    total: int = 0                    # 합산

    def as_dict(self) -> dict:
        return {"stone_name": self.stone_name, "unit_price": self.unit_price, "quantity": self.quantity,
                "total": self.total}


def _opt_int(v, label: str):
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, int):
        raise ValueError(f"{label} 값이 정수가 아닙니다: {v!r}")
    if v < 0:
        raise ValueError(f"{label}은(는) 0 이상이어야 합니다.")
    return v


def _divide(total: int, qty: int | None) -> int | None:
    if not qty:
        return None
    return int((Decimal(total) / qty).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def set_stone_field(st: DraftStone, field: str, value) -> None:
    """보석 한 줄의 칸 하나를 바꾸고 규칙에 따라 다른 칸을 맞춘다. 잘못된 값이면 ValueError."""
    if field == "stone_name":
        st.stone_name = (value or "").strip()
    elif field == "unit_price":
        st.unit_price = _opt_int(value, "보석 가격")
        if st.unit_price is not None:
            st.total = st.unit_price * (st.quantity or 0)
    elif field == "quantity":
        st.quantity = _opt_int(value, "보석 수량")
        if st.unit_price is not None:
            st.total = st.unit_price * (st.quantity or 0)
        elif st.quantity and st.total:
            st.unit_price = _divide(st.total, st.quantity)
    elif field == "total":
        v = _opt_int(value, "보석 합산")
        st.total = v or 0
        st.unit_price = _divide(st.total, st.quantity)
    else:
        raise ValueError(f"보석 항목이 아닙니다: {field}")


def stones_total(stones: list[DraftStone]) -> int:
    return sum(s.total for s in stones)


def stones_summary(stones: list[DraftStone]) -> str:
    """목록·PDF용 요약: '다이아×10, 큐빅×2'"""
    parts = []
    for s in stones:
        name = s.stone_name or "보석"
        parts.append(f"{name}×{s.quantity}" if s.quantity else name)
    return ", ".join(parts)


def stones_detail(stones: list[DraftStone]) -> str:
    """상세: '다이아 50,000×10=500,000 / 큐빅 ×2=20,000'"""
    out = []
    for s in stones:
        price = f"{s.unit_price:,}" if s.unit_price is not None else ""
        qty = f"×{s.quantity}" if s.quantity is not None else ""
        out.append(f"{s.stone_name or '보석'} {price}{qty}={s.total:,}".replace(" =", "="))
    return " / ".join(out)


def apply_item_stone_value(stones: list[DraftStone], value: int) -> list[DraftStone]:
    """제품의 보석 값을 직접 고쳤을 때의 새 보석 목록."""
    v = _opt_int(value, "보석 값") or 0
    if not stones:
        if v == 0:
            return []
        st = DraftStone(stone_name="보석")
        set_stone_field(st, "total", v)
        return [st]
    if len(stones) == 1:
        set_stone_field(stones[0], "total", v)
        return stones
    raise ValueError("보석이 2개 이상입니다. 어느 보석의 금액인지 정할 수 없으니 보석 세부 목록에서 고쳐 주세요.")
