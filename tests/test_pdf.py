import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from app.core import pricing as P
from app.core.db import Database
from app.ui import pdf_export as X


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "j.db")
    cid = d.create_customer("김철수", "010-1234-5678", "반지 호수 13")
    oid = d.create_order(cid, "2026-11-11", 500_000)
    for t, code, fields in ((P.SALE, "18K", {"product_name": "18K 반지", "gold_weight_mg": 3750, "stone_price": 30_000}),
                            (P.BUYBACK, "24K_PRODUCT", {"product_name": "헌 금 <목걸이>", "gold_weight_mg": 3750})):
        iid = d.add_item(oid, t, code)
        for k, v in fields.items():
            d.update_item(iid, k, v)
    from app.core.stones import DraftStone
    first = d.load_order(oid)["items"][0]["item_id"]
    d.set_item_stones(first, [DraftStone(None, "큐빅", 5_000, 6, 30_000)])
    d.set_order_total(oid, -60_000)
    d.oid = oid
    yield d
    d.close()


def _page_size_mm(path):
    from PySide6.QtPdf import QPdfDocument
    doc = QPdfDocument()
    doc.load(str(path))
    sz = doc.pagePointSize(0)
    return doc.pageCount(), round(sz.width() * 25.4 / 72), round(sz.height() * 25.4 / 72)


def test_receipt_pdf_is_a5(qapp, db, tmp_path):
    html = X.receipt_html(db.load_order(db.oid))
    assert "&lt;목걸이&gt;" in html and "반지 호수 13" in html and "−480,000" in html
    out = X.save_receipt_pdf(db.load_order(db.oid), tmp_path / "r.pdf")
    assert out.read_bytes()[:4] == b"%PDF"
    pages, w, h = _page_size_mm(out)
    assert pages == 1 and (w, h) == (148, 210)


def test_list_pdf_is_a4_landscape(qapp, db, tmp_path):
    out = X.save_list_pdf(db.list_rows() * 40, tmp_path / "l.pdf", "전체 기간")
    pages, w, h = _page_size_mm(out)
    assert (w, h) == (297, 210) and pages >= 2
