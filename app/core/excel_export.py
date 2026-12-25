"""거래 목록 엑셀 내보내기 (가져오기 기능은 없음)."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

from . import pricing as P
from .stones import DraftStone, stones_detail

# (제목, 키, 형식, 주문 단위 값이면 True → 주문의 첫 행에만 표시)
EXPORT_COLUMNS = [
    ("주문번호", "order_no", "text", False), ("주문일", "order_date", "date", False),
    ("고객명", "customer_name", "text", False), ("구분", "item_type", "text", False),
    ("제품명", "product_name", "text", False), ("순도", "purity_code", "text", False),
    ("적용순도", "purity_e4", "purity", False), ("해리(원)", "deduction", "won", False),
    ("1돈당 조정(원)", "don_adjust", "won", False),
    ("금중량(g)", "gold_weight_mg", "weight", False),
    ("금중량(돈)", "gold_weight_mg", "don", False), ("색상", "color", "text", False),
    ("사이즈", "size", "text", False), ("보석", "gemstone", "text", False),
    ("보석 상세", "stones_detail", "text", False), ("금 시세(원/돈)", "order_gold_price", "won", True),
    ("금 값(원)", "gold_value", "won", False), ("보석 값(원)", "stone_price", "won", False),
    ("공임(원)", "labor_price", "won", False), ("기타 값(원)", "other_price", "won", False),
    ("제품 값(원)", "product_value", "won", False), ("합계 금중량(g)", "sale_weight_mg", "weight", True),
    ("합계 금중량(돈)", "sale_weight_mg", "don", True),
    ("제품 소계(원)", "subtotal", "won", True), ("최종 기타 값(원)", "adjustment", "won", True),
    ("합계금액(원)", "total", "won", True), ("입금 금액(원)", "paid_amount", "won", True),
    ("남은 금액(원)", "remaining", "won", True), ("완불 여부", "status", "text", True),
    ("연락처", "phone", "text", False), ("완성일", "completion_date", "date", False),
    ("비고", "note", "text", False), ("주문 비고", "order_note", "text", True),
    ("고객 비고", "customer_memo", "text", True),
]
_FORMATS = {"won": "#,##0;[Red]-#,##0", "weight": "0.000", "don": "0.000", "purity": "0.####", "date": "yyyy-mm-dd"}


def export_rows(rows: list[dict], dest: str | Path) -> Path:
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "거래 목록"
    ws.append([c[0] for c in EXPORT_COLUMNS])
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.fill = PatternFill("solid", fgColor="DDE7F3")
        cell.alignment = Alignment(horizontal="center")
    prev_order = None
    for r in rows:
        first = r["order_id"] != prev_order
        prev_order = r["order_id"]
        is_buy = r.get("item_type") == P.BUYBACK
        stones = [DraftStone(x["stone_id"], x["stone_name"], x["unit_price"], x["quantity"], x["total"])
                  for x in r.get("stones") or []]
        r = {**r, "stones_detail": stones_detail(stones),
             "item_type": P.TYPE_LABELS.get(r.get("item_type"), ""),
             "purity_code": P.PURITY_LABELS.get(r.get("purity_code"), "")}
        line = []
        for _, key, kind, order_level in EXPORT_COLUMNS:
            v = r.get(key)
            if order_level and not first:
                v = None
            elif v is None or v == "":
                v = None
            elif kind == "weight":
                v = float(Decimal(v) / 1000)
            elif kind == "don":
                v = float(P.fmt_don(v))
            elif kind == "purity":
                v = float(Decimal(v) / P.PURITY_SCALE)
            elif kind == "date":
                v = date.fromisoformat(v)
            if key == "product_value" and is_buy and v is not None:
                v = -v                       # 매입은 차감 금액으로 표시
            if is_buy and key in ("labor_price", "stone_price", "gemstone", "stones_detail"):
                v = None                     # 매입은 보석·공임 없음
            line.append(v)
        ws.append(line)
    for i, (title, _, kind, _) in enumerate(EXPORT_COLUMNS, start=1):
        if kind in _FORMATS:
            for row in ws.iter_rows(min_row=2, min_col=i, max_col=i):
                row[0].number_format = _FORMATS[kind]
        ws.column_dimensions[ws.cell(1, i).column_letter].width = max(10, len(title) * 2)
    ws.freeze_panes = "B2"
    ws.auto_filter.ref = ws.dimensions
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    wb.save(dest)
    return dest
