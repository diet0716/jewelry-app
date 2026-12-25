"""주문 영수증 화면 (A5 세로 비율, 제품 1개 = 카드 1장).

입력하는 동안에는 화면의 작업본(OrderDraft)만 바뀌고 계산 결과가 바로 보인다.
[저장](Ctrl+S)을 눌러야 DB에 한 번에 저장된다. 저장하지 않은 채 다른 주문으로 가거나 종료하면 물어본다.
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

from PySide6.QtCore import QStringListModel, Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QCheckBox, QCompleter, QDialog, QDialogButtonBox, QFrame, QGridLayout, QHBoxLayout, QLabel,
                               QListWidget, QListWidgetItem, QMessageBox, QPushButton, QScrollArea, QToolButton,
                               QVBoxLayout, QWidget)

from app.core import pricing as P
from app.core.db import ConcurrencyError
from app.core.draft import DraftItem, OrderDraft

from .stone_editor import StoneEditor
from .widgets import (COLOR_BUY, COLOR_OVERPAID, COLOR_PAID, COLOR_REMAIN, AppContext, FieldEdit, PurityCombo,
                      TypeCombo, set_flag)


def _label(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setStyleSheet("color:#555")
    return lab


class ItemCard(QFrame):
    """제품 1개. 입력하면 작업본에 반영되고 계산이 바로 바뀐다(저장은 [저장] 버튼)."""
    request_next = Signal(object)        # 마지막 칸(제품 값)에서 Enter → 다음 카드
    focused = Signal(object)

    def __init__(self, view: "ReceiptView", item: DraftItem):
        super().__init__()
        self.view = view
        self.item = item
        self.setObjectName("card")
        bus = view.ctx.bus

        def fe(kind, field, placeholder=""):
            return FieldEdit(kind, lambda v: self._set(field, v), bus, placeholder, emit_saved=False)

        g = QGridLayout(self)
        g.setContentsMargins(8, 6, 8, 6)
        g.setHorizontalSpacing(6)
        g.setVerticalSpacing(4)

        self.no = QLabel()
        self.no.setStyleSheet("font-weight:bold")
        self.type = TypeCombo()
        self.type.activated.connect(lambda _: self._set("item_type", self.type.currentData()))
        self.name = fe("text", "product_name", "제품명")
        self.purity = PurityCombo()
        self.purity.activated.connect(lambda _: self._set("purity_code", self.purity.currentData()))
        self.purity_e4 = fe("purity", "purity_e4")
        self.purity_e4.setFixedWidth(62)
        self.weight = fe("weight", "gold_weight_mg", "g")
        self.weight.setFixedWidth(76)
        self.weight_don = fe("don", "gold_weight_mg", "돈")     # 돈으로 입력 → g로 저장(1돈 = 3.75g)
        self.weight_don.setFixedWidth(68)
        self.weight_don.setToolTip("돈으로 입력하면 g이 자동 계산됩니다(1돈 = 3.75g).")
        btn_up, btn_down, btn_del = QToolButton(), QToolButton(), QToolButton()
        btn_up.setText("▲"); btn_down.setText("▼"); btn_del.setText("✕")
        for b, tip in ((btn_up, "위로 (Alt+↑)"), (btn_down, "아래로 (Alt+↓)"), (btn_del, "이 제품 삭제 (Ctrl+Del)")):
            b.setToolTip(tip)
            b.setFocusPolicy(Qt.NoFocus)
        btn_up.clicked.connect(lambda: view.move_item(self, -1))
        btn_down.clicked.connect(lambda: view.move_item(self, 1))
        btn_del.clicked.connect(lambda: view.delete_item(self))

        r0 = QHBoxLayout()
        for w in (self.no, self.type, self.name, self.purity, _label("순도"), self.purity_e4, _label("중량"),
                  self.weight, _label("g"), self.weight_don, _label("돈")):
            r0.addWidget(w)
        r0.setStretchFactor(self.name, 1)
        r0.addSpacing(6)
        for b in (btn_up, btn_down, btn_del):
            r0.addWidget(b)
        g.addLayout(r0, 0, 0)

        self.color = fe("text", "color", "색상")
        self.size = fe("text", "size", "사이즈")
        self.deduction_label = _label("해리")
        self.deduction = fe("won", "deduction")
        self.deduction.setFixedWidth(80)
        self.don_adjust = fe("won_signed", "don_adjust")
        self.don_adjust.setFixedWidth(80)
        self.don_adjust.setToolTip("이 제품의 금 값 계산에 쓸 시세를 1돈당 얼마나 올리거나 내릴지(예: -5000).\n"
                                   "순도 종류를 고르면 설정의 기본값이 들어갑니다.")
        r1 = QHBoxLayout()
        for w in (self.color, self.size, self.deduction_label, self.deduction, _label("1돈당 ±"), self.don_adjust):
            r1.addWidget(w)
        g.addLayout(r1, 1, 0)

        # 보석 세부 목록(판매만)
        self.stones_box = StoneEditor(item, bus, self.view.changed, on_rebuilt=self._fix_tab_order)
        g.addWidget(self.stones_box, 2, 0)

        self.unit_price = QLabel()
        self.unit_price.setStyleSheet("color:#6a3fa0")
        self.gold = QLabel()
        self.gold.setMinimumWidth(90)
        self.gold.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.gold.setStyleSheet("font-weight:bold; padding-right:6px")
        self.stone_label = _label("+ 보석")
        self.stone = fe("won", "stone_price")
        self.labor_label = _label("+ 공임")
        self.labor = fe("won", "labor_price")
        self.other = fe("won_signed", "other_price")
        self.final_label = _label("= 제품 값")
        self.final = FieldEdit("won_signed", self._set_final, bus, emit_saved=False)
        self.final.setObjectName("final")
        self.final.setToolTip("직접 고치면 차액이 기타 값에 자동으로 들어갑니다.")
        self.final.enter_pressed.connect(lambda: self.request_next.emit(self))
        for w in (self.stone, self.labor, self.other):
            w.setFixedWidth(90)
        self.final.setFixedWidth(110)
        r2 = QHBoxLayout()
        for w in (_label("금 값"), self.unit_price, self.gold, self.stone_label, self.stone, self.labor_label, self.labor,
                  _label("+ 기타"), self.other, self.final_label, self.final):
            r2.addWidget(w)
        r2.addStretch(1)
        g.addLayout(r2, 3, 0)

        self.note = fe("text", "note", "비고")
        self.warn = QLabel()
        self.warn.setObjectName("warn")
        r3 = QHBoxLayout()
        r3.addWidget(self.note, 1)
        r3.addWidget(self.warn)
        g.addLayout(r3, 4, 0)

        for w in (self.name, self.purity_e4, self.weight, self.weight_don, self.color, self.size,
                  self.deduction, self.don_adjust, self.stone, self.labor, self.other, self.note):
            w.enter_pressed.connect(lambda: QTimer.singleShot(0, self.focusNextChild))
        for w in self.findChildren(QWidget):
            w.installEventFilter(self)
        self._fix_tab_order()

    def _fix_tab_order(self):
        """새로 생긴 보석 줄도 카드 안의 순서대로 이동하도록 Tab 순서를 정한다(그렇지 않으면 창 맨 끝으로 감)."""
        if not hasattr(self, "note"):
            return
        chain = [self.name, self.purity_e4, self.weight, self.weight_don, self.color, self.size, self.deduction,
                 self.don_adjust, *self.stones_box.fields_in_order(), self.stone, self.labor, self.other,
                 self.final, self.note]
        for a, b in zip(chain, chain[1:]):
            QWidget.setTabOrder(a, b)
        for w in self.stones_box.findChildren(QWidget):
            w.removeEventFilter(self)
            w.installEventFilter(self)

    def eventFilter(self, obj, ev):
        if ev.type() == ev.Type.FocusIn:
            self.focused.emit(self)
        return False

    def _set(self, field, value):
        self.view.draft.set_item(self.item, field, value, self.view.ctx.db.purity_presets())
        self.view.changed()

    def _set_final(self, value):
        if self.item.item_type == P.BUYBACK and value < 0:
            value = -value          # 매입 값은 −로 보이므로 −를 붙여 입력해도 같은 뜻
        self.view.draft.set_item_final(self.item, value)
        self.view.changed()

    def apply(self, no: int, force: bool = False):
        it = self.item
        c = self.view.draft.calc_item(it)
        buy = it.item_type == P.BUYBACK
        self.no.setText(str(no))
        self.type.set_type(it.item_type)
        self.purity.set_choices(it.item_type, it.purity_code)
        self.name.set_value(it.product_name, force)
        self.purity_e4.set_value(it.purity_e4, force)
        self.weight.set_value(it.gold_weight_mg, force)
        self.weight_don.set_value(it.gold_weight_mg, force)
        for k in ("color", "size", "note"):
            getattr(self, k).set_value(getattr(it, k), force)
        self.deduction.set_value(it.deduction, force)
        self.don_adjust.set_value(it.don_adjust, force)
        set_flag(self.don_adjust, "adjusted", it.don_adjust != 0)
        unit = self.view.draft.gold_price_per_don + it.don_adjust
        self.unit_price.setText(f"(시세 {P.fmt_won(max(unit, 0))} 적용)" if it.don_adjust else "")
        show_ded = buy and (it.deduction != 0 or it.purity_code in ("24K_LUMP", "24K_PRODUCT"))
        self.deduction.setVisible(show_ded)
        self.deduction_label.setVisible(show_ded)
        for w in (self.stones_box, self.stone, self.stone_label, self.labor, self.labor_label):
            w.setVisible(not buy)      # 매입에는 보석·공임 칸이 없다
        box = self.stones_box
        if box.item is not it or [r[0] for r in box.rows] != it.stones or \
                any(a is not b for a, b in zip([r[0] for r in box.rows], it.stones)):
            box.set_item(it)           # 보석 줄이 바뀜(추가·삭제·저장 후 다시 읽음) → 다시 그림
        else:
            box.refresh(force)
        self.stone.setToolTip("보석 값 = 보석 합산 합계(자동). 직접 고치면: 보석이 없으면 '보석' 한 줄을 만들고, "
                              "1개면 그 보석의 합산을 고칩니다. 2개 이상이면 보석 목록에서 고치세요.")
        self.stone.set_value(it.stone_price, force)
        self.labor.set_value(it.labor_price, force)
        self.other.set_value(it.other_price, force)
        set_flag(self.other, "adjusted", it.other_price != 0)
        self.gold.setText(P.fmt_won(c.gold))
        self.final_label.setText("= 매입 값" if buy else "= 제품 값")
        set_flag(self.final, "buy", buy)
        self.final.set_value(-c.product if buy else c.product, force)
        self.warn.setText("⚠ " + " · ".join(c.warnings) if c.warnings else "")
        set_flag(self, "buy", buy)
        set_flag(self, "warn", bool(c.warnings))

    def focus_first(self):
        self.name.setFocus()
        self.name.selectAll()


class ChooseCustomerDialog(QDialog):
    """같은 이름의 고객이 이미 있을 때: 기존 고객 선택 또는 새 고객 등록."""
    def __init__(self, parent, name: str, customers: list[dict]):
        super().__init__(parent)
        self.setWindowTitle("고객 선택")
        self.chosen: int | None = None
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"'{name}' 이름의 고객이 이미 있습니다. 같은 고객이면 선택하세요."))
        self.list = QListWidget()
        for c in customers:
            it = QListWidgetItem(f"{c['customer_name']}   {c['phone'] or '(연락처 없음)'}   "
                                 f"최근 주문 {c['last_order_date'] or '-'}   {c['memo'] or ''}")
            it.setData(Qt.UserRole, c["customer_id"])
            self.list.addItem(it)
        self.list.setCurrentRow(0)
        self.list.itemActivated.connect(lambda _: self._pick())
        lay.addWidget(self.list)
        bb = QDialogButtonBox()
        bb.addButton("선택한 고객으로", QDialogButtonBox.AcceptRole).clicked.connect(self._pick)
        bb.addButton("새 고객으로 등록", QDialogButtonBox.ActionRole).clicked.connect(self._new)
        bb.addButton("취소", QDialogButtonBox.RejectRole).clicked.connect(self.reject)
        lay.addWidget(bb)

    def _pick(self):
        it = self.list.currentItem()
        if it:
            self.chosen = it.data(Qt.UserRole)
            self.accept()

    def _new(self):
        self.chosen = 0
        self.accept()


class ReceiptView(QWidget):
    order_opened = Signal(object)     # order_id 또는 None
    dirty_changed = Signal(bool)

    def __init__(self, ctx: AppContext):
        super().__init__()
        self.ctx = ctx
        self.draft = OrderDraft.new(date.today().isoformat())
        self.cards: list[ItemCard] = []
        self._focused_card: ItemCard | None = None
        self._completer_map: dict[str, int] = {}
        self._saving = False
        self._last_dirty = None
        bus = ctx.bus

        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)
        self.paper = QFrame()                         # A5 비율(148:210) 종이 영역
        self.paper.setObjectName("paper")
        self.paper.setStyleSheet("QFrame#paper { background: #fbfcfd; border: 1px solid #b8c0cc; }")
        self.paper.setMaximumWidth(900)
        self.paper.setMinimumWidth(640)
        center = QHBoxLayout()
        center.addStretch(1)
        center.addWidget(self.paper, 10)
        center.addStretch(1)
        outer.addLayout(center, 1)
        lay = QVBoxLayout(self.paper)
        lay.setContentsMargins(14, 10, 14, 10)

        # --- 상단 버튼
        top = QHBoxLayout()
        self.title = QLabel("주문 영수증")
        self.title.setStyleSheet("font-size: 15pt; font-weight: bold")
        top.addWidget(self.title)
        top.addStretch(1)
        self.btn_save = QPushButton("저장 (Ctrl+S)")
        self.btn_save.setObjectName("save")
        self.btn_revert = QPushButton("되돌리기")
        self.btn_revert.setToolTip("저장하지 않은 입력을 버리고 마지막으로 저장한 내용으로 되돌립니다.")
        self.btn_new = QPushButton("새 주문 (Ctrl+N)")
        self.btn_find = QPushButton("주문 찾기 (Ctrl+F)")
        self.btn_pdf = QPushButton("PDF 저장")
        self.btn_delete = QPushButton("주문 삭제")
        for b in (self.btn_save, self.btn_revert, self.btn_new, self.btn_find, self.btn_pdf, self.btn_delete):
            b.setFocusPolicy(Qt.NoFocus)
            top.addWidget(b)
        self.btn_save.clicked.connect(self.save)
        self.btn_revert.clicked.connect(self.revert)
        self.btn_new.clicked.connect(self.new_order)
        self.btn_pdf.clicked.connect(self.save_pdf)
        self.btn_delete.clicked.connect(self.delete_order)
        lay.addLayout(top)

        self.banner = QLabel()
        self.banner.setObjectName("banner")
        self.banner.setWordWrap(True)
        self.banner.hide()
        lay.addWidget(self.banner)

        # --- 주문·고객 정보
        def fe(kind, setter, placeholder=""):
            return FieldEdit(kind, setter, bus, placeholder, emit_saved=False)

        info = QGridLayout()
        info.setHorizontalSpacing(8)
        self.order_no = QLabel()
        self.order_no.setStyleSheet("font-weight:bold")
        self.order_date = fe("date_required", lambda v: self._set_order("order_date", v), "YYYY-MM-DD")
        self.completion = fe("date", lambda v: self._set_order("completion_date", v), "YYYY-MM-DD")
        self.cust_name = fe("text", self._set_customer_name, "고객명 입력 → 목록에서 선택")
        self.phone = fe("text", lambda v: self._set_order("phone", (v or "").strip()), "010-0000-0000")
        self.memo = fe("text", lambda v: self._set_order("memo", v or ""), "고객 비고 (고객마다 저장)")
        self.gold_price = fe("won", lambda v: self._set_order("gold_price_per_don", v), "원 / 1돈")
        self.order_note = fe("text", lambda v: self._set_order("order_note", v or ""), "주문 비고")
        self.btn_change_customer = QToolButton()
        self.btn_change_customer.setText("고객 변경")
        self.btn_change_customer.setToolTip("이 주문을 다른 고객(또는 새 고객)으로 바꿉니다.")
        self.btn_change_customer.setFocusPolicy(Qt.NoFocus)
        self.btn_change_customer.clicked.connect(self.change_customer)
        self.cust_hint = QLabel()
        self.cust_hint.setStyleSheet("color:#777")
        info.addWidget(_label("주문번호"), 0, 0); info.addWidget(self.order_no, 0, 1)
        info.addWidget(_label("주문일"), 0, 2); info.addWidget(self.order_date, 0, 3)
        info.addWidget(_label("완성일"), 0, 4); info.addWidget(self.completion, 0, 5)
        info.addWidget(_label("고객명"), 1, 0)
        nm = QHBoxLayout(); nm.addWidget(self.cust_name, 1); nm.addWidget(self.btn_change_customer)
        info.addLayout(nm, 1, 1, 1, 3)
        info.addWidget(_label("연락처"), 1, 4); info.addWidget(self.phone, 1, 5)
        info.addWidget(self.cust_hint, 2, 1, 1, 5)
        info.addWidget(_label("고객 비고"), 3, 0); info.addWidget(self.memo, 3, 1, 1, 5)
        info.addWidget(_label("순금 시세"), 4, 0); info.addWidget(self.gold_price, 4, 1)
        info.addWidget(_label("원/1돈"), 4, 2)
        info.addWidget(_label("주문 비고"), 4, 3, Qt.AlignRight); info.addWidget(self.order_note, 4, 4, 1, 2)
        lay.addLayout(info)

        # 고객 자동완성
        self._cmodel = QStringListModel()
        self.completer = QCompleter(self._cmodel, self)
        self.completer.setCaseSensitivity(Qt.CaseInsensitive)
        self.completer.setFilterMode(Qt.MatchContains)
        self.completer.setCompletionMode(QCompleter.PopupCompletion)
        self.cust_name.setCompleter(self.completer)
        self.completer.activated[str].connect(self._customer_picked)
        self.cust_name.textEdited.connect(self._update_completer)

        # --- 제품 카드
        bar = QHBoxLayout()
        bar.addWidget(QLabel("<b>제품</b>"))
        bar.addStretch(1)
        self.btn_add_sale = QPushButton("+ 판매 (Ctrl+Enter)")
        self.btn_add_buy = QPushButton("+ 매입 (Ctrl+B)")
        for b in (self.btn_add_sale, self.btn_add_buy):
            b.setFocusPolicy(Qt.NoFocus)
            bar.addWidget(b)
        self.btn_add_sale.clicked.connect(lambda: self.add_item(P.SALE))
        self.btn_add_buy.clicked.connect(lambda: self.add_item(P.BUYBACK))
        lay.addLayout(bar)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.cards_host = QWidget()
        self.cards_lay = QVBoxLayout(self.cards_host)
        self.cards_lay.setContentsMargins(0, 0, 0, 0)
        self.cards_lay.addStretch(1)
        self.scroll.setWidget(self.cards_host)
        lay.addWidget(self.scroll, 1)

        # --- 합계 (항상 보임)
        tot = QFrame()
        tot.setObjectName("totals")
        tg = QGridLayout(tot)
        tg.setContentsMargins(8, 6, 8, 6)
        self.l_sale_w, self.l_buy_w = QLabel(), QLabel()
        self.l_sale, self.l_buy, self.l_sub = QLabel(), QLabel(), QLabel()
        for l in (self.l_sale, self.l_buy, self.l_sub, self.l_sale_w, self.l_buy_w):
            l.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.adjustment = fe("won_signed", lambda v: self._set_order("adjustment", v))
        self.total = fe("won_signed", self._set_total)
        self.total.setObjectName("total")
        self.total.setToolTip("직접 고치면 차액이 최종 기타 값에 자동으로 들어갑니다.")
        self.paid = fe("won", self._set_paid)
        self.full_paid = QCheckBox("완불")
        self.full_paid.setFocusPolicy(Qt.NoFocus)
        self.full_paid.setToolTip("체크 = 완불 처리(입금 금액 = 합계금액)\n체크 해제 = 완불 전 입금 금액으로 되돌림\n"
                                  "(저장을 눌러야 반영)")
        self.full_paid.clicked.connect(self._toggle_full_paid)
        self.l_paid_before = QLabel()
        self.l_paid_before.setStyleSheet("color:#777")
        self.paid.setObjectName("paid")
        self.l_remain = QLabel()
        self.l_remain.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.l_status = QLabel()
        self.l_warn = QLabel()
        self.l_warn.setObjectName("warn")
        tg.addWidget(_label("판매 금중량"), 0, 0); tg.addWidget(self.l_sale_w, 0, 1)
        tg.addWidget(_label("매입 금중량"), 0, 2); tg.addWidget(self.l_buy_w, 0, 3)
        tg.addWidget(_label("판매 합계"), 1, 0); tg.addWidget(self.l_sale, 1, 1)
        tg.addWidget(_label("매입 차감"), 1, 2); tg.addWidget(self.l_buy, 1, 3)
        tg.addWidget(_label("제품 소계"), 2, 0); tg.addWidget(self.l_sub, 2, 1)
        tg.addWidget(_label("최종 기타 값"), 2, 2); tg.addWidget(self.adjustment, 2, 3)
        tg.addWidget(QLabel("<b>합계금액</b>"), 3, 0); tg.addWidget(self.total, 3, 1)
        tg.addWidget(_label("입금 금액"), 3, 2); tg.addWidget(self.paid, 3, 3)
        tg.addWidget(QLabel("<b>남은 금액</b>"), 4, 0); tg.addWidget(self.l_remain, 4, 1)
        st = QHBoxLayout()
        st.addWidget(self.full_paid)
        st.addWidget(self.l_status)
        st.addStretch(1)
        tg.addLayout(st, 4, 2); tg.addWidget(self.l_warn, 4, 3)
        tg.addWidget(self.l_paid_before, 5, 2, 1, 2)
        lay.addWidget(tot)

        for w in (self.order_date, self.completion, self.cust_name, self.phone, self.memo, self.gold_price,
                  self.order_note):
            w.enter_pressed.connect(lambda: QTimer.singleShot(0, self._focus_next_from_header))

        for seq, fn in (("Ctrl+S", self.save),
                        ("Ctrl+Return", lambda: self.add_item(P.SALE)), ("Ctrl+Enter", lambda: self.add_item(P.SALE)),
                        ("Ctrl+B", lambda: self.add_item(P.BUYBACK)),
                        ("Ctrl+Delete", lambda: self._focused_card and self.delete_item(self._focused_card)),
                        ("Alt+Up", lambda: self._focused_card and self.move_item(self._focused_card, -1)),
                        ("Alt+Down", lambda: self._focused_card and self.move_item(self._focused_card, 1))):
            QShortcut(QKeySequence(seq), self, fn, context=Qt.WidgetWithChildrenShortcut)

        bus.order_changed.connect(self._on_db_changed)
        bus.orders_changed.connect(lambda: self._on_db_changed(self.draft.order_id))
        self._set_draft(OrderDraft.new(date.today().isoformat(), ctx.db.latest_gold_price(date.today().isoformat())))

    # ---------- 작업본 표시 ----------
    def _set_draft(self, d: OrderDraft):
        self.draft = d
        self.banner.hide()
        self._rebuild_cards()
        self.render(force=True)
        self.order_opened.emit(d.order_id)

    def _rebuild_cards(self):
        for c in self.cards:
            c.setParent(None)
            c.deleteLater()
        self.cards = []
        self._focused_card = None
        for it in self.draft.items:
            c = ItemCard(self, it)
            c.request_next.connect(self._card_next)
            c.focused.connect(self._card_focused)
            self.cards.append(c)
            self.cards_lay.insertWidget(self.cards_lay.count() - 1, c)

    def render(self, force: bool = False):
        d = self.draft
        self.order_no.setText(d.order_no or "(새 주문 — 저장하면 번호가 생깁니다)")
        self.order_date.set_value(d.order_date, force)
        self.completion.set_value(d.completion_date, force)
        self.cust_name.set_value(d.customer_name, force)
        self.phone.set_value(d.phone, force)
        self.memo.set_value(d.memo, force)
        self.gold_price.set_value(d.gold_price_per_don, force)
        self.order_note.set_value(d.order_note, force)
        if d.customer_id is None:
            self.cust_hint.setText("새 고객으로 저장됩니다 (기존 고객이면 이름 입력 후 목록에서 선택)"
                                   if d.customer_name.strip() else "")
        else:
            changed = d.original is not None and d.original.customer_id == d.customer_id and any(
                getattr(d, k) != getattr(d.original, k) for k in ("customer_name", "phone", "memo"))
            self.cust_hint.setText("기존 고객 · 저장하면 고객 정보(이름·연락처·비고)도 함께 바뀝니다"
                                   if changed else "기존 고객")
        for i, c in enumerate(self.cards, start=1):
            c.apply(i, force)
        self._show_totals(d.totals(), force)
        dirty = d.is_dirty()
        set_flag(self.btn_save, "dirty", dirty)
        self.title.setText("주문 영수증" + ("  · 저장 안 됨" if dirty else ""))
        self.btn_delete.setEnabled(d.order_id is not None)
        if dirty != self._last_dirty:
            self._last_dirty = dirty
            self.dirty_changed.emit(dirty)

    def changed(self):
        self.render()

    def _show_totals(self, t: P.OrderTotals, force=False):
        self.l_sale_w.setText(f"{P.fmt_weight(t.sale_weight_mg)} g ({P.fmt_don(t.sale_weight_mg)}돈)")
        self.l_buy_w.setText(f"{P.fmt_weight(t.buyback_weight_mg)} g ({P.fmt_don(t.buyback_weight_mg)}돈)")
        self.l_sale.setText(P.fmt_won(t.sale_total))
        self.l_buy.setText(("−" if t.buyback_total else "") + P.fmt_won(t.buyback_total))
        self.l_buy.setStyleSheet(f"color:{COLOR_BUY}")
        self.l_sub.setText(P.fmt_won(t.subtotal))
        self.adjustment.set_value(t.adjustment, force)
        set_flag(self.adjustment, "adjusted", t.adjustment != 0)
        self.total.set_value(t.total, force)
        self.paid.set_value(t.paid, force)
        rem = t.remaining
        color = COLOR_REMAIN if rem > 0 else (COLOR_OVERPAID if rem < 0 else COLOR_PAID)
        self.l_remain.setText(f"<span style='font-size:13pt; font-weight:bold; color:{color}'>{P.fmt_won(rem)} 원</span>")
        self.l_status.setText(f"<b style='color:{color}'>[{t.status}]</b>")
        self.full_paid.blockSignals(True)
        self.full_paid.setChecked(t.status == "완불")
        self.full_paid.blockSignals(False)
        before = self.draft.paid_before_full
        self.l_paid_before.setText(f"완불 전 입금 금액 {P.fmt_won(before)}원 (완불 체크 해제 시 복원)"
                                   if before is not None else "")
        self.l_warn.setText(f"⚠ 확인 필요 {t.warning_count}건" if t.warning_count else "")

    def _focus_next_from_header(self):
        w = self.focusWidget()
        if w is self.order_note:
            if self.cards:
                self.cards[0].focus_first()
            else:
                self.add_item(P.SALE)
        else:
            self.focusNextChild()

    # ---------- 작업본 수정 ----------
    def _set_order(self, field, value):
        setattr(self.draft, field, value)
        self.changed()

    def _set_paid(self, value):
        self.draft.set_paid(value)
        self.changed()

    def _toggle_full_paid(self, on: bool):
        try:
            self.draft.set_full_paid(on)
        except ValueError as e:
            self.ctx.bus.message.emit(str(e), True)
            QMessageBox.information(self, "완불", str(e))
        self.render(force=True)

    def _set_total(self, value):
        self.draft.set_total(value)
        self.changed()

    def _set_customer_name(self, name):
        name = (name or "").strip()
        if name in self._completer_map:      # 자동완성 목록에서 고른 경우는 _customer_picked가 처리
            return
        if not name and self.draft.customer_id is not None:
            raise ValueError("고객명은 비워 둘 수 없습니다.")
        self.draft.customer_name = name
        self.changed()

    def _update_completer(self, text: str):
        rows = self.ctx.db.search_customers(text, 30) if text.strip() else []
        self._completer_map = {}
        for c in rows:
            label = f"{c['customer_name']}  ·  {c['phone'] or '연락처 없음'}"
            if label in self._completer_map:
                label += f"  #{c['customer_id']}"
            self._completer_map[label] = c["customer_id"]
        self._cmodel.setStringList(list(self._completer_map))

    def _customer_picked(self, label: str):
        cid = self._completer_map.get(label)
        if cid is not None:
            QTimer.singleShot(0, lambda: self._use_customer(cid))

    def _use_customer(self, cid: int):
        c = self.ctx.db.get_customer(cid)
        d = self.draft
        d.customer_id = cid
        d.customer_name, d.phone, d.memo = c["customer_name"], c["phone"] or "", c["memo"] or ""
        self.render(force=True)
        self.phone.setFocus()

    def change_customer(self):
        d = self.draft
        d.customer_id = None
        d.customer_name, d.phone, d.memo = "", "", ""
        self.render(force=True)
        self.cust_name.setFocus()
        self.ctx.bus.message.emit("고객명을 입력하고 목록에서 고르거나, 새 고객이면 그대로 두고 저장하세요.", False)

    def add_item(self, item_type: str):
        it = self.draft.add_item(item_type, self.ctx.db.purity_presets())
        c = ItemCard(self, it)
        c.request_next.connect(self._card_next)
        c.focused.connect(self._card_focused)
        self.cards.append(c)
        self.cards_lay.insertWidget(self.cards_lay.count() - 1, c)
        self.render()
        QTimer.singleShot(0, lambda: (self.scroll.ensureWidgetVisible(c), c.focus_first()))

    def _card_next(self, card: ItemCard):
        i = self.cards.index(card)
        if i + 1 < len(self.cards):
            self.cards[i + 1].focus_first()
        else:
            self.add_item(card.item.item_type)

    def _card_focused(self, card: ItemCard):
        self._focused_card = card

    def delete_item(self, card: ItemCard):
        it = card.item
        if not it.is_empty() and QMessageBox.question(
                self, "제품 삭제", f"'{it.product_name or '(제품명 없음)'}' 제품을 삭제할까요?\n(저장을 눌러야 반영됩니다)") \
                != QMessageBox.Yes:
            return
        self.draft.items.remove(it)
        self.cards.remove(card)
        card.setParent(None)
        card.deleteLater()
        if self._focused_card is card:
            self._focused_card = None
        self.render()

    def move_item(self, card: ItemCard, delta: int):
        self.draft.move(card.item, delta)
        self.cards.sort(key=lambda c: self.draft.items.index(c.item))
        for i, c in enumerate(self.cards):
            self.cards_lay.insertWidget(i, c)
        self.render()
        card.focus_first()

    # ---------- 저장 / 열기 ----------
    def _commit_focused_field(self):
        """입력 중이던 칸(Enter를 아직 안 누른 칸)도 작업본에 반영."""
        w = self.focusWidget()
        if isinstance(w, FieldEdit):
            w._commit()
            return not w.property("error")
        return True

    def save(self) -> bool:
        if not self._commit_focused_field():
            QMessageBox.warning(self, "저장 안 됨", "빨간 칸의 값을 고친 뒤 저장하세요.")
            return False
        d, db = self.draft, self.ctx.db
        if not d.customer_name.strip():
            QMessageBox.warning(self, "저장 안 됨", "고객명을 입력하세요.")
            self.cust_name.setFocus()
            return False
        if d.customer_id is None:                 # 같은 이름의 기존 고객이 있으면 확인
            same = [c for c in db.search_customers(d.customer_name.strip(), 50)
                    if c["customer_name"] == d.customer_name.strip()]
            if same:
                dlg = ChooseCustomerDialog(self, d.customer_name.strip(), same)
                if dlg.exec() != QDialog.Accepted:
                    return False
                if dlg.chosen:
                    c = db.get_customer(dlg.chosen)
                    d.customer_id = dlg.chosen
                    d.phone = d.phone or c["phone"] or ""
                    d.memo = d.memo or c["memo"] or ""
        force = False
        while True:
            self._saving = True
            try:
                db.save_draft(d, force=force)
                break
            except ConcurrencyError:
                answer = self._ask_conflict()
                if answer == "overwrite":
                    force = True
                    continue
                if answer == "reload":
                    self._reload_from_db()
                return False
            except Exception as e:
                QMessageBox.critical(self, "저장 실패", f"저장하지 못했습니다. 아무것도 바뀌지 않았습니다.\n\n{e}")
                return False
            finally:
                self._saving = False
        for c in [c for c in self.cards if c.item not in self.draft.items]:   # 저장 안 된 빈 카드만 정리
            self.cards.remove(c)
            if self._focused_card is c:
                self._focused_card = None
            c.setParent(None)
            c.deleteLater()
        self.render(force=True)
        self.banner.hide()
        self.order_opened.emit(d.order_id)
        self.ctx.bus.orders_changed.emit()
        self.ctx.bus.saved.emit()
        self.ctx.bus.message.emit(f"저장했습니다: {d.order_no} {d.customer_name}", False)
        return True

    def _ask_conflict(self) -> str:
        box = QMessageBox(self)
        box.setWindowTitle("다른 화면에서 바뀜")
        box.setText("이 주문이 그사이 거래 목록에서 바뀌었습니다.\n\n"
                    "• 덮어쓰기: 영수증에서 내가 고친 칸만 저장합니다(다른 칸은 목록에서 고친 값 유지).\n"
                    "• 다시 불러오기: 영수증에서 입력한 내용을 버리고 지금 저장된 내용을 엽니다.")
        b_over = box.addButton("덮어쓰기", QMessageBox.AcceptRole)
        b_reload = box.addButton("다시 불러오기", QMessageBox.DestructiveRole)
        box.addButton("취소", QMessageBox.RejectRole)
        box.exec()
        return {b_over: "overwrite", b_reload: "reload"}.get(box.clickedButton(), "cancel")

    def maybe_save(self) -> bool:
        """저장 안 된 입력이 있으면 물어본다. 계속 진행해도 되면 True."""
        self._commit_focused_field()
        if not self.draft.is_dirty():
            return True
        r = QMessageBox.question(self, "저장하지 않은 입력",
                                 "영수증에 저장하지 않은 입력이 있습니다. 저장할까요?",
                                 QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Save)
        if r == QMessageBox.Save:
            return self.save()
        return r == QMessageBox.Discard

    def new_order(self):
        if not self.maybe_save():
            return
        today = date.today().isoformat()
        self._set_draft(OrderDraft.new(today, self.ctx.db.latest_gold_price(today)))
        self.cust_name.setFocus()

    def open_order(self, order_id: int) -> bool:
        if order_id == self.draft.order_id and not self.draft.is_dirty():
            self._reload_from_db()
            return True
        if not self.maybe_save():
            return False
        self._set_draft(OrderDraft.from_loaded(self.ctx.db.load_order(order_id)))
        return True

    def _reload_from_db(self):
        oid = self.draft.order_id
        if oid is None:
            today = date.today().isoformat()
            self._set_draft(OrderDraft.new(today, self.ctx.db.latest_gold_price(today)))
            return
        try:
            self._set_draft(OrderDraft.from_loaded(self.ctx.db.load_order(oid)))
        except ValueError:
            self.ctx.bus.message.emit("열려 있던 주문이 삭제되었습니다.", True)
            self._set_draft(OrderDraft.new(date.today().isoformat()))

    def revert(self):
        if self.draft.is_dirty() and QMessageBox.question(
                self, "되돌리기", "저장하지 않은 입력을 모두 버릴까요?") != QMessageBox.Yes:
            return
        self._reload_from_db()

    def _on_db_changed(self, oid):
        """다른 화면(거래 목록)에서 DB가 바뀌었을 때."""
        if self._saving or self.ctx.closed or oid is None or oid != self.draft.order_id:
            return
        ver = self.ctx.db.order_version(oid)
        if ver == self.draft.version:
            return
        if not self.draft.is_dirty():
            QTimer.singleShot(0, self._reload_from_db)
        else:
            self.banner.setText("⚠ 거래 목록에서 이 주문이 바뀌었습니다. [저장]하면 영수증에서 고친 칸만 덮어쓰고, "
                                "[되돌리기]를 누르면 바뀐 내용을 불러옵니다.")
            self.banner.show()

    def delete_order(self):
        d = self.draft
        if d.order_id is None:
            return
        if QMessageBox.question(self, "주문 삭제",
                                f"{d.order_no} {d.customer_name} 주문을 삭제할까요?\n"
                                "삭제한 내용은 변경 기록에 남습니다.") != QMessageBox.Yes:
            return
        self.ctx.db.delete_order(d.order_id)
        self.ctx.bus.orders_changed.emit()
        self.ctx.bus.saved.emit()
        today = date.today().isoformat()
        self._set_draft(OrderDraft.new(today, self.ctx.db.latest_gold_price(today)))

    # ---------- PDF ----------
    def save_pdf(self) -> Path | None:
        self._commit_focused_field()
        if self.draft.is_dirty() or self.draft.order_id is None:
            if QMessageBox.question(self, "PDF 저장", "PDF는 저장된 내용으로 만듭니다. 먼저 저장할까요?") \
                    != QMessageBox.Yes or not self.save():
                return None
        from .pdf_export import save_receipt_pdf
        data = self.ctx.db.load_order(self.draft.order_id)
        o = data["order"]
        safe = "".join(ch for ch in o["customer_name"] if ch not in '\\/:*?"<>|')
        dest = self.ctx.paths.pdf / f"영수증_{o['order_no']}_{safe}.pdf"
        out = save_receipt_pdf(data, dest, self.ctx.settings["store_name"] or "")
        self.ctx.bus.message.emit(f"PDF 저장: {out}", False)
        return out
