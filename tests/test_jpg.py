"""주문 목록 JPG(휴대폰용) 저장."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import datetime

import pytest
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from app.core import pricing as P
from app.core.db import Database
from app.core.draft import OrderDraft
from app.ui.jpg_export import export_orders_jpg, group_orders


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def make(db, n):
    pr = db.purity_presets()
    for k in range(n):
        d = OrderDraft.new("2026-12-25", 500_000)
        d.customer_name = f"고객{k}"
        it = d.add_item(P.SALE, pr, "18K")
        d.set_item(it, "gold_weight_mg", 3750, pr)
        d.add_item(P.BUYBACK, pr, "14K")
        d.set_item(d.items[1], "gold_weight_mg", 1000, pr)
        db.save_draft(d)


def test_single_page_name(qapp, tmp_path):
    db = Database(tmp_path / "j.db")
    make(db, 2)
    out = export_orders_jpg(db.list_rows(), tmp_path / "jpg", "전체", "", datetime(2026, 12, 25, 9, 8, 7))
    assert [p.name for p in out] == ["주문영수증_20261225_090807.jpg"]
    img = QImage(str(out[0]))
    assert img.width() == 1080 and img.height() > 600
    assert out[0].read_bytes()[:2] == b"\xff\xd8"          # JPG 파일
    db.close()


def test_many_orders_split_without_cutting_cards(qapp, tmp_path):
    db = Database(tmp_path / "j.db")
    make(db, 25)
    rows = db.list_rows()
    assert len(group_orders(rows)) == 25
    out = export_orders_jpg(rows, tmp_path / "jpg", "전체", "", datetime(2026, 12, 25, 9, 8, 7))
    assert len(out) >= 2
    assert [p.name for p in out] == [f"주문영수증_20261225_090807_{i}.jpg" for i in range(1, len(out) + 1)]
    assert all(QImage(str(p)).height() <= 3200 for p in out)
    db.close()


def test_empty_list(qapp, tmp_path):
    assert export_orders_jpg([], tmp_path) == []
