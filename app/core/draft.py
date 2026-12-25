"""주문 영수증의 '저장 전' 작업본(draft).

영수증 화면에서는 입력하는 동안 DB에 쓰지 않고 이 작업본만 바꾼다. 계산(금 값·제품 값·합계)은
작업본으로 바로 해서 보여 주고, [저장]을 누르면 Database.save_draft()가 한 트랜잭션으로 저장한다.

제품 칸의 규칙(구분 전환, 순도 기본값, 매입 보석·공임 금지 등)은 item_field_changes() 한 곳에 있고,
거래 목록의 칸 단위 저장(Database.update_item)도 같은 함수를 쓴다.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field, fields

from . import pricing as P
from .stones import DraftStone, apply_item_stone_value, set_stone_field, stones_summary, stones_total

BUYBACK_FORBIDDEN = {"labor_price": "공임", "stone_price": "보석 값", "gemstone": "보석"}
ITEM_TEXT_FIELDS = {"product_name", "color", "size", "gemstone", "note"}
# gemstone(보석 요약)과 stone_price(보석 값)는 보석 세부 목록에서 자동으로 정해지는 값이다.
ITEM_FIELDS = ITEM_TEXT_FIELDS | {"item_type", "purity_code", "purity_e4", "deduction", "don_adjust",
                                  "gold_weight_mg", "stone_price", "labor_price", "other_price"}
_TO_BUYBACK = {"24K": "24K_PRODUCT"}
_TO_SALE = {"24K_LUMP": "24K", "24K_PRODUCT": "24K", "24K_BAR": "24K"}
_INT_LABELS = {"deduction": "해리", "gold_weight_mg": "금중량", "stone_price": "보석 값", "labor_price": "공임"}


def _int(v, label: str, minimum: int | None = 0) -> int:
    if isinstance(v, bool) or not isinstance(v, int):
        raise ValueError(f"{label} 값이 정수가 아닙니다: {v!r}")
    if minimum is not None and v < minimum:
        raise ValueError(f"{label}은(는) {minimum} 이상이어야 합니다.")
    return v


def item_field_changes(cur: dict, field_name: str, value, presets: dict) -> dict:
    """제품 칸 하나를 바꿀 때 실제로 바뀌는 칸들(함께 바뀌는 칸 포함)을 돌려준다. 잘못된 값이면 ValueError."""
    if field_name not in ITEM_FIELDS:
        raise ValueError(f"제품 항목이 아닙니다: {field_name}")
    t = cur["item_type"]
    if t == P.BUYBACK and field_name in BUYBACK_FORBIDDEN and value not in (0, "", None):
        raise ValueError(f"매입에는 {BUYBACK_FORBIDDEN[field_name]}을(를) 입력할 수 없습니다.")
    changes: dict = {}
    if field_name in ITEM_TEXT_FIELDS:
        changes[field_name] = value or ""
    elif field_name == "item_type":
        if value not in P.PURITY_CHOICES:
            raise ValueError("구분이 올바르지 않습니다.")
        if value != t:
            mapping = _TO_BUYBACK if value == P.BUYBACK else _TO_SALE
            code = mapping.get(cur["purity_code"], cur["purity_code"])
            e4, ded, adj = presets[(value, code)]
            changes = {"item_type": value, "purity_code": code, "purity_e4": e4, "deduction": ded,
                       "don_adjust": adj}
            if value == P.BUYBACK:      # 매입에는 보석·공임이 없으므로 비운다
                changes.update(labor_price=0, stone_price=0, gemstone="")      # 보석 목록도 함께 비운다
    elif field_name == "purity_code":
        if value not in P.PURITY_CHOICES[t]:
            raise ValueError(f"{P.TYPE_LABELS[t]}에서 쓸 수 없는 순도 종류입니다: {value}")
        e4, ded, adj = presets[(t, value)]
        changes = {"purity_code": value, "purity_e4": e4, "deduction": ded, "don_adjust": adj}
    elif field_name == "purity_e4":
        _int(value, "순도", 1)
        if value > 15000:
            raise ValueError("순도는 1.5 이하여야 합니다.")
        changes[field_name] = value
    elif field_name == "other_price":
        changes[field_name] = _int(value, "기타 값", None)
    elif field_name == "don_adjust":
        changes[field_name] = _int(value, "1돈당 조정", None)
    else:
        changes[field_name] = _int(value, _INT_LABELS[field_name])
    return {k: v for k, v in changes.items() if cur[k] != v}


@dataclass
class DraftItem:
    item_id: int | None = None          # None = 아직 저장 안 된 새 제품
    item_type: str = P.SALE
    product_name: str = ""
    purity_code: str = "14K"
    purity_e4: int = 6500
    deduction: int = 0
    don_adjust: int = 0                 # 1돈당 조정(+/−)
    gold_weight_mg: int = 0
    color: str = ""
    size: str = ""
    gemstone: str = ""                  # 보석 요약(자동)
    stone_price: int = 0                # 보석 값 = 보석 합산 합계(자동)
    labor_price: int = 0
    other_price: int = 0
    note: str = ""
    stones: list[DraftStone] = field(default_factory=list)    # 보석 세부 목록

    def as_dict(self) -> dict:
        d = {f.name: getattr(self, f.name) for f in fields(self) if f.name != "stones"}
        d["stones"] = [s.as_dict() for s in self.stones]
        return d

    def is_empty(self) -> bool:
        return not any((self.product_name, self.color, self.size, self.note, self.stones,
                        self.gold_weight_mg, self.stone_price, self.labor_price, self.other_price))

    def sync_stones(self) -> None:
        """보석 목록이 바뀐 뒤 보석 값·보석 요약을 맞춘다."""
        self.stone_price = stones_total(self.stones)
        self.gemstone = stones_summary(self.stones)


ORDER_DRAFT_FIELDS = ("customer_name", "phone", "memo", "order_date", "completion_date", "gold_price_per_don",
                      "paid_amount", "paid_before_full", "order_note", "adjustment")


@dataclass
class OrderDraft:
    order_id: int | None = None          # None = 새 주문
    order_no: str = ""
    version: int | None = None           # 불러올 때의 버전(다른 화면 수정 감지)
    customer_id: int | None = None       # None = 새 고객(저장할 때 확인)
    customer_name: str = ""
    phone: str = ""
    memo: str = ""                       # 고객 비고
    order_date: str = ""
    completion_date: str | None = None
    gold_price_per_don: int = 0
    paid_amount: int = 0
    paid_before_full: int | None = None  # [완불] 체크 전 입금 금액
    order_note: str = ""
    adjustment: int = 0
    items: list[DraftItem] = field(default_factory=list)
    original: "OrderDraft | None" = field(default=None, repr=False, compare=False)

    # ---------- 만들기 ----------
    @classmethod
    def new(cls, order_date: str, gold_price: int = 0) -> "OrderDraft":
        d = cls(order_date=order_date, gold_price_per_don=gold_price)
        d.mark_saved()
        return d

    @classmethod
    def from_loaded(cls, data: dict) -> "OrderDraft":
        o = data["order"]
        d = cls(order_id=o["order_id"], order_no=o["order_no"], version=o["version"],
                customer_id=o["customer_id"], customer_name=o["customer_name"], phone=o["phone"] or "",
                memo=o["customer_memo"] or "", order_date=o["order_date"], completion_date=o["completion_date"],
                gold_price_per_don=o["gold_price_per_don"], paid_amount=o["paid_amount"], paid_before_full=o["paid_before_full"],
                order_note=o["order_note"] or "", adjustment=o["adjustment"])
        names = [f.name for f in fields(DraftItem) if f.name != "stones"]
        d.items = []
        for r in data["items"]:
            it = DraftItem(**{k: r[k] for k in names})
            it.stones = [DraftStone(s["stone_id"], s["stone_name"], s["unit_price"], s["quantity"], s["total"])
                         for s in r.get("stones", [])]
            d.items.append(it)
        d.mark_saved()
        return d

    def mark_saved(self) -> None:
        self.original = None
        self.original = copy.deepcopy(self)

    def is_dirty(self) -> bool:
        o = self.original
        if o is None:
            return True
        if any(getattr(self, k) != getattr(o, k) for k in ORDER_DRAFT_FIELDS + ("customer_id",)):
            return True
        mine = [i for i in self.items if not (i.item_id is None and i.is_empty())]
        return [i.as_dict() for i in mine] != [i.as_dict() for i in o.items]

    # ---------- 제품 ----------
    def add_item(self, item_type: str, presets: dict, purity_code: str = "14K") -> DraftItem:
        e4, ded, adj = presets[(item_type, purity_code)]
        it = DraftItem(item_type=item_type, purity_code=purity_code, purity_e4=e4, deduction=ded, don_adjust=adj)
        self.items.append(it)
        return it

    def set_item(self, it: DraftItem, field_name: str, value, presets: dict) -> dict:
        if field_name == "stone_price":          # 보석 값 직접 수정 → 합산 수정과 같은 규칙
            if it.item_type != P.SALE and value:
                raise ValueError("매입에는 보석 값을 입력할 수 없습니다.")
            before = it.stone_price
            it.stones = apply_item_stone_value(it.stones, value)
            it.sync_stones()
            return {"stone_price": it.stone_price} if it.stone_price != before else {}
        if field_name == "gemstone":
            raise ValueError("보석은 보석 세부 목록에서 입력하세요.")
        ch = item_field_changes(it.as_dict(), field_name, value, presets)
        for k, v in ch.items():
            setattr(it, k, v)
        if ch.get("item_type") == P.BUYBACK:
            it.stones = []                       # 매입에는 보석이 없다
            it.sync_stones()
        return ch

    # ---------- 보석 세부 목록 ----------
    def add_stone(self, it: DraftItem) -> DraftStone:
        if it.item_type != P.SALE:
            raise ValueError("매입에는 보석을 넣을 수 없습니다.")
        st = DraftStone()
        it.stones.append(st)
        return st

    def set_stone(self, it: DraftItem, st: DraftStone, field_name: str, value) -> None:
        set_stone_field(st, field_name, value)
        it.sync_stones()

    def remove_stone(self, it: DraftItem, st: DraftStone) -> None:
        it.stones.remove(st)
        it.sync_stones()

    def calc_item(self, it: DraftItem) -> P.ItemCalc:
        return P.calc_item(it.item_type, self.gold_price_per_don, it.gold_weight_mg, it.purity_e4, it.stone_price,
                           it.other_price, it.labor_price, it.deduction, it.don_adjust)

    def totals(self) -> P.OrderTotals:
        return P.calc_order([self.calc_item(i) for i in self.items], self.paid_amount, self.adjustment)

    def set_paid(self, value: int) -> None:
        """입금 금액 직접 입력 → 그 값이 우선, 완불 전 입금 기록은 지운다."""
        self.paid_amount = _int(value, "입금 금액")
        self.paid_before_full = None

    def set_full_paid(self, on: bool) -> None:
        self.paid_amount, self.paid_before_full = P.full_paid_change(
            self.paid_amount, self.paid_before_full, self.totals().total, on)

    def set_item_final(self, it: DraftItem, target: int) -> int:
        """제품 값을 target으로 → 기타 값 자동. 새 기타 값을 돌려준다."""
        _int(target, "제품 값", None)
        it.other_price = P.other_for_target(target, self.calc_item(it).product, it.other_price)
        return it.other_price

    def set_total(self, target: int) -> int:
        """합계금액을 target으로 → 최종 기타 값 자동."""
        _int(target, "합계금액", None)
        self.adjustment = P.adjustment_for_target(target, self.totals().subtotal)
        return self.adjustment

    def move(self, it: DraftItem, delta: int) -> None:
        i = self.items.index(it)
        j = i + delta
        if 0 <= j < len(self.items):
            self.items[i], self.items[j] = self.items[j], self.items[i]
