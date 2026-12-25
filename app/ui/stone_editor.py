"""제품별 보석 세부 목록 입력 칸 (영수증 카드와 거래 목록 창에서 함께 씀).

보석 한 줄: [보석명] [가격] [수량] [합산] [✕]
- 가격·수량을 고치면 합산 = 가격 × 수량
- 합산을 고치면 가격 = 합산 ÷ 수량 (수량이 0이거나 빈칸이면 가격은 빈칸)
"""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QGridLayout, QHBoxLayout, QLabel, QPushButton,
                               QToolButton, QVBoxLayout, QWidget)

from app.core import pricing as P
from app.core.draft import DraftItem
from app.core.stones import DraftStone, set_stone_field

from .widgets import FieldEdit


class StoneEditor(QWidget):
    def __init__(self, item: DraftItem, bus, on_changed: Callable[[], None], parent=None,
                 on_rebuilt: Callable[[], None] | None = None):
        super().__init__(parent)
        self.item = item
        self.bus = bus
        self.on_changed = on_changed
        self.on_rebuilt = on_rebuilt          # 줄이 다시 만들어진 뒤(Tab 순서 맞추기용)
        self.rows: list[tuple] = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        head = QHBoxLayout()
        self.title = QLabel("보석")
        self.title.setStyleSheet("color:#555")
        self.btn_add = QPushButton("+ 보석")
        self.btn_add.setFocusPolicy(Qt.NoFocus)
        self.btn_add.setToolTip("보석 한 줄 추가(보석명·가격·수량·합산)")
        self.btn_add.clicked.connect(self.add_row)
        head.addWidget(self.title)
        head.addStretch(1)
        head.addWidget(self.btn_add)
        lay.addLayout(head)
        self.grid_host = QWidget()
        self.grid = QGridLayout(self.grid_host)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(4)
        self.grid.setVerticalSpacing(2)
        lay.addWidget(self.grid_host)
        self.rebuild()

    def set_item(self, item: DraftItem):
        self.item = item
        self.rebuild()

    # ---------- 줄 ----------
    def rebuild(self):
        while self.grid.count():
            w = self.grid.takeAt(0).widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        self.rows = []
        if self.item.stones:
            for c, t in enumerate(("보석명", "가격(1개)", "수량", "합산")):
                lab = QLabel(t)
                lab.setStyleSheet("color:#777; font-size:9pt")
                self.grid.addWidget(lab, 0, c)
        for st in self.item.stones:
            self._add_row_widgets(st)
        self.refresh(force=True)
        if self.on_rebuilt:
            self.on_rebuilt()

    def fields_in_order(self) -> list:
        """Tab/Enter 이동 순서: 보석마다 보석명 → 가격 → 수량 → 합산"""
        return [w for _, *ws in self.rows for w in ws]

    def _add_row_widgets(self, st: DraftStone):
        r = len(self.rows) + 1
        name = FieldEdit("text", lambda v, st=st: self._set(st, "stone_name", v), self.bus, "보석명", emit_saved=False)
        price = FieldEdit("won_opt", lambda v, st=st: self._set(st, "unit_price", v), self.bus, "가격", emit_saved=False)
        qty = FieldEdit("qty_opt", lambda v, st=st: self._set(st, "quantity", v), self.bus, "개", emit_saved=False)
        total = FieldEdit("won", lambda v, st=st: self._set(st, "total", v), self.bus, "합산", emit_saved=False)
        total.setToolTip("합산을 직접 고치면 가격 = 합산 ÷ 수량 (수량이 0이거나 빈칸이면 가격은 빈칸)")
        price.setFixedWidth(90)
        qty.setFixedWidth(50)
        total.setFixedWidth(100)
        rm = QToolButton()
        rm.setText("✕")
        rm.setToolTip("이 보석 삭제")
        rm.setFocusPolicy(Qt.NoFocus)
        rm.clicked.connect(lambda _=False, st=st: self.remove(st))
        for c, w in enumerate((name, price, qty, total, rm)):
            self.grid.addWidget(w, r, c)
        for w in (name, price, qty, total):
            w.enter_pressed.connect(lambda w=w: QTimer.singleShot(0, w.focusNextChild))
        self.rows.append((st, name, price, qty, total))

    def refresh(self, force: bool = False):
        for st, name, price, qty, total in self.rows:
            name.set_value(st.stone_name, force)
            price.set_value(st.unit_price, force)
            qty.set_value(st.quantity, force)
            total.set_value(st.total, force)

    # ---------- 동작 ----------
    def _set(self, st: DraftStone, field: str, value):
        set_stone_field(st, field, value)
        self.item.sync_stones()
        self.refresh()
        self.on_changed()

    def add_row(self):
        if self.item.item_type != P.SALE:
            self.bus.message.emit("매입에는 보석을 넣을 수 없습니다.", True)
            return
        st = DraftStone()
        self.item.stones.append(st)
        self.item.sync_stones()
        self.rebuild()
        self.on_changed()
        QTimer.singleShot(0, lambda: self.rows and self.rows[-1][1].setFocus())

    def remove(self, st: DraftStone):
        self.item.stones.remove(st)
        self.item.sync_stones()
        self.rebuild()
        self.on_changed()


class StoneDialog(QDialog):
    """거래 목록에서 보석 칸을 더블클릭하면 뜨는 창. [확인]을 누르면 저장."""
    def __init__(self, parent, title: str, stones: list[dict], bus):
        super().__init__(parent)
        self.setWindowTitle(f"보석 세부 목록 — {title}")
        self.item = DraftItem(item_type=P.SALE)
        self.item.stones = [DraftStone(s["stone_id"], s["stone_name"], s["unit_price"], s["quantity"], s["total"])
                            for s in stones]
        self.item.sync_stones()
        lay = QVBoxLayout(self)
        self.editor = StoneEditor(self.item, bus, self._changed)
        lay.addWidget(self.editor)
        self.sum = QLabel()
        self.sum.setAlignment(Qt.AlignRight)
        lay.addWidget(self.sum)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("확인(저장)")
        bb.button(QDialogButtonBox.Cancel).setText("취소")
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.resize(560, 300)
        self._changed()
        if not self.item.stones:
            self.editor.add_row()

    def _changed(self):
        self.sum.setText(f"보석 값 합계 <b>{P.fmt_won(self.item.stone_price)}</b>원")

    def _accept(self):
        w = self.focusWidget()
        if isinstance(w, FieldEdit):
            w._commit()
            if w.property("error"):
                return
        self.item.stones = [s for s in self.item.stones if s.stone_name or s.total or s.unit_price or s.quantity]
        self.accept()

    def result_stones(self) -> list[DraftStone]:
        return self.item.stones
