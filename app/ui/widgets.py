"""공용 입력 위젯과 앱 공통 객체.

FieldEdit: 입력을 마치면(Enter·Tab·다른 칸 클릭) 바로 저장하는 입력 칸.
  - 잘못된 값은 저장하지 않고 빨간 테두리 + 이유 표시. Esc를 누르면 저장된 값으로 되돌아간다.
  - 다른 화면에서 값이 바뀌어도, 지금 입력 중인 칸은 덮어쓰지 않는다.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Callable

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QComboBox, QLineEdit

from app.core import pricing as P

# ---------- 색 ----------
COLOR_BUY = "#b03a2e"
COLOR_PRODUCT = "#1f5fa8"
COLOR_TOTAL = "#0b3d75"
COLOR_PAID = "#1e7d32"
COLOR_REMAIN = "#c62828"
COLOR_OVERPAID = "#e65100"
COLOR_WARN_BG = "#fff3c4"
COLOR_ADJUSTED_BG = "#efe3fb"     # 기타 값·최종 기타 값이 0이 아닐 때
COLOR_AUTO_BG = "#f2f4f7"         # 자동 계산 칸
COLOR_ORDER_BG = "#e9edf2"        # 주문·고객 단위 칸


class DataBus(QObject):
    """화면 간 변경 알림. 저장이 끝난 뒤에 한 번씩만 보낸다."""
    order_changed = Signal(int)       # order_id
    orders_changed = Signal()         # 주문 추가·삭제, 복원 등 전체 갱신
    message = Signal(str, bool)       # (문구, 오류 여부)
    saved = Signal()                  # 저장 성공(상태줄의 '마지막 저장' 시각 갱신)


class AppContext:
    """화면들이 함께 쓰는 객체. 복원 후 DB가 다시 열려도 ctx.db만 바꾸면 된다."""
    def __init__(self, db, paths, settings):
        self.db = db
        self.paths = paths
        self.settings = settings
        self.bus = DataBus()
        self.closed = False          # 종료 중이면 화면 갱신을 하지 않는다


# ---------- 값 변환 ----------

def parse_date_text(text: str) -> str | None:
    """'2026-11-11', '20261111', '2026.11.11', '11/11', '11-11'(올해) → 'YYYY-MM-DD'. 빈 값은 None."""
    t = (text or "").strip()
    if not t:
        return None
    if re.fullmatch(r"\d{8}", t):
        t = f"{t[:4]}-{t[4:6]}-{t[6:]}"
    parts = re.split(r"[-./ ]+", t)
    try:
        if len(parts) == 3:
            y, m, d = (int(x) for x in parts)
            if y < 100:
                y += 2000
        elif len(parts) == 2:
            y, (m, d) = date.today().year, (int(x) for x in parts)
        else:
            raise ValueError
        return date(y, m, d).isoformat()
    except ValueError:
        raise ValueError(f"날짜를 읽을 수 없습니다: {text} (예: 2026-11-11, 20261111, 11/11)") from None


def fmt(kind: str, v) -> str:
    if v is None:
        return ""
    if kind in ("won", "won_signed", "won_opt"):
        return P.fmt_won(v)
    if kind == "weight":
        return P.fmt_weight(v)
    if kind == "don":
        return P.fmt_don(v)
    if kind == "purity":
        return P.fmt_purity(v)
    return str(v)


def parse(kind: str, text: str):
    if kind == "won":
        return P.parse_won(text)
    if kind == "won_signed":
        return P.parse_won(text, allow_negative=True)
    if kind == "weight":
        return P.parse_weight_g(text)
    if kind == "don":
        return P.parse_weight_don(text)
    if kind == "won_opt":            # 빈칸 허용 금액(빈칸 = None)
        return None if not (text or "").strip() else P.parse_won(text)
    if kind == "qty_opt":            # 빈칸 허용 수량(정수)
        t = (text or "").strip().replace(",", "")
        if not t:
            return None
        if not t.isdigit():
            raise ValueError(f"수량은 0 이상의 정수로 입력하세요: {text}")
        return int(t)
    if kind == "purity":
        if not (text or "").strip():
            raise ValueError("순도를 입력하세요.")
        return P.parse_purity(text)
    if kind == "date":
        return parse_date_text(text)
    if kind == "date_required":
        v = parse_date_text(text)
        if v is None:
            raise ValueError("날짜를 입력하세요.")
        return v
    return text


# ---------- 입력 칸 ----------

class FieldEdit(QLineEdit):
    enter_pressed = Signal()

    def __init__(self, kind: str = "text", save: Callable | None = None, bus: DataBus | None = None,
                 placeholder: str = "", parent=None, emit_saved: bool = True):
        super().__init__(parent)
        self.kind = kind
        self.emit_saved = emit_saved     # False: 화면 작업본에만 반영(영수증) → '마지막 저장' 표시 안 함
        self._save = save
        self._bus = bus
        self._shown = ""
        self._value = None
        if kind in ("won", "won_signed", "won_opt", "qty_opt", "weight", "don", "purity"):
            self.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        if placeholder:
            self.setPlaceholderText(placeholder)
        self.editingFinished.connect(self._commit)

    def set_save(self, save: Callable | None):
        self._save = save

    def value(self):
        return self._value

    def set_value(self, v, force: bool = False) -> None:
        """DB 값을 표시. 사용자가 이 칸을 입력 중이면(포커스 + 변경됨) 덮어쓰지 않는다."""
        self._value = v
        text = fmt(self.kind, v)
        if not force and self.hasFocus() and self.text() != self._shown:
            self._shown = text
            return
        self._shown = text
        self.blockSignals(True)
        self.setText(text)
        self.blockSignals(False)
        self._set_error(None)

    def _set_error(self, msg: str | None):
        self.setProperty("error", bool(msg))
        self.setToolTip(msg or "")
        self.style().unpolish(self)
        self.style().polish(self)

    def _commit(self):
        if self.text() == self._shown or self._save is None:
            return
        try:
            v = parse(self.kind, self.text())
            self._save(v)
        except (ValueError, RuntimeError) as e:
            self._set_error(str(e))
            if self._bus:
                self._bus.message.emit(str(e), True)
            return
        except Exception as e:      # DB 제약 위반 등
            self._set_error(f"저장하지 못했습니다: {e}")
            if self._bus:
                self._bus.message.emit(f"저장하지 못했습니다: {e}", True)
            return
        self._value = v
        self._shown = fmt(self.kind, v)
        self.blockSignals(True)
        self.setText(self._shown)
        self.blockSignals(False)
        self._set_error(None)
        if self._bus and self.emit_saved:
            self._bus.saved.emit()

    def keyPressEvent(self, e: QKeyEvent):
        if e.key() == Qt.Key_Escape:
            self.setText(self._shown)
            self._set_error(None)
            return
        if e.key() in (Qt.Key_Return, Qt.Key_Enter) and not (e.modifiers() & Qt.ControlModifier):
            self._commit()
            if not self.property("error"):
                self.enter_pressed.emit()
            return
        super().keyPressEvent(e)


class TypeCombo(QComboBox):
    """판매/매입 선택. 1 = 판매, 2 = 매입 키로도 고를 수 있다."""
    def __init__(self, parent=None):
        super().__init__(parent)
        for t in (P.SALE, P.BUYBACK):
            self.addItem(P.TYPE_LABELS[t], t)

    def set_type(self, t: str):
        self.blockSignals(True)
        self.setCurrentIndex(self.findData(t))
        self.blockSignals(False)

    def keyPressEvent(self, e: QKeyEvent):
        m = {Qt.Key_1: 0, Qt.Key_2: 1}
        if e.key() in m:
            self.setCurrentIndex(m[e.key()])
            self.activated.emit(m[e.key()])
            return
        super().keyPressEvent(e)


PURITY_KEYS = {
    P.SALE: {Qt.Key_1: "14K", Qt.Key_8: "18K", Qt.Key_2: "24K", Qt.Key_0: "OTHER"},
    P.BUYBACK: {Qt.Key_1: "14K", Qt.Key_8: "18K", Qt.Key_2: "24K_LUMP", Qt.Key_3: "24K_PRODUCT",
                Qt.Key_4: "24K_BAR", Qt.Key_0: "OTHER"},
}


class PurityCombo(QComboBox):
    """순도 종류 선택. 숫자키: 1=14K 8=18K 2=순금(매입: 2=덩어리 3=제품 4=골드바) 0=기타."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self._type = None

    def set_choices(self, item_type: str, code: str):
        self.blockSignals(True)
        if item_type != self._type:
            self.clear()
            for c in P.PURITY_CHOICES[item_type]:
                self.addItem(P.PURITY_LABELS[c], c)
            self._type = item_type
        self.setCurrentIndex(self.findData(code))
        self.blockSignals(False)

    def keyPressEvent(self, e: QKeyEvent):
        code = PURITY_KEYS.get(self._type, {}).get(e.key())
        if code:
            i = self.findData(code)
            self.setCurrentIndex(i)
            self.activated.emit(i)
            return
        super().keyPressEvent(e)


STYLE = f"""
QLineEdit[error="true"] {{ border: 2px solid #d32f2f; background: #fdecea; }}
QLineEdit[readOnly="true"] {{ background: {COLOR_AUTO_BG}; }}
QFrame#card {{ border: 1px solid #c5ccd6; border-radius: 6px; background: white; }}
QFrame#card[buy="true"] {{ border-color: #e0a19a; background: #fff8f7; }}
QFrame#card[warn="true"] {{ background: {COLOR_WARN_BG}; }}
QLabel#warn {{ color: #8a5a00; }}
QLabel.money {{ font-weight: bold; }}
QFrame#totals {{ border-top: 2px solid #6b7a8f; background: #f7f9fb; }}
QPushButton#save {{ font-weight: bold; padding: 4px 14px; }}
QPushButton#save[dirty="true"] {{ background: #1f5fa8; color: white; }}
QLabel#banner {{ background: #fff3c4; color: #6d4c00; padding: 4px 8px; border: 1px solid #e6c65c; }}
QLineEdit#final {{ font-weight: bold; color: {COLOR_PRODUCT}; }}
QLineEdit#final[buy="true"] {{ color: {COLOR_BUY}; }}
QLineEdit#total {{ font-weight: bold; color: {COLOR_TOTAL}; font-size: 13pt; }}
QLineEdit#paid {{ color: {COLOR_PAID}; font-weight: bold; }}
QLineEdit[adjusted="true"] {{ background: {COLOR_ADJUSTED_BG}; }}
"""


def set_flag(w, name: str, on: bool):
    if bool(w.property(name)) != on:
        w.setProperty(name, on)
        w.style().unpolish(w)
        w.style().polish(w)
