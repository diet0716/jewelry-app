"""메인 창: 탭 2개(전체 거래 목록 / 주문 영수증), 메뉴(백업·복원·설정), 상태줄."""
from __future__ import annotations

import os
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path

from PySide6.QtCore import QByteArray, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QGridLayout, QInputDialog,
                               QLabel, QLineEdit, QMainWindow, QMessageBox, QSpinBox, QTabWidget, QVBoxLayout)

from app.core import backup as B
from app.core import pricing as P
from app.core.db import Database
from app.core.draft import OrderDraft

from app.version import VERSION

from .list_view import ListView
from .receipt_view import ReceiptView
from .widgets import AppContext, FieldEdit


class PresetDialog(QDialog):
    """순도·해리·1돈당 조정 기본값 보기/고치기. 고친 값은 바로 저장된다."""
    def __init__(self, ctx: AppContext, parent=None):
        super().__init__(parent)
        self.setWindowTitle("순도 · 해리 · 1돈당 조정 기본값")
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("순도 종류를 고르면 아래 값이 제품에 자동으로 들어갑니다.\n"
                             "• 순도·해리: 제품 칸에서 직접 고쳐도 여기 값이 바뀝니다(최근 입력값 기억).\n"
                             "• 1돈당 조정: 여기서만 바뀝니다. 제품 칸에서 고친 값은 그 제품에만 적용됩니다.\n"
                             "  예) 1돈당 해리 5,000원을 빼려면 −5000, 1돈당 3,000원을 더하려면 3000\n"
                             "이미 입력한 지난 주문의 금액은 바뀌지 않습니다."))
        g = QGridLayout()
        for c, t in enumerate(("구분", "순도 종류", "순도", "해리(제품당, 원)", "1돈당 조정(원, +/−)")):
            g.addWidget(QLabel(f"<b>{t}</b>"), 0, c)
        presets = ctx.db.purity_presets()
        r = 1
        for t in (P.SALE, P.BUYBACK):
            for code in P.PURITY_CHOICES[t]:
                e4, ded, adj = presets[(t, code)]
                g.addWidget(QLabel(P.TYPE_LABELS[t]), r, 0)
                g.addWidget(QLabel(P.PURITY_LABELS[code]), r, 1)
                pe = FieldEdit("purity", None, ctx.bus)
                de = FieldEdit("won", None, ctx.bus)
                ae = FieldEdit("won_signed", None, ctx.bus)
                pe.set_value(e4, True)
                de.set_value(ded, True)
                ae.set_value(adj, True)
                pe.set_save(lambda v, t=t, code=code, de=de: ctx.db.set_preset(t, code, v, de.value()))
                de.set_save(lambda v, t=t, code=code, pe=pe: ctx.db.set_preset(t, code, pe.value(), v))
                ae.set_save(lambda v, t=t, code=code, pe=pe, de=de:
                            ctx.db.set_preset(t, code, pe.value(), de.value(), v))
                g.addWidget(pe, r, 2)
                g.addWidget(de, r, 3)
                g.addWidget(ae, r, 4)
                r += 1
        lay.addLayout(g)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.accept)
        bb.accepted.connect(self.accept)
        lay.addWidget(bb)


class MainWindow(QMainWindow):
    def __init__(self, ctx: AppContext):
        super().__init__()
        self.ctx = ctx
        self.setWindowTitle(f"귀금속 거래관리 v{VERSION}")
        self.tabs = QTabWidget()
        self.list_view = ListView(ctx)
        self.receipt_view = ReceiptView(ctx)
        self.tabs.addTab(self.list_view, "전체 거래 목록 (F2)")
        self.tabs.addTab(self.receipt_view, "주문 영수증 (F3)")
        self.setCentralWidget(self.tabs)

        self.list_view.open_order.connect(self.open_order)
        self.list_view.new_order.connect(self.new_order)
        self.receipt_view.btn_find.clicked.connect(self.find_order)
        self.receipt_view.order_opened.connect(lambda _: self._update_tab_title())
        self.receipt_view.dirty_changed.connect(lambda _: self._update_tab_title())

        QShortcut(QKeySequence("F2"), self, lambda: self.tabs.setCurrentIndex(0))
        QShortcut(QKeySequence("F3"), self, lambda: self.tabs.setCurrentIndex(1))
        QShortcut(QKeySequence("Ctrl+N"), self, self.new_order)
        QShortcut(QKeySequence("Ctrl+F"), self, self.find_order)

        from .update_ui import UpdateManager
        self.updater = UpdateManager(self)
        self._build_menu()
        if self.ctx.settings["auto_update_check"] and "--selftest" not in sys.argv:
            QTimer.singleShot(4000, lambda: self.updater.check(manual=False))
        self.status_saved = QLabel()
        self.status_backup = QLabel()
        self.statusBar().addPermanentWidget(self.status_backup)
        self.statusBar().addPermanentWidget(self.status_saved)
        ctx.bus.message.connect(self._message)
        ctx.bus.saved.connect(lambda: self.status_saved.setText(f"마지막 저장 {datetime.now():%H:%M:%S} ✔"))
        self._update_backup_label()

        geo = ctx.settings["window_geometry"]
        if geo:
            self.restoreGeometry(QByteArray.fromBase64(geo.encode()))
        else:
            self.resize(1400, 860)

    # ---------- 메뉴 ----------
    def _build_menu(self):
        m = self.menuBar().addMenu("파일")
        a = self._act(m, "데이터 저장(세이브)…", self.save_data_file)
        a.setShortcut(QKeySequence("Ctrl+Shift+S"))
        self._act(m, "데이터 불러오기…", self.load_data_file)
        m.addSeparator()
        self._act(m, "지금 백업(backup 폴더)", self.backup_now)
        m.addSeparator()
        self._act(m, "백업 폴더 열기", lambda: self._open_folder(self.ctx.paths.backup))
        self._act(m, "PDF 폴더 열기", lambda: self._open_folder(self.ctx.paths.pdf))
        self._act(m, "엑셀 폴더 열기", lambda: self._open_folder(self.ctx.paths.excel))
        self._act(m, "JPG 폴더 열기", lambda: self._open_folder(self.ctx.paths.jpg))
        m.addSeparator()
        self._act(m, "종료", self.close)
        s = self.menuBar().addMenu("설정")
        self._act(s, "순도 · 해리 · 1돈당 조정 기본값…", lambda: PresetDialog(self.ctx, self).exec())
        self._act(s, "매장 이름(PDF 머리글)…", self.set_store_name)
        self._act(s, "글자 크기…", self.set_font_size)
        self._act(s, "업데이트 설정…", self.update_settings)
        a = self._act(s, "켤 때 새 버전 확인", self._toggle_auto_update)
        a.setCheckable(True)
        a.setChecked(bool(self.ctx.settings["auto_update_check"]))
        h = self.menuBar().addMenu("도움말")
        self._act(h, "백업 안내", self.backup_help)
        self._act(h, "단축키", self.shortcut_help)
        self._act(h, "업데이트 확인", lambda: self.updater.check(manual=True))
        self._act(h, "프로그램 정보", self.about)

    def _act(self, menu, text, fn):
        a = QAction(text, self)
        a.triggered.connect(fn)
        menu.addAction(a)
        return a

    def _message(self, text: str, error: bool):
        self.statusBar().setStyleSheet("color:#c62828; font-weight:bold" if error else "")
        self.statusBar().showMessage(text, 10000 if error else 6000)

    def _open_folder(self, path: Path):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    # ---------- 주문 ----------
    def open_order(self, oid: int):
        self.tabs.setCurrentIndex(1)
        self.receipt_view.open_order(oid)

    def new_order(self):
        self.tabs.setCurrentIndex(1)
        self.receipt_view.new_order()

    def _update_tab_title(self):
        d = self.receipt_view.draft
        title = "주문 영수증 (F3)" + (f" — {d.order_no}" if d.order_no else " — 새 주문")
        self.tabs.setTabText(1, title + (" *" if d.is_dirty() else ""))

    def find_order(self):
        from PySide6.QtWidgets import QListWidget, QListWidgetItem
        dlg = QDialog(self)
        dlg.setWindowTitle("주문 찾기")
        dlg.resize(760, 480)
        lay = QVBoxLayout(dlg)
        q = QLineEdit()
        q.setPlaceholderText("고객명 · 연락처 · 주문번호 · 제품명")
        lst = QListWidget()
        lay.addWidget(q)
        lay.addWidget(lst)

        def fill():
            lst.clear()
            for o in self.ctx.db.list_orders(q.text(), 300):
                it = QListWidgetItem(f"{o['order_no']}   {o['order_date']}   {o['customer_name']}   {o['phone'] or ''}"
                                     f"   제품 {o['item_count']}개   합계 {P.fmt_won(o['total'])}   "
                                     f"남은 {P.fmt_won(o['remaining'])}   {o['status']}")
                it.setData(Qt.UserRole, o["order_id"])
                lst.addItem(it)
            lst.setCurrentRow(0)

        def pick(*_):
            it = lst.currentItem()
            if it:
                dlg.accept()
                self.open_order(it.data(Qt.UserRole))

        q.textChanged.connect(lambda _: fill())
        q.returnPressed.connect(pick)
        lst.itemActivated.connect(pick)
        fill()
        dlg.exec()

    # ---------- 백업 ----------
    def _update_backup_label(self):
        b = B.list_backups(self.ctx.paths.backup)
        self.status_backup.setText(f"최근 백업 {b[0][0]:%m-%d %H:%M}" if b else "백업 없음")

    def backup_now(self):
        try:
            p = B.make_backup(self.ctx.db, self.ctx.paths.backup, "manual")
        except Exception as e:
            QMessageBox.critical(self, "백업 실패", str(e))
            return
        self._update_backup_label()
        self.ctx.bus.message.emit(f"백업 완료: {p.name}", False)

    def save_data_file(self):
        """세이브 파일 저장: 위치·이름을 골라 데이터 전체를 파일 하나로."""
        start = self.ctx.settings["last_save_dir"] or self.ctx.settings["last_external_backup_dir"] or ""
        default = str(Path(start) / B.save_name()) if start else B.save_name()
        f, _ = QFileDialog.getSaveFileName(self, "데이터 저장(세이브) — USB 등 저장할 곳 선택", default,
                                           "거래 데이터 (*.jdb)")
        if not f:
            return
        try:
            out = B.save_data_file(self.ctx.db, Path(f))
        except Exception as e:
            QMessageBox.critical(self, "저장 실패", str(e))
            return
        self.ctx.settings["last_save_dir"] = str(out.parent)
        self.ctx.settings.save()
        QMessageBox.information(self, "저장 완료", f"데이터를 저장했습니다.\n{out}\n\n"
                                              "다른 PC나 나중에 [파일 → 데이터 불러오기]로 열 수 있습니다.")

    def load_data_file(self):
        """세이브 파일(또는 backup 폴더의 백업) 불러오기. 바꾸기 전 현재 데이터는 자동 백업."""
        if not self.receipt_view.maybe_save():
            return
        start = self.ctx.settings["last_save_dir"] or str(self.ctx.paths.backup)
        f, _ = QFileDialog.getOpenFileName(self, "불러올 데이터 파일 선택", start,
                                           "거래 데이터·백업 (*.jdb *.db);;모든 파일 (*.*)")
        if not f:
            return
        ok, msg = B.check_file(Path(f))
        if not ok:
            QMessageBox.critical(self, "불러올 수 없음", msg)
            return
        if QMessageBox.question(self, "데이터 불러오기",
                                f"{Path(f).name}\n{msg}\n\n지금 데이터를 이 파일의 내용으로 바꿀까요?\n"
                                "바꾸기 전의 현재 데이터는 backup 폴더에 자동으로 저장됩니다.") != QMessageBox.Yes:
            return
        safety = self._replace_data(Path(f))
        if safety:
            QMessageBox.information(self, "불러오기 완료",
                                    f"불러왔습니다.\n바꾸기 전 데이터: backup\\{safety.name}")

    def _replace_data(self, src: Path):
        self.ctx.db.close()
        try:
            safety = B.restore(self.ctx.paths.db, src, self.ctx.paths.backup)
        except Exception as e:
            QMessageBox.critical(self, "불러오기 실패", f"{e}\n현재 데이터는 바뀌지 않았습니다.")
            safety = None
        self.ctx.db = Database(self.ctx.paths.db)          # 예전 버전 파일이면 여기서 자동 업그레이드
        today = date.today().isoformat()
        self.receipt_view._set_draft(OrderDraft.new(today, self.ctx.db.latest_gold_price(today)))
        self.ctx.bus.orders_changed.emit()
        self._update_backup_label()
        return safety

    def backup_help(self):
        QMessageBox.information(self, "백업 안내",
                                "• 프로그램은 하루 첫 실행 때와 종료할 때 자동으로 백업합니다(backup 폴더).\n"
                                "• backup 폴더는 프로그램과 같은 디스크에 있으므로, 디스크가 고장 나면 함께 잃을 수 있습니다.\n"
                                "• 일주일에 한 번 이상 '파일 → 데이터 저장(세이브)'으로 USB에 저장해 주세요.\n"
                                "• PC를 바꿀 때는 프로그램을 종료한 뒤 프로그램 폴더 전체를 복사하면 됩니다.\n"
                                "• 고객 연락처가 들어 있으므로 USB와 백업 파일은 안전한 곳에 보관하세요.")

    def update_settings(self):
        from app import build_info
        dlg = QDialog(self)
        dlg.setWindowTitle("업데이트 설정")
        form = QFormLayout(dlg)
        repo = QLineEdit(self.ctx.settings["update_repo"] or "")
        repo.setPlaceholderText(build_info.UPDATE_REPO or "아이디/jewelry-app")
        token = QLineEdit(self.ctx.settings["update_token"] or "")
        token.setEchoMode(QLineEdit.Password)
        token.setPlaceholderText("공개 저장소면 비워 두세요")
        form.addRow(QLabel("보통은 둘 다 비워 두면 됩니다(설치 파일에 저장소가 정해져 있음).\n"
                           "비공개 저장소라면 GitHub에서 만든 '읽기 전용 토큰'을 붙여 넣으세요."))
        form.addRow("GitHub 저장소", repo)
        form.addRow("읽기 전용 토큰", token)
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        form.addRow(bb)
        if dlg.exec() == QDialog.Accepted:
            self.ctx.settings["update_repo"] = repo.text().strip()
            self.ctx.settings["update_token"] = token.text().strip()
            self.ctx.settings.save()
            self.updater.check(manual=True)

    def _toggle_auto_update(self, on: bool):
        self.ctx.settings["auto_update_check"] = on
        self.ctx.settings.save()

    def about(self):
        db = self.ctx.db
        schema = db.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0]
        n_orders = db.conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
        n_customers = db.conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0]
        QMessageBox.information(self, "프로그램 정보",
                                f"귀금속 거래관리 v{VERSION}\n데이터 구조 버전 {schema}\n\n"
                                f"프로그램 폴더: {self.ctx.paths.root}\n데이터 파일: {self.ctx.paths.db}\n"
                                f"고객 {n_customers:,}명 · 주문 {n_orders:,}건")

    def shortcut_help(self):
        QMessageBox.information(self, "단축키",
                                "F2 전체 거래 목록 · F3 주문 영수증\nCtrl+N 새 주문 · Ctrl+F 주문 찾기\n"
                                "Ctrl+Enter 판매 제품 추가 · Ctrl+B 매입 제품 추가\n"
                                "Ctrl+Del 제품 삭제 · Alt+↑/↓ 제품 순서 이동\n"
                                "Enter 다음 칸(입력 저장) · Esc 입력 취소\n"
                                "구분 칸: 1 판매 · 2 매입\n"
                                "순도 칸: 1 14K · 8 18K · 2 순금(매입: 2 덩어리 · 3 제품 · 4 골드바) · 0 기타")

    # ---------- 설정 ----------
    def set_store_name(self):
        name, ok = QInputDialog.getText(self, "매장 이름", "PDF 영수증 맨 위에 넣을 매장 이름:",
                                        text=self.ctx.settings["store_name"] or "")
        if ok:
            self.ctx.settings["store_name"] = name.strip()
            self.ctx.settings.save()

    def set_font_size(self):
        size, ok = QInputDialog.getInt(self, "글자 크기", "글자 크기(pt):", self.ctx.settings["font_size"], 9, 18)
        if ok:
            self.ctx.settings["font_size"] = size
            self.ctx.settings.save()
            f = self.font()
            f.setPointSize(size)
            from PySide6.QtWidgets import QApplication
            QApplication.instance().setFont(f)

    # ---------- 종료 ----------
    def closeEvent(self, e):
        if not self.ctx.closed and not self.receipt_view.maybe_save():
            e.ignore()              # 취소 → 종료하지 않음
            return
        s = self.ctx.settings
        s["window_geometry"] = bytes(self.saveGeometry().toBase64()).decode()
        try:
            s.save()
        except OSError:
            pass
        try:
            B.make_backup(self.ctx.db, self.ctx.paths.backup, "exit")
            B.prune(self.ctx.paths.backup, s["backup_keep_days"], s["backup_keep_months"])
        except Exception as ex:
            QMessageBox.warning(self, "백업 실패", f"종료 백업을 하지 못했습니다: {ex}")
        self.ctx.closed = True
        self.ctx.db.close()
        super().closeEvent(e)
