"""화면 자동 테스트: 실제 키 입력으로 영수증을 작성하고 [저장] 전후의 DB를 확인."""
import os
from datetime import date

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from app.core import pricing as P
from app.core.db import Database
from app.paths import app_paths
from app.settings import Settings
from app.ui.list_view import KEY_INDEX
from app.ui.main_window import MainWindow
from app.ui.widgets import STYLE, AppContext


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(STYLE)
    return app


@pytest.fixture
def answers(monkeypatch):
    """확인 창에 자동으로 답한다. answers.append(QMessageBox.Save) 처럼 순서대로 넣는다."""
    class Answers(list):
        pass
    queue = Answers()
    asked = []

    def question(parent, title, text, *args, **kw):
        asked.append(title)
        return queue.pop(0) if queue else QMessageBox.Yes
    monkeypatch.setattr(QMessageBox, "question", staticmethod(question))
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: asked.append(a[1])))
    monkeypatch.setattr(QMessageBox, "critical", staticmethod(lambda *a, **k: asked.append(a[1])))
    queue.asked = asked
    return queue


@pytest.fixture
def win(qapp, tmp_path, answers):
    paths = app_paths(tmp_path)
    ctx = AppContext(Database(paths.db), paths, Settings(paths.settings))
    w = MainWindow(ctx)
    w.resize(1400, 900)
    w.show()
    w.tabs.setCurrentIndex(1)        # 영수증 탭(단축키는 보이는 화면에서만 동작)
    qapp.processEvents()
    yield w
    answers.append(QMessageBox.Discard)
    w.close()


def pump(n=5):
    for _ in range(n):
        QApplication.processEvents()


def type_into(w, text, enter=True):
    """키 입력 흉내. Qt 테스트 도구는 한글 키 입력을 못 하므로 한글은 글자를 넣고 Enter만 실제 키로 누른다."""
    w.setFocus()
    w.selectAll()
    if text.isascii():
        QTest.keyClicks(w, text)
    else:
        w.setText(text)
    if enter:
        QTest.keyClick(w, Qt.Key_Return)
    pump()


def counts(db):
    return tuple(db.conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                 for t in ("customers", "orders", "order_items"))


def save(rv):
    """Ctrl+S를 지금 입력 중인 칸에서 누른다(실제 키보드와 같은 경로)."""
    w = QApplication.focusWidget()
    QTest.keyClick(w if w is not None and rv.isAncestorOf(w) else rv.cust_name, Qt.Key_S, Qt.ControlModifier)
    pump()


def test_nothing_saved_until_save_button(win):
    rv, db = win.receipt_view, win.ctx.db
    win.new_order(); pump()
    type_into(rv.cust_name, "김철수")
    type_into(rv.phone, "010-1234-5678")
    type_into(rv.memo, "반지 호수 13")
    type_into(rv.gold_price, "500,000")
    rv.add_item(P.SALE); pump()
    card = rv.cards[0]
    type_into(card.name, "18K 반지")
    card.purity.setFocus()
    QTest.keyClick(card.purity, Qt.Key_8)            # 숫자키 8 → 18K
    pump()
    type_into(card.weight, "3.75")
    type_into(card.stone, "50000")
    type_into(card.labor, "30000")
    assert card.final.text() == "495,000"
    type_into(card.final, "490000")                  # 제품 값 직접 수정 → 기타 값 -5,000, Enter → 다음 카드 생성
    assert card.other.text() == "-5,000" and len(rv.cards) == 2
    assert counts(db) == (0, 0, 0)                   # 아직 아무것도 저장 안 됨
    assert rv.draft.is_dirty() and win.tabs.tabText(1).endswith("*")
    save(rv)
    assert counts(db) == (1, 1, 1)                   # 빈 두 번째 카드는 저장 안 됨
    o = db.load_order(rv.draft.order_id)
    assert o["items"][0]["other_price"] == -5_000 and o["totals"]["total"] == 490_000
    assert o["order"]["customer_memo"] == "반지 호수 13" and o["order"]["order_no"] == date.today().strftime("%Y%m%d") + "-001"
    assert len(rv.cards) == 1 and not rv.draft.is_dirty() and not win.tabs.tabText(1).endswith("*")
    # 다시 고치고 저장해도 거래가 늘어나지 않음
    type_into(card.labor, "40000")
    save(rv); save(rv)
    assert counts(db) == (1, 1, 1)
    assert db.load_order(rv.draft.order_id)["items"][0]["labor_price"] == 40_000


def test_buyback_and_total_then_save(win):
    rv, db = win.receipt_view, win.ctx.db
    type_into(rv.cust_name, "이몽룡")
    type_into(rv.gold_price, "500000")
    rv.add_item(P.BUYBACK); pump()
    buy = rv.cards[0]
    assert not buy.stone.isVisible() and not buy.labor.isVisible() and not buy.stones_box.isVisible()
    buy.purity.setFocus()
    QTest.keyClick(buy.purity, Qt.Key_3)             # 순금 제품 → 해리 20,000
    pump()
    type_into(buy.weight, "3.75")
    assert buy.final.text() == "-480,000"
    type_into(rv.total, "-500000")
    assert rv.adjustment.text() == "-20,000"
    save(rv)
    t = db.load_order(rv.draft.order_id)["totals"]
    assert (t["buyback_total"], t["adjustment"], t["total"]) == (480_000, -20_000, -500_000)


def test_unsaved_prompt_when_leaving(win, answers):
    rv, db = win.receipt_view, win.ctx.db
    type_into(rv.cust_name, "버릴손님")
    answers.append(QMessageBox.Cancel)
    win.new_order(); pump()
    assert rv.draft.customer_name == "버릴손님"          # 취소 → 그대로
    answers.append(QMessageBox.Discard)
    win.new_order(); pump()
    assert rv.draft.customer_name == "" and counts(db) == (0, 0, 0)
    type_into(rv.cust_name, "저장손님")
    answers.append(QMessageBox.Save)
    win.new_order(); pump()
    assert counts(db)[:2] == (1, 1)


def test_invalid_input_blocks_save(win):
    rv, db = win.receipt_view, win.ctx.db
    type_into(rv.cust_name, "홍길동")
    type_into(rv.gold_price, "오십만")
    assert rv.gold_price.property("error") is True
    rv.gold_price.setFocus()
    save(rv)
    assert counts(db) == (0, 0, 0)
    QTest.keyClick(rv.gold_price, Qt.Key_Escape)
    assert rv.gold_price.text() == "0" and not rv.gold_price.property("error")


def test_list_edit_and_receipt_sync(win, monkeypatch):
    rv, lv, db = win.receipt_view, win.list_view, win.ctx.db
    type_into(rv.cust_name, "박민수")
    type_into(rv.gold_price, "500000")
    rv.add_item(P.SALE); pump()
    type_into(rv.cards[0].weight, "3.75")            # 14K 0.65 → 325,000
    save(rv)
    oid = rv.draft.order_id
    lv.reload()
    m = lv.model
    row = next(i for i, r in enumerate(m.rows) if r["order_id"] == oid)
    assert m.data(m.index(row, KEY_INDEX["product_value"])) == "325,000"
    # 영수증에 저장 안 한 입력이 없으면 → 목록 수정이 영수증에 바로 반영
    assert m.setData(m.index(row, KEY_INDEX["order_gold_price"]), "600,000")
    pump(10)
    assert rv.gold_price.text() == "600,000" and rv.cards[0].final.text() == "390,000"
    # 영수증에서 고치는 중(저장 전)에 목록에서 수정 → 안내 표시, 저장 시 확인
    type_into(rv.cards[0].labor, "10000")
    lv.reload()
    row = next(i for i, r in enumerate(m.rows) if r["order_id"] == oid)
    assert m.setData(m.index(row, KEY_INDEX["paid_amount"]), "100,000")
    pump(10)
    assert rv.banner.isVisible()
    monkeypatch.setattr(rv, "_ask_conflict", lambda: "overwrite")
    save(rv)
    o = db.load_order(oid)
    assert o["items"][0]["labor_price"] == 10_000 and o["totals"]["paid_amount"] == 100_000   # 둘 다 유지
    assert not rv.banner.isVisible()
    # 매입 행은 목록에서도 보석 값 편집 불가
    rv.add_item(P.BUYBACK); pump()
    type_into(rv.cards[1].weight, "1")
    save(rv)
    lv.reload()
    brow = next(i for i, r in enumerate(m.rows) if r.get("item_type") == P.BUYBACK)
    assert not (m.flags(m.index(brow, KEY_INDEX["stone_price"])) & Qt.ItemIsEditable)
    assert not m.setData(m.index(row, KEY_INDEX["gold_weight_mg"]), "abc")


def test_existing_customer_autocomplete(win):
    rv, db = win.receipt_view, win.ctx.db
    cid = db.create_customer("박영희", "010-5555-6666", "목걸이 선호")
    win.new_order(); pump()
    rv.cust_name.setFocus()
    rv.cust_name.setText("영희")
    rv.cust_name.textEdited.emit("영희")
    pump()
    rv._customer_picked(next(iter(rv._completer_map)))
    pump(10)
    assert rv.draft.customer_id == cid and rv.phone.text() == "010-5555-6666" and rv.memo.text() == "목걸이 선호"
    save(rv)
    assert counts(db)[:2] == (1, 1)


def test_same_name_new_customer_asks(win, monkeypatch):
    rv, db = win.receipt_view, win.ctx.db
    cid = db.create_customer("김철수", "010-1111-2222")
    from app.ui import receipt_view as R

    class Pick:
        def __init__(self, *a): self.chosen = cid
        def exec(self): return R.QDialog.Accepted
    monkeypatch.setattr(R, "ChooseCustomerDialog", Pick)
    type_into(rv.cust_name, "김철수")                 # 목록에서 고르지 않고 이름만 입력
    save(rv)
    assert counts(db)[:2] == (1, 1) and rv.draft.customer_id == cid and rv.phone.text() == "010-1111-2222"


def test_pdf_and_exports(win):
    rv = win.receipt_view
    type_into(rv.cust_name, "피디에프")
    out = rv.save_pdf()                              # 저장 전 → 먼저 저장(자동 '예') 후 PDF
    assert out.exists() and out.parent == win.ctx.paths.pdf
    assert win.list_view.export_pdf().exists() and win.list_view.export_excel().exists()


def test_close_makes_exit_backup(win):
    from app.core import backup as B
    paths = win.ctx.paths
    win.close()
    assert any(r == "exit" for _, r, _ in B.list_backups(paths.backup))


def test_don_adjust_field(win):
    rv, db = win.receipt_view, win.ctx.db
    type_into(rv.cust_name, "조정손님")
    type_into(rv.gold_price, "500000")
    rv.add_item(P.SALE); pump()
    card = rv.cards[0]
    card.purity.setFocus()
    QTest.keyClick(card.purity, Qt.Key_8); pump()       # 18K 0.83
    type_into(card.weight, "3.75")
    assert card.final.text() == "415,000" and card.unit_price.text() == ""
    type_into(card.don_adjust, "-5000")
    assert card.final.text() == "410,850" and "495,000" in card.unit_price.text()
    assert card.don_adjust.property("adjusted") is True
    save(rv)
    assert db.load_order(rv.draft.order_id)["items"][0]["don_adjust"] == -5_000


def test_full_paid_receipt_checkbox(win):
    rv, db = win.receipt_view, win.ctx.db
    type_into(rv.cust_name, "완불손님")
    type_into(rv.gold_price, "500000")
    rv.add_item(P.SALE); pump()
    type_into(rv.cards[0].weight, "3.75")                 # 14K 0.65 → 325,000
    type_into(rv.paid, "100000")
    save(rv)
    oid = rv.draft.order_id
    QTest.mouseClick(rv.full_paid, Qt.LeftButton); pump()
    assert rv.full_paid.isChecked() and rv.paid.text() == "325,000" and "100,000" in rv.l_paid_before.text()
    assert db.load_order(oid)["totals"]["paid_amount"] == 100_000    # 저장 전
    save(rv)
    assert db.load_order(oid)["totals"]["status"] == "완불"
    QTest.mouseClick(rv.full_paid, Qt.LeftButton); pump()           # 완불 취소
    assert not rv.full_paid.isChecked() and rv.paid.text() == "100,000" and rv.l_paid_before.text() == ""
    save(rv)
    assert db.load_order(oid)["totals"]["paid_amount"] == 100_000


def test_full_paid_list_checkbox_and_button(win):
    rv, lv, db = win.receipt_view, win.list_view, win.ctx.db
    type_into(rv.cust_name, "목록완불")
    type_into(rv.gold_price, "500000")
    rv.add_item(P.SALE); pump()
    type_into(rv.cards[0].weight, "3.75")
    type_into(rv.paid, "50000")
    save(rv)
    oid = rv.draft.order_id
    lv.reload()
    m = lv.model
    row = next(i for i, r in enumerate(m.rows) if r["order_id"] == oid)
    idx = m.index(row, KEY_INDEX["status"])
    assert m.flags(idx) & Qt.ItemIsUserCheckable and m.data(idx, Qt.CheckStateRole) == Qt.Unchecked
    assert m.setData(idx, Qt.Checked.value, Qt.CheckStateRole)
    pump(10)
    assert db.load_order(oid)["totals"]["status"] == "완불"
    assert rv.full_paid.isChecked() and rv.paid.text() == "325,000"   # 열려 있는 영수증에도 반영
    lv.reload()
    row = next(i for i, r in enumerate(m.rows) if r["order_id"] == oid)
    lv.table.setCurrentIndex(m.index(row, KEY_INDEX["product_name"]))
    lv.btn_full.click()                                              # 버튼 → 완불 취소
    pump(10)
    assert db.load_order(oid)["totals"]["paid_amount"] == 50_000


def test_weight_in_don_and_grams(win):
    rv, lv, db = win.receipt_view, win.list_view, win.ctx.db
    type_into(rv.cust_name, "돈손님")
    type_into(rv.gold_price, "500000")
    rv.add_item(P.SALE); pump()
    card = rv.cards[0]
    type_into(card.weight_don, "2")                       # 2돈 → 7.500g
    assert card.weight.text() == "7.500" and card.weight_don.text() == "2.000"
    type_into(card.weight, "3.75")                        # g 입력 → 1.000돈
    assert card.weight_don.text() == "1.000" and card.weight.text() == "3.750"
    type_into(card.weight_don, "1.234")
    assert card.weight.text() == "4.628" and "4.628 g (1.234돈)" in rv.l_sale_w.text()
    save(rv)
    oid = rv.draft.order_id
    assert db.load_order(oid)["items"][0]["gold_weight_mg"] == 4628
    lv.reload()
    m = lv.model
    row = next(i for i, r in enumerate(m.rows) if r["order_id"] == oid)
    assert m.data(m.index(row, KEY_INDEX["gold_weight_mg"])) == "4.628"
    assert m.data(m.index(row, KEY_INDEX["gold_weight_don"])) == "1.234"
    assert m.data(m.index(row, KEY_INDEX["sale_weight_don"])) == "1.234"
    assert m.setData(m.index(row, KEY_INDEX["gold_weight_don"]), "3")    # 목록에서 돈으로 수정
    pump(10)
    assert db.load_order(oid)["items"][0]["gold_weight_mg"] == 11250
    assert rv.cards[0].weight.text() == "11.250" and rv.cards[0].weight_don.text() == "3.000"   # 영수증에도 반영
    assert not (m.flags(m.index(row, KEY_INDEX["sale_weight_don"])) & Qt.ItemIsEditable)
    import openpyxl
    out = lv.export_excel()
    ws = openpyxl.load_workbook(out).active
    head = [c.value for c in ws[1]]
    r2 = dict(zip(head, [c.value for c in ws[2]]))
    assert r2["금중량(g)"] == 11.25 and r2["금중량(돈)"] == 3.0 and r2["합계 금중량(돈)"] == 3.0
    assert ws.cell(2, head.index("금중량(돈)") + 1).number_format == "0.000"


def test_stone_list_in_receipt_and_list(win, monkeypatch):
    rv, lv, db = win.receipt_view, win.list_view, win.ctx.db
    type_into(rv.cust_name, "보석손님")
    type_into(rv.gold_price, "500000")
    rv.add_item(P.SALE); pump()
    card = rv.cards[0]
    card.purity.setFocus(); QTest.keyClick(card.purity, Qt.Key_8); pump()        # 18K
    type_into(card.weight, "3.75")                                               # 금 값 415,000
    box = card.stones_box
    box.btn_add.click(); pump()
    st, name, price, qty, total = box.rows[0]
    type_into(name, "다이아")
    type_into(price, "50000")
    type_into(qty, "2")
    assert total.text() == "100,000" and card.stone.text() == "100,000" and card.final.text() == "515,000"
    type_into(total, "90000")                                                    # 합산 직접 → 가격 = 합산 ÷ 수량
    assert price.text() == "45,000"
    box.btn_add.click(); pump()
    st2, name2, price2, qty2, total2 = box.rows[1]
    type_into(name2, "큐빅")
    type_into(total2, "7000")                                                    # 수량 빈칸 → 가격 빈칸
    assert QApplication.focusWidget() is card.stone              # 합산에서 Enter → 다음 칸(보석 값), 창 밖으로 안 나감
    assert price2.text() == "" and card.stone.text() == "97,000"
    assert "다이아×2, 큐빅" == rv.draft.items[0].gemstone
    save(rv)
    oid = rv.draft.order_id
    row = db.load_order(oid)["items"][0]
    assert row["stone_price"] == 97_000 and [s["total"] for s in row["stones"]] == [90_000, 7_000]
    # 보석 2개인데 보석 값 직접 입력 → 안내, 값은 그대로
    type_into(card.stone, "1000")
    assert card.stone.property("error") is True and rv.draft.items[0].stone_price == 97_000
    QTest.keyClick(card.stone, Qt.Key_Escape)
    # 거래 목록: 요약 표시, 더블클릭 창으로 수정 → 저장, 영수증에도 반영
    lv.reload()
    m = lv.model
    r = next(i for i, x in enumerate(m.rows) if x["order_id"] == oid)
    assert m.data(m.index(r, KEY_INDEX["gemstone"])) == "다이아×2, 큐빅"
    assert "45,000 × 2 = 90,000" in m.data(m.index(r, KEY_INDEX["gemstone"]), Qt.ToolTipRole)
    assert not (m.flags(m.index(r, KEY_INDEX["gemstone"])) & Qt.ItemIsEditable)
    from app.ui import stone_editor as SE

    def fake_exec(self):
        self.editor._set(self.item.stones[1], "quantity", 7)      # 큐빅 7개 → 가격 1,000
        self._accept()
        return SE.QDialog.Accepted
    monkeypatch.setattr(SE.StoneDialog, "exec", fake_exec)
    assert lv.edit_stones(r)
    pump(10)
    row = db.load_order(oid)["items"][0]
    assert row["gemstone"] == "다이아×2, 큐빅×7" and row["stones"][1]["unit_price"] == 1_000
    assert rv.cards[0].stones_box.rows[1][3].text() == "7"                       # 영수증 다시 읽음


def test_save_and_load_data_file_menu(win, monkeypatch, answers, tmp_path):
    from PySide6.QtWidgets import QFileDialog
    rv, db = win.receipt_view, win.ctx.db
    type_into(rv.cust_name, "세이브테스트")
    save(rv)
    target = tmp_path / "usb" / "가게데이터.jdb"
    target.parent.mkdir()
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: (str(target), "")))
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: None))
    win.save_data_file()
    assert target.exists() and win.ctx.settings["last_save_dir"] == str(target.parent)
    win.ctx.db.delete_order(rv.draft.order_id)
    win.ctx.bus.orders_changed.emit(); pump()
    type_into(rv.cust_name, "저장안한입력")                          # 저장 안 한 영수증
    monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: (str(target), "")))
    answers.append(QMessageBox.Cancel)                                 # "저장할까요?" → 취소 → 불러오기 중단
    win.load_data_file(); pump()
    assert win.ctx.db.list_orders() == [] and rv.draft.customer_name == "저장안한입력"
    answers.extend([QMessageBox.Discard, QMessageBox.Yes])             # 저장 안 함 → 불러올까요? 예
    win.load_data_file(); pump(10)
    assert [o["customer_name"] for o in win.ctx.db.list_orders()] == ["세이브테스트"]
    assert rv.draft.order_id is None and rv.draft.customer_name == ""
    win.list_view.reload()
    assert any(r["customer_name"] == "세이브테스트" for r in win.list_view.model.rows)


def test_update_check_flow(win, monkeypatch):
    from app.core import updater as U
    from app.ui import update_ui
    rel = U.Release("9.9.9", "v9.9.9", "새 기능", "", "jewelry-setup-9.9.9.exe", "http://x", 10, None)
    monkeypatch.setattr(update_ui.U, "fetch_latest", lambda repo, token=None: rel)
    win.ctx.settings["update_repo"] = "owner/jewelry-app"
    shown = []
    monkeypatch.setattr(win.updater, "_on_found", lambda r: shown.append(r.version))
    win.updater.found.disconnect()
    win.updater.found.connect(win.updater._on_found)
    win.updater.check(manual=False)
    for _ in range(50):
        pump()
        if shown:
            break
        import time; time.sleep(0.02)
    assert shown == ["9.9.9"]
    # 최신이면 알림 없음
    monkeypatch.setattr(update_ui.U, "fetch_latest", lambda repo, token=None: None)
    seen = []
    win.updater.up_to_date.connect(lambda: seen.append(1))
    win.updater.check(manual=False)
    for _ in range(50):
        pump()
        if seen:
            break
        import time; time.sleep(0.02)
    assert seen and shown == ["9.9.9"]
