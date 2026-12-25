"""전체 거래 목록 화면 (제품 1개 = 1행, 칸을 고치면 바로 저장)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

from PySide6.QtCore import QAbstractTableModel, QDate, QModelIndex, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QBrush, QColor, QFont
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDateEdit, QHBoxLayout, QHeaderView,
                               QLabel, QLineEdit, QMenu, QMessageBox, QPushButton, QStyledItemDelegate, QTableView,
                               QVBoxLayout, QWidget)

from app.core import pricing as P

from .widgets import (COLOR_AUTO_BG, COLOR_BUY, COLOR_ORDER_BG, COLOR_OVERPAID, COLOR_PAID, COLOR_PRODUCT,
                      COLOR_REMAIN, COLOR_TOTAL, COLOR_WARN_BG, COLOR_ADJUSTED_BG, AppContext, fmt, parse)


@dataclass(frozen=True)
class Col:
    key: str            # list_rows의 키
    title: str
    kind: str           # text / won / won_signed / weight / purity / date / date_required / type / purity_code
    scope: str          # item / order / customer / final / total / auto
    first_only: bool = False     # 주문의 첫 행에만 표시
    sale_only: bool = False      # 매입 행에서는 '—'
    field: str | None = None     # DB 필드 이름(키와 다를 때)


COLUMNS = [
    # 사용자가 정한 순서
    Col("order_date", "주문일", "date_required", "order"),
    Col("customer_name", "고객명", "text", "customer"),
    Col("customer_memo", "고객 비고", "text", "customer", field="memo"),
    Col("order_note", "주문 비고", "text", "order", first_only=True),
    Col("item_type", "구분", "type", "item"),
    Col("color", "색상", "text", "item"),
    Col("size", "사이즈", "text", "item"),
    Col("gemstone", "보석", "stones", "stones", sale_only=True),       # 요약 표시, 더블클릭 → 보석 세부 목록 창
    Col("stone_price", "보석 값", "won", "item", sale_only=True),
    Col("gold_weight_mg", "금중량(g)", "weight", "item"),
    Col("gold_weight_don", "금중량(돈)", "don", "item", field="gold_weight_mg"),
    Col("order_gold_price", "금 시세", "won", "order", first_only=True, field="gold_price_per_don"),
    Col("don_adjust", "1돈당 조정", "won_signed", "item"),
    Col("gold_value", "금 값", "won", "auto"),
    Col("labor_price", "공임", "won", "item", sale_only=True),
    Col("other_price", "기타 값", "won_signed", "item"),
    Col("product_value", "제품 값", "won_signed", "final"),
    Col("sale_weight_mg", "합계 금중량(g)", "weight", "auto", first_only=True),
    Col("sale_weight_don", "합계 금중량(돈)", "don", "auto", first_only=True, field="sale_weight_mg"),
    Col("subtotal", "제품 소계", "won_signed", "auto", first_only=True),
    Col("total", "합계금액", "won_signed", "total", first_only=True),
    Col("paid_amount", "입금 금액", "won", "order", first_only=True),
    Col("remaining", "남은 금액", "won_signed", "auto", first_only=True),
    Col("status", "완불", "text", "auto", first_only=True),
    Col("phone", "연락처", "text", "customer"),
    Col("completion_date", "완성일", "date", "order"),
    Col("note", "비고", "text", "item"),
    Col("order_no", "주문번호", "text", "auto"),
    # 순서 목록에 없던 열(뒤쪽에 둠, 머리글 오른쪽 클릭으로 숨기기 가능)
    Col("product_name", "제품명", "text", "item"),
    Col("purity_code", "순도", "purity_code", "item"),
    Col("purity_e4", "적용순도", "purity", "item"),
    Col("deduction", "해리", "won", "item"),
    Col("adjustment", "최종 기타 값", "won_signed", "order", first_only=True),
]
KEY_INDEX = {c.key: i for i, c in enumerate(COLUMNS)}


class TxModel(QAbstractTableModel):
    def __init__(self, ctx: AppContext):
        super().__init__()
        self.ctx = ctx
        self.rows: list[dict] = []
        self.first: list[bool] = []
        self.band: list[int] = []

    def set_rows(self, rows: list[dict]):
        self.beginResetModel()
        self.rows = rows
        self.first, self.band = [], []
        prev, b = None, -1
        for r in rows:
            f = r["order_id"] != prev
            if f:
                b += 1
            self.first.append(f)
            self.band.append(b)
            prev = r["order_id"]
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole:
            return COLUMNS[section].title if orientation == Qt.Horizontal else str(section + 1)
        return None

    # ----- 표시 -----
    def _hidden(self, row: int, col: Col) -> bool:
        r = self.rows[row]
        if col.first_only and not self.first[row]:
            return True
        if col.scope in ("item", "final") and r.get("item_id") is None:
            return True
        return False

    def _na(self, row: int, col: Col) -> bool:
        return col.sale_only and self.rows[row].get("item_type") == P.BUYBACK

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        row, col = index.row(), COLUMNS[index.column()]
        r = self.rows[row]
        v = r[col.key] if col.key in r else r.get(col.field)    # 돈 열은 g 값(mg)을 그대로 씀
        buy = r.get("item_type") == P.BUYBACK
        if role == Qt.DisplayRole:
            if self._hidden(row, col):
                return ""
            if self._na(row, col):
                return "—"
            if col.kind == "type":
                return P.TYPE_LABELS.get(v, "")
            if col.kind == "purity_code":
                return P.PURITY_LABELS.get(v, "")
            if col.key == "product_value" and buy and v is not None:
                return ("−" if v else "") + P.fmt_won(v)
            return fmt(col.kind, v) if v is not None else ""
        if role == Qt.EditRole:
            if col.key == "product_value" and buy:
                return fmt(col.kind, v)
            return v if col.kind in ("type", "purity_code") else fmt(col.kind, v)
        if role == Qt.TextAlignmentRole:
            if col.kind in ("won", "won_signed", "weight", "don", "purity"):
                return int(Qt.AlignRight | Qt.AlignVCenter)
            return int(Qt.AlignLeft | Qt.AlignVCenter)
        if role == Qt.ForegroundRole:
            if col.key == "remaining" and v is not None:
                return QBrush(QColor(COLOR_REMAIN if v > 0 else (COLOR_OVERPAID if v < 0 else "#888")))
            if col.key == "status" and v:
                return QBrush(QColor({"완불": COLOR_PAID, "미완불": COLOR_REMAIN}.get(v, COLOR_OVERPAID)))
            if col.key == "total":
                return QBrush(QColor(COLOR_TOTAL))
            if col.key == "paid_amount":
                return QBrush(QColor(COLOR_PAID))
            if buy:
                return QBrush(QColor(COLOR_BUY))
            if col.key == "product_value":
                return QBrush(QColor(COLOR_PRODUCT))
        if role == Qt.FontRole and col.key in ("total", "product_value", "remaining"):
            f = QFont()
            f.setBold(True)
            return f
        if role == Qt.BackgroundRole:
            if r.get("item_id") is not None and (r.get("warn_no_gold_price") or r.get("warn_deduction")
                                                 or r.get("warn_negative") or r.get("warn_unit_price")):
                return QBrush(QColor(COLOR_WARN_BG))
            if col.key in ("other_price", "adjustment", "don_adjust") and v and not self._hidden(row, col):
                return QBrush(QColor(COLOR_ADJUSTED_BG))
            if col.scope == "auto":
                return QBrush(QColor(COLOR_AUTO_BG))
            if col.scope in ("order", "customer", "total"):
                return QBrush(QColor(COLOR_ORDER_BG))
            if self.band[row] % 2:
                return QBrush(QColor("#f7fafd"))
        if role == Qt.CheckStateRole and col.key == "status" and not self._hidden(row, col):
            return Qt.Checked if r["remaining"] == 0 else Qt.Unchecked
        if role == Qt.ToolTipRole and col.key in ("gemstone", "stone_price") and r.get("stones"):
            lines = [f"{s['stone_name'] or '보석'}  "
                     f"{P.fmt_won(s['unit_price']) if s['unit_price'] is not None else '-'} × "
                     f"{s['quantity'] if s['quantity'] is not None else '-'} = {P.fmt_won(s['total'])}"
                     for s in r["stones"]]
            return "\n".join(lines + [f"합계 {P.fmt_won(r['stone_price'])}", "(보석 칸 더블클릭 = 보석 목록 고치기)"])
        if role == Qt.ToolTipRole and col.key == "gemstone" and r.get("item_id") and r.get("item_type") == P.SALE:
            return "더블클릭해서 보석(보석명·가격·수량·합산)을 입력하세요."
        if role == Qt.ToolTipRole:
            if col.key == "status":
                before = r.get("paid_before_full")
                return ("체크 = 완불 처리(입금 금액 = 합계금액)\n체크 해제 = 완불 전 입금 금액"
                        + (f"({P.fmt_won(before)}원)으로 되돌림" if before is not None else "으로 되돌림"))
            if col.key == "paid_amount" and r.get("paid_before_full") is not None:
                return f"완불 처리됨 · 완불 전 입금 금액 {P.fmt_won(r['paid_before_full'])}원 (완불 체크 해제 시 복원)"
            if col.key == "product_value":
                return "직접 고치면 차액이 기타 값에 자동으로 들어갑니다."
            if col.key == "total":
                return "직접 고치면 차액이 최종 기타 값에 자동으로 들어갑니다."
            if col.scope in ("order",):
                return "주문 전체 값: 같은 주문의 모든 행에 적용됩니다."
            if col.scope == "customer":
                return "고객 정보: 이 고객의 모든 주문에 적용됩니다."
        return None

    def flags(self, index):
        base = Qt.ItemIsEnabled | Qt.ItemIsSelectable
        row, col = index.row(), COLUMNS[index.column()]
        if col.key == "status" and not self._hidden(row, col):
            return base | Qt.ItemIsUserCheckable
        if col.scope in ("auto", "stones") or self._hidden(row, col) or self._na(row, col):
            return base               # 보석 칸은 더블클릭하면 보석 목록 창이 열린다
        return base | Qt.ItemIsEditable

    # ----- 저장 -----
    def setData(self, index, value, role=Qt.EditRole):
        if role == Qt.CheckStateRole and COLUMNS[index.column()].key == "status":
            on = value in (Qt.Checked, Qt.Checked.value, 2)
            return self.toggle_full_paid(index.row(), on)
        if role != Qt.EditRole:
            return False
        row, col = index.row(), COLUMNS[index.column()]
        r = self.rows[row]
        db, bus = self.ctx.db, self.ctx.bus
        try:
            if col.kind in ("type", "purity_code"):
                v = value
            else:
                if str(value) == str(self.data(index, Qt.EditRole)):
                    return False
                v = parse(col.kind, str(value))
            field = col.field or col.key
            if col.scope == "item":
                db.update_item(r["item_id"], field, v)
            elif col.scope == "final":
                if r.get("item_type") == P.BUYBACK and v < 0:
                    v = -v
                db.set_item_final(r["item_id"], v)
            elif col.scope == "order":
                db.update_order(r["order_id"], field, v)
            elif col.scope == "total":
                db.set_order_total(r["order_id"], v)
            elif col.scope == "customer":
                db.update_customer(r["customer_id"], field, v)
        except Exception as e:
            msg = str(e)
            if col.key == "stone_price" and "2개 이상" in msg:
                msg += " (보석 칸을 더블클릭)"
            bus.message.emit(msg, True)
            return False
        bus.saved.emit()
        if col.scope == "customer":
            bus.orders_changed.emit()
        else:
            bus.order_changed.emit(r["order_id"])
        return True


    def toggle_full_paid(self, row: int, on: bool) -> bool:
        r = self.rows[row]
        bus = self.ctx.bus
        try:
            before = r["paid_amount"]
            paid = self.ctx.db.set_full_paid(r["order_id"], on)
        except Exception as e:
            bus.message.emit(str(e), True)
            return False
        bus.message.emit(f"{r['order_no']} {r['customer_name']}: "
                         f"{'완불 처리' if on else '완불 취소'} · 입금 {P.fmt_won(before)} → {P.fmt_won(paid)}원", False)
        bus.saved.emit()
        bus.order_changed.emit(r["order_id"])
        return True


class ChoiceDelegate(QStyledItemDelegate):
    """구분 / 순도 칸: 목록에서 고르면 바로 저장."""
    def createEditor(self, parent, option, index):
        col = COLUMNS[index.column()]
        if col.kind not in ("type", "purity_code"):
            return super().createEditor(parent, option, index)
        cb = QComboBox(parent)
        r = index.model().rows[index.row()]
        if col.kind == "type":
            for t in (P.SALE, P.BUYBACK):
                cb.addItem(P.TYPE_LABELS[t], t)
        else:
            for c in P.PURITY_CHOICES[r["item_type"]]:
                cb.addItem(P.PURITY_LABELS[c], c)
        cb.activated.connect(lambda _: (self.commitData.emit(cb), self.closeEditor.emit(cb)))
        return cb

    def setEditorData(self, editor, index):
        if isinstance(editor, QComboBox):
            editor.setCurrentIndex(editor.findData(index.data(Qt.EditRole)))
            editor.showPopup()
        else:
            super().setEditorData(editor, index)

    def setModelData(self, editor, model, index):
        if isinstance(editor, QComboBox):
            if editor.currentData() != index.data(Qt.EditRole):
                model.setData(index, editor.currentData())
        else:
            super().setModelData(editor, model, index)


class ListView(QWidget):
    open_order = Signal(int)
    new_order = Signal()

    def __init__(self, ctx: AppContext):
        super().__init__()
        self.ctx = ctx
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)

        f1 = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("검색: 고객명 · 연락처 · 제품명 · 주문번호")
        self.search.setClearButtonEnabled(True)
        self.use_period = QCheckBox("기간")
        self.d_from, self.d_to = QDateEdit(), QDateEdit()
        for d in (self.d_from, self.d_to):
            d.setCalendarPopup(True)
            d.setDisplayFormat("yyyy-MM-dd")
        today = QDate.currentDate()
        self.d_from.setDate(QDate(today.year(), today.month(), 1))
        self.d_to.setDate(today)
        b_today, b_month, b_all = QPushButton("오늘"), QPushButton("이번 달"), QPushButton("전체")
        self.unpaid = QCheckBox("미완불만")
        self.warn_only = QCheckBox("확인 필요만")
        f1.addWidget(self.search, 2)
        for w in (self.use_period, self.d_from, QLabel("~"), self.d_to, b_today, b_month, b_all, self.unpaid,
                  self.warn_only):
            f1.addWidget(w)
        lay.addLayout(f1)

        f2 = QHBoxLayout()
        self.btn_new = QPushButton("신규 주문 (Ctrl+N)")
        self.btn_open = QPushButton("주문 열기 (Enter)")
        self.btn_delete = QPushButton("주문 삭제")
        self.btn_full = QPushButton("완불 처리 / 취소")
        self.btn_full.setToolTip("선택한 주문을 완불로 바꿉니다(입금 = 합계금액). 이미 완불이면 완불 전 입금 금액으로 되돌립니다.")
        self.btn_excel = QPushButton("엑셀 내보내기")
        self.btn_pdf = QPushButton("PDF 저장 (A4)")
        self.btn_jpg = QPushButton("JPG 저장 (휴대폰용)")
        self.btn_jpg.setToolTip("지금 검색된 주문들을 휴대폰에서 보기 좋은 카드 이미지로 저장합니다.\n"
                                "파일 이름: 주문영수증_연월일_시분초.jpg (길면 여러 장)")
        for b in (self.btn_new, self.btn_open, self.btn_full, self.btn_delete, self.btn_excel, self.btn_pdf,
                  self.btn_jpg):
            f2.addWidget(b)
        f2.addStretch(1)
        self.summary = QLabel()
        f2.addWidget(self.summary)
        lay.addLayout(f2)

        self.model = TxModel(ctx)
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setItemDelegate(ChoiceDelegate(self.table))
        self.table.setSelectionBehavior(QAbstractItemView.SelectItems)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed
                                   | QAbstractItemView.AnyKeyPressed)
        self.table.verticalHeader().setDefaultSectionSize(24)
        self.table.verticalHeader().setVisible(False)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.Interactive)
        hh.setContextMenuPolicy(Qt.CustomContextMenu)
        hh.customContextMenuRequested.connect(self._header_menu)
        hh.sectionResized.connect(self._remember_width)
        self.table.doubleClicked.connect(self._double_clicked)
        lay.addWidget(self.table, 1)
        hint = QLabel("칸을 고치고 Enter → 바로 저장 · 회색 칸 = 주문/고객 전체 값 · 제품 값·합계금액을 고치면 차액이 기타 값으로 · "
                      "주문번호/금 값 칸을 더블클릭하면 영수증 열기 · 머리글 오른쪽 클릭 = 열 숨기기")
        hint.setStyleSheet("color:#666")
        lay.addWidget(hint)

        self._apply_column_settings()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self.reload)
        self.search.textChanged.connect(lambda _: self._timer.start())
        for w in (self.use_period, self.unpaid, self.warn_only):
            w.toggled.connect(lambda _: self.reload())
        for d in (self.d_from, self.d_to):
            d.dateChanged.connect(lambda _: self.use_period.isChecked() and self.reload())
        b_today.clicked.connect(lambda: self._period(today, today))
        b_month.clicked.connect(lambda: self._period(QDate(today.year(), today.month(), 1), today))
        b_all.clicked.connect(lambda: self.use_period.setChecked(False))
        self.btn_new.clicked.connect(self.new_order.emit)
        self.btn_open.clicked.connect(self._open_current)
        self.btn_delete.clicked.connect(self._delete_current)
        self.btn_full.clicked.connect(self._toggle_full_current)
        self.btn_excel.clicked.connect(self.export_excel)
        self.btn_pdf.clicked.connect(self.export_pdf)
        self.btn_jpg.clicked.connect(self.export_jpg)
        ctx.bus.order_changed.connect(lambda _: self._schedule())
        ctx.bus.orders_changed.connect(self._schedule)
        self.reload()

    # ---------- 열 설정 ----------
    def _apply_column_settings(self):
        hidden = set(self.ctx.settings["list_hidden_columns"] or [])
        widths = self.ctx.settings["list_column_widths"] or {}
        defaults = {"gemstone": 170, "product_name": 150, "customer_memo": 160, "order_note": 140, "note": 120, "phone": 115,
                    "order_no": 105, "order_date": 92, "completion_date": 92}
        for i, c in enumerate(COLUMNS):
            self.table.setColumnHidden(i, c.key in hidden)
            self.table.setColumnWidth(i, int(widths.get(c.key, defaults.get(c.key, 82))))

    def _remember_width(self, i, _old, new):
        w = dict(self.ctx.settings["list_column_widths"] or {})
        w[COLUMNS[i].key] = new
        self.ctx.settings["list_column_widths"] = w

    def _header_menu(self, pos):
        menu = QMenu(self)
        hidden = set(self.ctx.settings["list_hidden_columns"] or [])
        for i, c in enumerate(COLUMNS):
            a = QAction(c.title, menu, checkable=True)
            a.setChecked(c.key not in hidden)
            a.toggled.connect(lambda on, k=c.key, i=i: self._toggle_col(k, i, on))
            menu.addAction(a)
        menu.exec(self.table.horizontalHeader().mapToGlobal(pos))

    def _toggle_col(self, key, i, on):
        hidden = set(self.ctx.settings["list_hidden_columns"] or [])
        (hidden.discard if on else hidden.add)(key)
        self.ctx.settings["list_hidden_columns"] = sorted(hidden)
        self.table.setColumnHidden(i, not on)

    # ---------- 조회 ----------
    def _period(self, a: QDate, b: QDate):
        self.d_from.setDate(a)
        self.d_to.setDate(b)
        self.use_period.setChecked(True)
        self.reload()

    def _schedule(self):
        if not self._timer.isActive():
            self._timer.start()

    def condition_text(self) -> str:
        parts = []
        if self.use_period.isChecked():
            parts.append(f"{self.d_from.date().toString('yyyy-MM-dd')} ~ {self.d_to.date().toString('yyyy-MM-dd')}")
        else:
            parts.append("전체 기간")
        if self.search.text().strip():
            parts.append(f"검색 '{self.search.text().strip()}'")
        if self.unpaid.isChecked():
            parts.append("미완불만")
        if self.warn_only.isChecked():
            parts.append("확인 필요만")
        return " · ".join(parts)

    def current_rows(self) -> list[dict]:
        per = self.use_period.isChecked()
        rows = self.ctx.db.list_rows(self.search.text(),
                                     self.d_from.date().toString("yyyy-MM-dd") if per else None,
                                     self.d_to.date().toString("yyyy-MM-dd") if per else None,
                                     self.unpaid.isChecked())
        if self.warn_only.isChecked():
            rows = [r for r in rows if r["warning_count"]]
        return rows

    def reload(self):
        if self.ctx.closed:
            return
        if self.table.state() == QAbstractItemView.EditingState:
            self._timer.start()           # 편집 중이면 끝난 뒤에 다시 읽는다
            return
        cur = self.table.currentIndex()
        key = None
        if cur.isValid() and cur.row() < len(self.model.rows):
            r = self.model.rows[cur.row()]
            key = (r["order_id"], r.get("item_id"), cur.column())
        scroll = self.table.verticalScrollBar().value()
        rows = self.current_rows()
        self.model.set_rows(rows)
        if key:
            for i, r in enumerate(rows):
                if (r["order_id"], r.get("item_id")) == key[:2]:
                    self.table.setCurrentIndex(self.model.index(i, key[2]))
                    break
        self.table.verticalScrollBar().setValue(scroll)
        orders = {r["order_id"]: r for r in rows}
        tot = sum(r["total"] for r in orders.values())
        rem = sum(r["remaining"] for r in orders.values())
        self.summary.setText(f"주문 {len(orders):,}건 · 제품 {sum(1 for r in rows if r.get('item_id')):,}개 · "
                             f"합계금액 {P.fmt_won(tot)}원 · 남은 금액 <b style='color:{COLOR_REMAIN}'>"
                             f"{P.fmt_won(rem)}</b>원")

    # ---------- 동작 ----------
    def _current_order(self) -> int | None:
        cur = self.table.currentIndex()
        if not cur.isValid():
            return None
        return self.model.rows[cur.row()]["order_id"]

    def _double_clicked(self, index):
        if COLUMNS[index.column()].kind == "stones" and self._can_edit_stones(index.row()):
            self.edit_stones(index.row())
        elif not (self.model.flags(index) & Qt.ItemIsEditable):
            self.open_order.emit(self.model.rows[index.row()]["order_id"])

    def _can_edit_stones(self, row: int) -> bool:
        r = self.model.rows[row]
        return r.get("item_id") is not None and r.get("item_type") == P.SALE

    def edit_stones(self, row: int) -> bool:
        from .stone_editor import StoneDialog
        r = self.model.rows[row]
        title = f"{r['order_no']} {r['customer_name']} · {r.get('product_name') or '(제품명 없음)'}"
        dlg = StoneDialog(self, title, r.get("stones") or [], self.ctx.bus)
        if dlg.exec() != StoneDialog.Accepted:
            return False
        try:
            self.ctx.db.set_item_stones(r["item_id"], dlg.result_stones())
        except Exception as e:
            self.ctx.bus.message.emit(str(e), True)
            return False
        self.ctx.bus.saved.emit()
        self.ctx.bus.order_changed.emit(r["order_id"])
        self.ctx.bus.message.emit(f"보석 저장: {title}", False)
        return True

    def _open_current(self):
        oid = self._current_order()
        if oid:
            self.open_order.emit(oid)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter) and self.table.hasFocus() and \
                self.table.state() != QAbstractItemView.EditingState:
            idx = self.table.currentIndex()
            if idx.isValid() and COLUMNS[idx.column()].kind == "stones" and self._can_edit_stones(idx.row()):
                self.edit_stones(idx.row())
                return
            if idx.isValid() and not (self.model.flags(idx) & Qt.ItemIsEditable):
                self._open_current()
                return
        super().keyPressEvent(e)

    def _toggle_full_current(self):
        cur = self.table.currentIndex()
        if not cur.isValid():
            self.ctx.bus.message.emit("완불로 바꿀 주문을 먼저 고르세요.", True)
            return
        oid = self.model.rows[cur.row()]["order_id"]
        row = next(i for i, r in enumerate(self.model.rows) if r["order_id"] == oid)   # 주문의 첫 행
        self.model.toggle_full_paid(row, self.model.rows[row]["remaining"] != 0)

    def _delete_current(self):
        oid = self._current_order()
        if not oid:
            return
        d = self.ctx.db.load_order(oid)
        o = d["order"]
        if QMessageBox.question(self, "주문 삭제",
                                f"{o['order_no']} {o['customer_name']} 주문(제품 {len(d['items'])}개)을 삭제할까요?\n"
                                "삭제한 내용은 변경 기록에 남습니다.") != QMessageBox.Yes:
            return
        self.ctx.db.delete_order(oid)
        self.ctx.bus.orders_changed.emit()
        self.ctx.bus.saved.emit()

    def export_excel(self):
        from app.core.excel_export import export_rows
        dest = self.ctx.paths.excel / f"거래목록_{datetime.now():%Y%m%d_%H%M%S}.xlsx"
        try:
            out = export_rows(self.current_rows(), dest)
        except Exception as e:
            self.ctx.bus.message.emit(f"엑셀 저장 실패: {e}", True)
            return None
        self.ctx.bus.message.emit(f"엑셀 저장: {out}", False)
        return out

    def export_jpg(self):
        from .jpg_export import export_orders_jpg
        rows = self.current_rows()
        if not rows:
            self.ctx.bus.message.emit("저장할 주문이 없습니다. 검색 조건을 확인하세요.", True)
            return []
        try:
            out = export_orders_jpg(rows, self.ctx.paths.jpg, self.condition_text(),
                                    self.ctx.settings["store_name"] or "")
        except Exception as e:
            self.ctx.bus.message.emit(f"JPG 저장 실패: {e}", True)
            return []
        names = ", ".join(p.name for p in out)
        self.ctx.bus.message.emit(f"JPG {len(out)}장 저장: {names}", False)
        return out

    def export_pdf(self):
        from .pdf_export import save_list_pdf
        dest = self.ctx.paths.pdf / f"거래목록_{datetime.now():%Y%m%d_%H%M%S}.pdf"
        try:
            out = save_list_pdf(self.current_rows(), dest, self.condition_text())
        except Exception as e:
            self.ctx.bus.message.emit(f"PDF 저장 실패: {e}", True)
            return None
        self.ctx.bus.message.emit(f"PDF 저장: {out}", False)
        return out
