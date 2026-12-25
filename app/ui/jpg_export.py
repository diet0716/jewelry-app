"""검색한 주문 목록을 휴대폰에서 보기 좋은 JPG로 저장.

- 너비 1080px(휴대폰 화면 폭), 주문 1건 = 카드 1장을 위에서 아래로.
- 한 장이 너무 길면(약 3200px) 여러 장으로 나눈다. 카드는 중간에서 잘리지 않는다.
- 파일 이름: 주문영수증_연월일_시분초.jpg  (여러 장이면 _1, _2 …)
"""
from __future__ import annotations

from datetime import datetime
from html import escape
from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QTextDocument

from app.core import pricing as P

from .pdf_export import FONT_FAMILIES

WIDTH = 1080
MARGIN = 32
GAP = 22
PAD = 26
MAX_PAGE_HEIGHT = 3200
BG = QColor("#eef1f5")
STATUS_COLOR = {"완불": "#1e7d32", "미완불": "#c62828", "초과입금": "#e65100"}


def _e(v) -> str:
    return escape(str(v or ""))


def _w(v) -> str:
    return P.fmt_won(v or 0)


def group_orders(rows: list[dict]) -> list[list[dict]]:
    """거래 목록 행(제품 1개 = 1행)을 주문별로 묶는다(순서 유지)."""
    groups: list[list[dict]] = []
    index: dict[int, list[dict]] = {}
    for r in rows:
        g = index.get(r["order_id"])
        if g is None:
            g = index[r["order_id"]] = []
            groups.append(g)
        g.append(r)
    return groups


def card_html(rows: list[dict]) -> str:
    o = rows[0]
    status = o["status"]
    color = STATUS_COLOR.get(status, "#333")
    items = []
    for r in rows:
        if r.get("item_id") is None:
            continue
        buy = r["item_type"] == P.BUYBACK
        name = r.get("product_name") or "(제품명 없음)"
        weight = (f"{P.fmt_weight(r['gold_weight_mg'])}g ({P.fmt_don(r['gold_weight_mg'])}돈)"
                  if r.get("gold_weight_mg") else "")
        sub = [x for x in (P.PURITY_LABELS.get(r.get("purity_code"), ""), weight) if x]
        extra = []
        if r.get("gemstone"):
            extra.append(f"보석 {_e(r['gemstone'])} {_w(r['stone_price'])}")
        for k, label in (("color", "색상"), ("size", "사이즈"), ("note", "비고")):
            if r.get(k):
                extra.append(f"{label} {_e(r[k])}")
        val = ("−" if buy and r["product_value"] else "") + _w(r["product_value"])
        tag = "<span style='color:#b03a2e'>[매입]</span> " if buy else ""
        items.append(
            f"<tr><td style='padding-top:10px'>{tag}<b>{_e(name)}</b><br>"
            f"<span style='color:#555; font-size:24px'>{_e(' · '.join(sub))}</span>"
            + (f"<br><span style='color:#777; font-size:22px'>{' · '.join(extra)}</span>" if extra else "")
            + f"</td><td align='right' valign='top' style='padding-top:10px; color:{'#b03a2e' if buy else '#1f5fa8'}'>"
              f"<b>{val}</b></td></tr>")
    if not items:
        items.append("<tr><td style='color:#888'>제품 없음</td><td></td></tr>")
    rem = o["remaining"]
    rem_color = "#c62828" if rem > 0 else ("#e65100" if rem < 0 else "#1e7d32")
    notes = []
    if o.get("completion_date"):
        notes.append(f"완성일 {_e(o['completion_date'])}")
    if o.get("order_note"):
        notes.append(f"주문 비고 {_e(o['order_note'])}")
    if o.get("customer_memo"):
        notes.append(f"고객 비고 {_e(o['customer_memo'])}")
    return f"""
<table width="100%" cellspacing="0" cellpadding="0">
 <tr><td style="color:#666; font-size:24px">{_e(o['order_date'])} · {_e(o['order_no'])}</td>
     <td align="right" style="font-size:26px; color:{color}"><b>{_e(status)}</b></td></tr>
 <tr><td colspan="2" style="padding-top:4px"><span style="font-size:36px"><b>{_e(o['customer_name'])}</b></span>
     &nbsp;<span style="color:#444; font-size:26px">{_e(o.get('phone'))}</span></td></tr>
</table>
<table width="100%" cellspacing="0" cellpadding="0" style="margin-top:6px">{''.join(items)}</table>
<hr>
<table width="100%" cellspacing="0" cellpadding="2">
 <tr><td>합계금액</td><td align="right"><b>{_w(o['total'])}원</b></td></tr>
 <tr><td>입금 금액</td><td align="right" style="color:#1e7d32">{_w(o['paid_amount'])}원</td></tr>
 <tr><td><b>남은 금액</b></td><td align="right" style="font-size:34px; color:{rem_color}"><b>{_w(rem)}원</b></td></tr>
</table>
{f"<p style='color:#666; font-size:22px; margin-top:6px'>{' · '.join(notes)}</p>" if notes else ""}
"""


def header_html(n_orders: int, total: int, remaining: int, condition: str, page: int, pages: int,
                store_name: str, now: datetime) -> str:
    title = f"{_e(store_name)} 주문 목록" if store_name else "주문 목록"
    return f"""
<table width="100%" cellspacing="0" cellpadding="0">
 <tr><td style="font-size:40px"><b>{title}</b></td>
     <td align="right" style="color:#666; font-size:24px">{page} / {pages}</td></tr>
</table>
<p style="color:#555; font-size:24px; margin-top:4px">{_e(condition)} · 출력 {now:%Y-%m-%d %H:%M}</p>
<p style="font-size:28px; margin-top:4px">주문 <b>{n_orders:,}</b>건 · 합계 <b>{_w(total)}</b>원 ·
 남은 금액 <b style="color:#c62828">{_w(remaining)}</b>원</p>
"""


def _doc(html: str, width: float) -> QTextDocument:
    doc = QTextDocument()
    f = QFont()
    f.setFamilies(FONT_FAMILIES)
    f.setPixelSize(28)
    doc.setDefaultFont(f)
    doc.setDocumentMargin(0)
    doc.setHtml(html)
    doc.setTextWidth(width)
    return doc


def export_orders_jpg(rows: list[dict], dest_dir: Path, condition: str = "", store_name: str = "",
                      now: datetime | None = None, max_page_height: int = MAX_PAGE_HEIGHT) -> list[Path]:
    """저장한 JPG 파일 목록을 돌려준다. 주문이 없으면 빈 목록."""
    now = now or datetime.now()
    groups = group_orders(rows)
    if not groups:
        return []
    inner = WIDTH - 2 * MARGIN - 2 * PAD
    cards = [_doc(card_html(g), inner) for g in groups]
    heights = [int(d.size().height()) + 2 * PAD for d in cards]
    n_orders = len(groups)
    total = sum(g[0]["total"] for g in groups)
    remaining = sum(g[0]["remaining"] for g in groups)

    def header(page, pages):
        return _doc(header_html(n_orders, total, remaining, condition, page, pages, store_name, now),
                    WIDTH - 2 * MARGIN)

    head_h = int(header(1, 1).size().height()) + GAP
    pages: list[list[int]] = [[]]
    used = MARGIN + head_h
    for i, h in enumerate(heights):                 # 카드를 쪽에 채운다(카드는 나누지 않음)
        if pages[-1] and used + h + MARGIN > max_page_height:
            pages.append([])
            used = MARGIN + head_h
        pages[-1].append(i)
        used += h + GAP

    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    base = f"주문영수증_{now:%Y%m%d_%H%M%S}"
    out = []
    for p, idx in enumerate(pages, start=1):
        hdoc = header(p, len(pages))
        height = MARGIN + int(hdoc.size().height()) + GAP + sum(heights[i] + GAP for i in idx) - GAP + MARGIN
        img = QImage(WIDTH, height, QImage.Format_RGB32)
        img.fill(BG)
        painter = QPainter(img)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.TextAntialiasing)
        painter.translate(MARGIN, MARGIN)
        hdoc.drawContents(painter)
        y = int(hdoc.size().height()) + GAP
        for i in idx:
            rect = QRectF(0, y, WIDTH - 2 * MARGIN, heights[i])
            path = QPainterPath()
            path.addRoundedRect(rect, 18, 18)
            painter.fillPath(path, QColor("white"))
            status = groups[i][0]["status"]
            painter.fillRect(QRectF(0, y + 18, 8, heights[i] - 36), QColor(STATUS_COLOR.get(status, "#999")))
            painter.save()
            painter.translate(PAD, y + PAD)
            cards[i].drawContents(painter)
            painter.restore()
            y += heights[i] + GAP
        painter.end()
        name = f"{base}.jpg" if len(pages) == 1 else f"{base}_{p}.jpg"
        path_out = dest_dir / name
        if not img.save(str(path_out), "JPG", 92):
            raise RuntimeError("JPG를 저장하지 못했습니다(이미지 모듈 없음).")
        out.append(path_out)
    return out
