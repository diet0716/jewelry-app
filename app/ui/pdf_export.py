"""PDF 저장: 주문 영수증은 A5 세로, 거래 목록은 A4 가로."""
from __future__ import annotations

from datetime import datetime
from html import escape
from pathlib import Path

from PySide6.QtCore import QMarginsF, QRectF, QSizeF, Qt
from PySide6.QtGui import (QAbstractTextDocumentLayout, QFont, QPageLayout, QPageSize, QPainter, QPdfWriter,
                           QTextDocument)

from app.core import pricing as P
from app.core.stones import DraftStone, stones_detail

FONT_FAMILIES = ["Malgun Gothic", "맑은 고딕", "Noto Sans CJK KR", "Noto Sans KR", "NanumGothic",
                 "WenQuanYi Zen Hei"]


def _w(v) -> str:
    return "" if v is None else P.fmt_won(v)


def _e(v) -> str:
    return escape(str(v or ""))


def _write(html: str, dest: Path, page: QPageSize.PageSizeId, landscape: bool, font_pt: float) -> Path:
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    writer = QPdfWriter(str(dest))
    writer.setResolution(300)
    writer.setPageLayout(QPageLayout(QPageSize(page),
                                     QPageLayout.Landscape if landscape else QPageLayout.Portrait,
                                     QMarginsF(8, 8, 8, 8), QPageLayout.Millimeter))
    writer.setTitle(dest.stem)
    writer.setCreator("귀금속거래관리")
    doc = QTextDocument()
    doc.documentLayout().setPaintDevice(writer)     # 글자 크기를 PDF 해상도 기준으로 계산
    f = QFont()
    f.setFamilies(FONT_FAMILIES)
    f.setPointSizeF(font_pt)
    doc.setDefaultFont(f)
    doc.setDocumentMargin(0)
    doc.setHtml(html)
    rect = writer.pageLayout().paintRectPixels(writer.resolution())
    footer = int(writer.resolution() * 0.18)          # 쪽 번호 자리(약 4.5mm)
    page_h = rect.height() - footer
    doc.setPageSize(QSizeF(rect.width(), page_h))
    pages = doc.pageCount()
    painter = QPainter(writer)
    try:
        for i in range(pages):
            if i:
                writer.newPage()
            painter.save()
            painter.translate(0, -i * page_h)
            clip = QRectF(0, i * page_h, rect.width(), page_h)
            ctx = QAbstractTextDocumentLayout.PaintContext()
            ctx.clip = clip
            painter.setClipRect(clip)
            doc.documentLayout().draw(painter, ctx)
            painter.restore()
            if pages > 1:
                pf = QFont(f)
                pf.setPointSizeF(7)
                painter.setFont(pf)
                painter.drawText(QRectF(0, page_h, rect.width(), footer), Qt.AlignRight | Qt.AlignBottom,
                                 f"{i + 1} / {pages}")
    finally:
        painter.end()
    return dest


_CSS = """
<style>
 h1 { font-size: 14pt; margin: 0; }
 table.g { border-collapse: collapse; }
 table.g td, table.g th { border: 1px solid #888; padding: 2px 4px; }
 th { background: #e8eef6; font-weight: bold; }
 td.n { text-align: right; }
 .sub { color: #555; font-size: 6.5pt; }
 .buy { color: #b03a2e; }
 .big { font-size: 10.5pt; font-weight: bold; }
</style>
"""


def receipt_html(data: dict, store_name: str = "") -> str:
    o, items, t = data["order"], data["items"], data["totals"]
    rows = []
    for it in items:
        buy = it["item_type"] == P.BUYBACK
        sign = "−" if buy else ""
        detail = [f"순도 {P.fmt_purity(it['purity_e4'])}"]
        if it["deduction"]:
            detail.append(f"해리 {P.fmt_won(it['deduction'])}")
        if it.get("don_adjust"):
            detail.append(f"1돈당 {'+' if it['don_adjust'] > 0 else ''}{P.fmt_won(it['don_adjust'])}"
                          f" (시세 {P.fmt_won(it['unit_price'])} 적용)")
        if it.get("stones"):
            detail.append("보석 " + _e(stones_detail([DraftStone(s["stone_id"], s["stone_name"], s["unit_price"],
                                                                  s["quantity"], s["total"]) for s in it["stones"]])))
        for k, label in (("color", "색상"), ("size", "사이즈"),
                         ("note", "비고")):
            if it.get(k):
                detail.append(f"{label} {_e(it[k])}")
        cls = ' class="buy"' if buy else ""
        rows.append(
            f"<tr{cls}><td rowspan='2'>{it['line_no']}</td><td>{P.TYPE_LABELS[it['item_type']]}</td>"
            f"<td>{_e(it['product_name'])}</td>"
            f"<td>{P.PURITY_LABELS[it['purity_code']]}</td><td class='n'>{P.fmt_weight(it['gold_weight_mg'])}g"
            f"<br><span class='sub'>{P.fmt_don(it['gold_weight_mg'])}돈</span></td>"
            f"<td class='n'>{_w(it['gold_value'])}</td>"
            f"<td class='n'>{'—' if buy else _w(it['stone_price'])}</td>"
            f"<td class='n'>{'—' if buy else _w(it['labor_price'])}</td>"
            f"<td class='n'>{_w(it['other_price'])}</td>"
            f"<td class='n'><b>{sign}{_w(it['product_value'])}</b></td></tr>"
            f"<tr><td colspan='9' class='sub'>{' · '.join(detail)}</td></tr>")
    if not rows:
        rows.append("<tr><td colspan='10' align='center'>제품 없음</td></tr>")
    head = f"<p align='center' class='big'>{_e(store_name)}</p>" if store_name else ""
    memo = f"<tr><td>고객 비고</td><td colspan='3'>{_e(o['customer_memo'])}</td></tr>" if o.get("customer_memo") else ""
    onote = f"<tr><td>주문 비고</td><td colspan='3'>{_e(o['order_note'])}</td></tr>" if o.get("order_note") else ""
    adj = (f"<tr><td>최종 기타 값</td><td class='n'>{_w(t['adjustment'])}</td></tr>" if t["adjustment"] else "")
    return f"""{_CSS}{head}
<h1 align="center">주문 영수증</h1>
<table width="100%" cellspacing="0" cellpadding="2">
 <tr><td>주문번호</td><td><b>{_e(o['order_no'])}</b></td><td>주문일</td><td>{_e(o['order_date'])}</td></tr>
 <tr><td>고객명</td><td><b>{_e(o['customer_name'])}</b></td><td>연락처</td><td>{_e(o['phone'])}</td></tr>
 <tr><td>완성일</td><td>{_e(o['completion_date'])}</td><td>순금 시세</td><td>{_w(o['gold_price_per_don'])}원/돈</td></tr>
 {memo}{onote}
</table>
<br>
<table class="g" width="100%" cellspacing="0">
 <tr><th width="3%">#</th><th width="7%">구분</th><th>제품</th><th width="7%">순도</th><th width="10%">중량</th>
     <th width="10%">금 값</th><th width="11%">보석</th><th width="10%">공임</th><th width="8%">기타</th>
     <th width="12%">제품 값</th></tr>
 {''.join(rows)}
</table>
<br>
<table width="100%" cellspacing="0" cellpadding="2">
<tr><td width="50%"></td><td>
 <table class="g" width="100%" cellspacing="0">
  <tr><td>판매 금중량</td><td class='n'>{P.fmt_weight(t['sale_weight_mg'])}g ({P.fmt_don(t['sale_weight_mg'])}돈)</td></tr>
  <tr><td>매입 금중량</td><td class='n'>{P.fmt_weight(t['buyback_weight_mg'])}g ({P.fmt_don(t['buyback_weight_mg'])}돈)</td></tr>
  <tr><td>판매 합계</td><td class='n'>{_w(t['sale_total'])}</td></tr>
  <tr><td>매입 차감</td><td class='n'>{'−' if t['buyback_total'] else ''}{_w(t['buyback_total'])}</td></tr>
  <tr><td>제품 소계</td><td class='n'>{_w(t['subtotal'])}</td></tr>
  {adj}
  <tr><td class='big'>합계금액</td><td class='n big'>{_w(t['total'])}원</td></tr>
  <tr><td>입금 금액</td><td class='n'>{_w(t['paid_amount'])}</td></tr>
  <tr><td class='big'>남은 금액</td><td class='n big'>{_w(t['remaining'])}원 ({t['status']})</td></tr>
 </table>
</td></tr></table>
<p class="sub" align="right">출력 {datetime.now():%Y-%m-%d %H:%M}</p>
"""


def save_receipt_pdf(data: dict, dest: Path, store_name: str = "") -> Path:
    return _write(receipt_html(data, store_name), dest, QPageSize.A5, False, 8.5)


LIST_COLUMNS = [  # (제목, 키, 숫자 여부, 주문 단위 여부)
    ("주문번호", "order_no", False, False), ("주문일", "order_date", False, False),
    ("고객명", "customer_name", False, False), ("연락처", "phone", False, False),
    ("구분", "item_type", False, False), ("제품명", "product_name", False, False),
    ("순도", "purity_code", False, False), ("중량(g)", "gold_weight_mg", True, False),
    ("금시세", "order_gold_price", True, True), ("금 값", "gold_value", True, False),
    ("보석 값", "stone_price", True, False), ("공임", "labor_price", True, False),
    ("기타 값", "other_price", True, False), ("제품 값", "product_value", True, False),
    ("최종 기타", "adjustment", True, True), ("합계금액", "total", True, True),
    ("입금", "paid_amount", True, True), ("남은 금액", "remaining", True, True),
    ("완불", "status", False, True), ("완성일", "completion_date", False, False),
]


def list_html(rows: list[dict], title: str = "거래 목록", condition: str = "") -> str:
    body = []
    prev = None
    sums = {"total": 0, "paid_amount": 0, "remaining": 0}
    for r in rows:
        first = r["order_id"] != prev
        prev = r["order_id"]
        if first:
            for k in sums:
                sums[k] += r[k] or 0
        buy = r.get("item_type") == P.BUYBACK
        cells = []
        for _, key, num, order_level in LIST_COLUMNS:
            v = r.get(key)
            if order_level and not first:
                txt = ""
            elif key == "item_type":
                txt = P.TYPE_LABELS.get(v, "")
            elif key == "purity_code":
                txt = P.PURITY_LABELS.get(v, "")
            elif key == "gold_weight_mg":
                txt = P.fmt_weight(v) if v is not None else ""
            elif buy and key in ("stone_price", "labor_price"):
                txt = "—"
            elif num:
                txt = ("−" if buy and key == "product_value" and v else "") + _w(v)
            else:
                txt = _e(v)
            cells.append(f"<td{' class=n' if num else ''}>{txt}</td>")
        style = " style='border-top: 2px solid #333'" if first else ""
        body.append(f"<tr{style}{' class=buy' if buy else ''}>{''.join(cells)}</tr>")
    heads = "".join(f"<th>{c[0]}</th>" for c in LIST_COLUMNS)
    n_orders = len({r["order_id"] for r in rows})
    return f"""{_CSS}
<h1>{_e(title)}</h1>
<p class="sub">{_e(condition)} · 주문 {n_orders:,}건 · 합계금액 {_w(sums['total'])}원 · 입금 {_w(sums['paid_amount'])}원
 · 남은 금액 {_w(sums['remaining'])}원 · 출력 {datetime.now():%Y-%m-%d %H:%M}</p>
<table class="g" width="100%" cellspacing="0"><thead><tr>{heads}</tr></thead>{''.join(body)}</table>
"""


def save_list_pdf(rows: list[dict], dest: Path, condition: str = "") -> Path:
    return _write(list_html(rows, condition=condition), dest, QPageSize.A4, True, 6.5)
