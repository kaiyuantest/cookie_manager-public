# app.py ── Cookie 卡片管理器 v5.0
import subprocess, sys, importlib

_REQUIRED = [("PyQt6", "PyQt6"), ("selenium", "selenium"),
             ("requests", "requests"), ("playwright", "playwright"),
             ("websocket-client", "websocket")]
for _pkg, _mod in _REQUIRED:
    try:
        importlib.import_module(_mod.replace("-", "_"))
    except ImportError:
        print(f"安装 {_pkg}...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", _pkg, "-q"])

import threading
from datetime import datetime
from pathlib import Path
from collections import defaultdict
from urllib.parse import urlparse

from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QHBoxLayout, QVBoxLayout,
    QLabel, QPushButton, QMessageBox, QLineEdit, QScrollArea,
    QFrame, QDialog, QComboBox, QCheckBox, QGroupBox,
    QRadioButton, QFormLayout, QProgressBar, QSizePolicy,
    QTextEdit, QGridLayout, QSplitter, QListWidget, QListWidgetItem,
    QStackedWidget, QTabWidget, QButtonGroup, QSpinBox, QTextBrowser,
    QInputDialog,
)
from PyQt6.QtCore import Qt, QTimer, pyqtSignal, QThread, QSize
from PyQt6.QtGui import QFont, QColor, QTextCharFormat, QTextCursor, QIcon

import data as data_module
from workers import (
    ScanBrowsersWorker, OpenBrowserWorker, ScanBrowserTypeWorker,
    CaptureCookieWorker, UseCardInjectWorker, UseCardDbWriteWorker,
    DefaultOpenWorker, ImportOfflineCookiesWorker, TestCardWorker,
)


# ══════════════════════════════════════════════════════════════════
#  工具函数
# ══════════════════════════════════════════════════════════════════

def short_url(url: str, n=40) -> str:
    return url[:n] + "…" if len(url) > n else url


def normalize_open_url(value: str, fallback_domain: str = "") -> str:
    value = (value or "").strip()
    fallback_domain = (fallback_domain or "").strip().lstrip(".")
    if not value:
        return f"https://{fallback_domain}" if fallback_domain else ""
    if "://" not in value:
        value = f"https://{value.lstrip('/')}"
    try:
        parsed = urlparse(value)
        if not parsed.netloc and parsed.path:
            return normalize_open_url(parsed.path, fallback_domain)
        return value
    except Exception:
        return f"https://{fallback_domain}" if fallback_domain else value


def get_card_open_url(card: dict) -> str:
    return normalize_open_url(card.get("open_url", "") or card.get("url", ""), card.get("domain", ""))


def get_card_open_label(card: dict, n: int = 30) -> str:
    open_url = get_card_open_url(card)
    if open_url:
        return short_url(open_url, n)
    domain = (card.get("domain", "") or "").lstrip(".")
    return short_url(domain, n)


SRC_TYPE_LABEL = {
    "chrome_profile": ("系统Chrome", "#1d4ed8", "#dbeafe"),
    "self_built":     ("自建浏览器", "#15803d", "#dcfce7"),
    "bitbrowser":     ("比特浏览器", "#92400e", "#fef3c7"),
    "":               ("未知来源",   "#6b7280", "#f3f4f6"),
}

BROWSER_TYPE_ICON = {
    "chrome_profile": "🌐",
    "self_built":     "🔧",
    "bitbrowser":     "🦊",
}


def get_card_sub_group(card: dict) -> str:
    src = card.get("browser_source") or {}
    t = src.get("type", "unknown")
    if t == "chrome_profile":
        pn = src.get("profile_name", "")
        dn = src.get("display_name", pn)
        label = f"{dn}({pn})" if dn and dn != pn else pn
        return f"chrome_profile::{pn}::{label}"
    elif t == "self_built":
        port = src.get("port", 0)
        name = src.get("name", f"端口{port}")
        label = f"端口{port}" if not name or name == f"端口{port}" else f"{name}(:{port})"
        return f"self_built::{port}::{label}"
    elif t == "bitbrowser":
        bid = src.get("browser_id", "")
        name = src.get("name", bid[:8] if bid else "未知")
        return f"bitbrowser::{bid}::{name}"
    return f"unknown::unknown::未知来源"


def parse_sub_group_key(key: str) -> tuple:
    parts = key.split("::", 2)
    if len(parts) == 3:
        return parts[0], parts[1], parts[2]
    return "unknown", "", key


def group_cards_hierarchical(cards: list) -> dict:
    result = defaultdict(lambda: defaultdict(list))
    for card in cards:
        src = card.get("browser_source") or {}
        t = src.get("type", "unknown")
        sub_key = get_card_sub_group(card)
        result[t][sub_key].append(card)
    return {k: dict(v) for k, v in result.items()}


# ══════════════════════════════════════════════════════════════════
#  Toast
# ══════════════════════════════════════════════════════════════════

class Toast(QLabel):
    def __init__(self):
        super().__init__()
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self._t = QTimer(self)
        self._t.setSingleShot(True)
        self._t.timeout.connect(self.hide)

    def show_message(self, parent: QWidget, msg: str, ms=2800):
        if self.parent() is not parent:
            self.setParent(parent)
            self.setWindowFlags(Qt.WindowType.FramelessWindowHint)
        self.setText(f"  {msg}  ")
        self.setStyleSheet(
            "QLabel{background:rgba(15,118,110,.93);color:white;"
            "padding:8px 18px;border-radius:16px;font-size:13px;}"
        )
        self.adjustSize()
        self.move(
            (parent.width() - self.width()) // 2,
            parent.height() * 3 // 4,
        )
        self.raise_()
        self.show()
        self._t.start(ms)


# ══════════════════════════════════════════════════════════════════
#  日志面板
# ══════════════════════════════════════════════════════════════════

class LogPanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._timers: dict = {}
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        hbar = QWidget()
        hbar.setFixedHeight(36)
        hbar.setStyleSheet("background:#1e293b;border-bottom:1px solid #334155;")
        hl = QHBoxLayout(hbar)
        hl.setContentsMargins(10, 0, 6, 0)
        lbl = QLabel("📋 日志")
        lbl.setStyleSheet("color:#94a3b8;font-size:11px;font-weight:bold;")
        hl.addWidget(lbl)
        hl.addStretch()
        cb = QPushButton("清空")
        cb.setFixedSize(40, 22)
        cb.setStyleSheet(
            "QPushButton{background:#334155;color:#94a3b8;border:none;border-radius:3px;font-size:10px;}"
            "QPushButton:hover{background:#475569;color:white;}"
        )
        cb.clicked.connect(lambda: self.log_text.clear())
        hl.addWidget(cb)
        lay.addWidget(hbar)

        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setStyleSheet(
            "QTextEdit{background:#0f172a;color:#e2e8f0;border:none;"
            "font-family:'Consolas','Courier New',monospace;font-size:11px;padding:4px 8px;}"
            "QScrollBar:vertical{background:#1e293b;width:6px;}"
            "QScrollBar::handle:vertical{background:#475569;border-radius:3px;}"
        )
        lay.addWidget(self.log_text)
        self.setStyleSheet("border-left:1px solid #e5e7eb;")
        self.setMinimumWidth(200)
        self.setMaximumWidth(300)

    def _append(self, text, color="#e2e8f0"):
        c = self.log_text.textCursor()
        c.movePosition(QTextCursor.MoveOperation.End)
        fmt = QTextCharFormat()
        fmt.setForeground(QColor(color))
        c.setCharFormat(fmt)
        c.insertText(text + "\n")
        self.log_text.setTextCursor(c)
        self.log_text.ensureCursorVisible()

    def info(self, m):    self._append(f"[{datetime.now():%H:%M:%S}] {m}", "#94a3b8")
    def success(self, m): self._append(f"[{datetime.now():%H:%M:%S}] ✓ {m}", "#4ade80")
    def warning(self, m): self._append(f"[{datetime.now():%H:%M:%S}] ⚠ {m}", "#fbbf24")
    def error(self, m):   self._append(f"[{datetime.now():%H:%M:%S}] ✗ {m}", "#f87171")

    def begin(self, key, m):
        self._timers[key] = datetime.now()
        self._append(f"[{datetime.now():%H:%M:%S}] ⏳ {m}", "#60a5fa")

    def end(self, key, m, ok=True):
        e = ""
        if key in self._timers:
            ms = int((datetime.now() - self._timers.pop(key)).total_seconds() * 1000)
            e = f"({ms}ms)"
        self._append(
            f"[{datetime.now():%H:%M:%S}] {'✓' if ok else '✗'} {m} {e}",
            "#4ade80" if ok else "#f87171",
        )

    def divider(self):
        self._append("─" * 36, "#334155")


# ══════════════════════════════════════════════════════════════════
#  备注/密码对话框
# ══════════════════════════════════════════════════════════════════

class RemarkDialog(QDialog):
    saved = pyqtSignal(str, str, str)  # remark, username, password

    def __init__(self, card: dict, parent=None):
        super().__init__(parent)
        self.card = card
        self.setWindowTitle(f"备注 & 密码 — {card.get('name','')}")
        self.setMinimumWidth(400)
        self.setModal(True)
        self._build()

    def _build(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 14)
        lay.setSpacing(12)

        title = QLabel(f"✏️ 备注 & 密码")
        title.setStyleSheet("font-size:14px;font-weight:bold;color:#111827;")
        lay.addWidget(title)

        form = QFormLayout()
        form.setSpacing(10)

        es = "QLineEdit{border:1px solid #d1d5db;border-radius:6px;padding:4px 8px;font-size:12px;}"

        self.remark_edit = QTextEdit()
        self.remark_edit.setFixedHeight(80)
        self.remark_edit.setPlaceholderText("输入备注（前5个字会显示在卡片上）")
        self.remark_edit.setStyleSheet(
            "QTextEdit{border:1px solid #d1d5db;border-radius:6px;padding:4px 8px;font-size:12px;}"
        )
        self.remark_edit.setPlainText(self.card.get("remark", ""))
        form.addRow("备注:", self.remark_edit)

        self.username_edit = QLineEdit()
        self.username_edit.setFixedHeight(30)
        self.username_edit.setStyleSheet(es)
        self.username_edit.setPlaceholderText("账号/用户名")
        self.username_edit.setText(self.card.get("username", ""))
        form.addRow("账号:", self.username_edit)

        pw_row = QHBoxLayout()
        self.password_edit = QLineEdit()
        self.password_edit.setFixedHeight(30)
        self.password_edit.setStyleSheet(es)
        self.password_edit.setPlaceholderText("密码（本地保存，不加密）")
        self.password_edit.setText(self.card.get("password", ""))
        self.password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        show_btn = QPushButton("👁")
        show_btn.setFixedSize(30, 30)
        show_btn.setCheckable(True)
        show_btn.setStyleSheet(
            "QPushButton{border:1px solid #d1d5db;border-radius:6px;font-size:14px;}"
            "QPushButton:checked{background:#e0f2fe;}"
        )
        show_btn.toggled.connect(
            lambda v: self.password_edit.setEchoMode(
                QLineEdit.EchoMode.Normal if v else QLineEdit.EchoMode.Password
            )
        )
        pw_row.addWidget(self.password_edit)
        pw_row.addWidget(show_btn)
        pw_widget = QWidget()
        pw_widget.setLayout(pw_row)
        form.addRow("密码:", pw_widget)

        lay.addLayout(form)

        brow = QHBoxLayout()
        brow.addStretch()
        cancel = QPushButton("取消")
        cancel.setFixedHeight(32)
        cancel.setStyleSheet(
            "QPushButton{background:white;color:#374151;border:1px solid #d1d5db;"
            "border-radius:6px;font-size:13px;padding:0 14px;}"
        )
        cancel.clicked.connect(self.reject)
        save = QPushButton("保存")
        save.setFixedHeight(32)
        save.setStyleSheet(
            "QPushButton{background:#0f766e;color:white;border:none;"
            "border-radius:6px;font-size:13px;padding:0 14px;}"
        )
        save.clicked.connect(self._save)
        brow.addWidget(cancel)
        brow.addWidget(save)
        lay.addLayout(brow)

    def _save(self):
        remark = self.remark_edit.toPlainText().strip()
        username = self.username_edit.text().strip()
        password = self.password_edit.text()
        self.saved.emit(remark, username, password)
        self.accept()


class OpenUrlDialog(QDialog):
    saved = pyqtSignal(str)

    def __init__(self, card: dict, parent=None):
        super().__init__(parent)
        self.card = card
        self.setWindowTitle(f"访问地址 — {card.get('name','')}")
        self.setMinimumWidth(460)
        self.setModal(True)
        self._build()

    def _build(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 14)
        lay.setSpacing(12)

        title = QLabel("🌐 访问地址设置")
        title.setStyleSheet("font-size:14px;font-weight:bold;color:#111827;")
        lay.addWidget(title)

        hint = QLabel(
            "默认打开、指定打开、批量测试都会使用这里的地址。\n"
            "支持只填域名，也支持完整路径，例如 example.com/path"
        )
        hint.setStyleSheet("color:#6b7280;font-size:12px;")
        lay.addWidget(hint)

        form = QFormLayout()
        form.setSpacing(10)
        es = "QLineEdit{border:1px solid #d1d5db;border-radius:6px;padding:4px 8px;font-size:12px;}"

        imported_domain = self.card.get("domain", "")
        imported_domain_lbl = QLabel(imported_domain or "-")
        imported_domain_lbl.setStyleSheet("color:#374151;font-size:12px;")
        imported_domain_lbl.setWordWrap(True)
        form.addRow("导入域名:", imported_domain_lbl)

        self.url_edit = QLineEdit()
        self.url_edit.setFixedHeight(32)
        self.url_edit.setStyleSheet(es)
        self.url_edit.setPlaceholderText("例如: https://example.com/path")
        self.url_edit.setText(get_card_open_url(self.card))
        form.addRow("访问地址:", self.url_edit)
        lay.addLayout(form)

        brow = QHBoxLayout()
        brow.addStretch()
        reset_btn = QPushButton("恢复默认")
        reset_btn.setFixedHeight(32)
        reset_btn.setStyleSheet(
            "QPushButton{background:white;color:#374151;border:1px solid #d1d5db;"
            "border-radius:6px;font-size:13px;padding:0 14px;}"
        )
        reset_btn.clicked.connect(self._reset)
        cancel = QPushButton("取消")
        cancel.setFixedHeight(32)
        cancel.setStyleSheet(
            "QPushButton{background:white;color:#374151;border:1px solid #d1d5db;"
            "border-radius:6px;font-size:13px;padding:0 14px;}"
        )
        cancel.clicked.connect(self.reject)
        save = QPushButton("保存")
        save.setFixedHeight(32)
        save.setStyleSheet(
            "QPushButton{background:#0f766e;color:white;border:none;"
            "border-radius:6px;font-size:13px;padding:0 14px;}"
        )
        save.clicked.connect(self._save)
        brow.addWidget(reset_btn)
        brow.addWidget(cancel)
        brow.addWidget(save)
        lay.addLayout(brow)

    def _reset(self):
        self.url_edit.setText(normalize_open_url("", self.card.get("domain", "")))

    def _save(self):
        value = normalize_open_url(self.url_edit.text(), self.card.get("domain", ""))
        if not value:
            QMessageBox.warning(self, "提示", "请输入访问地址")
            return
        parsed = urlparse(value)
        if not parsed.netloc:
            QMessageBox.warning(self, "提示", "访问地址格式不正确")
            return
        self.saved.emit(value)
        self.accept()


# ══════════════════════════════════════════════════════════════════
#  Cookie 卡片组件
# ══════════════════════════════════════════════════════════════════

AVATAR_COLORS = [
    ("#dbeafe", "#1d4ed8"), ("#dcfce7", "#15803d"), ("#fef3c7", "#92400e"),
    ("#fce7f3", "#9d174d"), ("#ede9fe", "#5b21b6"), ("#e0f2fe", "#0369a1"),
    ("#fee2e2", "#991b1b"), ("#d1fae5", "#065f46"),
]


class CookieCard(QFrame):
    default_open_clicked = pyqtSignal(dict)
    inject_clicked       = pyqtSignal(dict)
    delete_clicked       = pyqtSignal(str)
    remark_clicked       = pyqtSignal(dict)
    open_url_clicked     = pyqtSignal(dict)
    select_changed       = pyqtSignal(str, bool)  # card_id, selected

    def __init__(self, card: dict, color_idx: int, select_mode: bool = False, parent=None):
        super().__init__(parent)
        self.card = card
        self.color_idx = color_idx
        self.select_mode = select_mode
        self._selected = False
        self.setFixedWidth(280)
        self._build()

    def set_select_mode(self, on: bool):
        self.select_mode = on
        self._selected = False
        self._av.setVisible(not on)
        self._cb.setVisible(on)
        self._cb.blockSignals(True)
        self._cb.setChecked(False)
        self._cb.blockSignals(False)
        self._btn_row_widget.setVisible(not on)
        self._update_selection_style()

    def set_selected(self, v: bool):
        self._selected = v
        self._cb.blockSignals(True)
        self._cb.setChecked(v)
        self._cb.blockSignals(False)
        self._update_selection_style()

    def _update_selection_style(self):
        if self._selected:
            self.setStyleSheet(
                "CookieCard{background:#eff6ff;border:2px solid #3b82f6;border-radius:8px;}"
            )
        else:
            self.setStyleSheet(
                "CookieCard{background:white;border:1px solid #e5e7eb;border-radius:8px;}"
                "CookieCard:hover{border-color:#0f766e;}"
            )

    def mousePressEvent(self, event):
        if self.select_mode:
            self._selected = not self._selected
            self._cb.blockSignals(True)
            self._cb.setChecked(self._selected)
            self._cb.blockSignals(False)
            self._update_selection_style()
            self.select_changed.emit(self.card.get("id", ""), self._selected)
        super().mousePressEvent(event)

    def _rebuild(self):
        old = self.layout()
        if old:
            while old.count():
                item = old.takeAt(0)
                w = item.widget()
                if w:
                    w.deleteLater()
            QWidget().setLayout(old)
        self._build()

    def _build(self):
        self.setFrameShape(QFrame.Shape.StyledPanel)
        # 先设置边框样式（此时 _av/_cb 可能还未创建）
        if self._selected:
            self.setStyleSheet(
                "CookieCard{background:#eff6ff;border:2px solid #3b82f6;border-radius:8px;}"
            )
        else:
            self.setStyleSheet(
                "CookieCard{background:white;border:1px solid #e5e7eb;border-radius:8px;}"
                "CookieCard:hover{border-color:#0f766e;}"
            )

        bg, fg = AVATAR_COLORS[self.color_idx % len(AVATAR_COLORS)]
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(3)

        # Row 1: 头像(始终创建) + checkbox(始终创建) + 名称 + 备注按钮
        r1 = QHBoxLayout()
        r1.setSpacing(5)

        # avatar — 非选择模式显示
        nm = self.card.get("name", "?")
        self._av = QLabel(nm[0].upper())
        self._av.setFixedSize(28, 28)
        self._av.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._av.setStyleSheet(
            f"QLabel{{background:{bg};color:{fg};border-radius:14px;"
            f"font-size:12px;font-weight:bold;}}"
        )
        self._av.setVisible(not self.select_mode)
        r1.addWidget(self._av)

        # checkbox — 选择模式显示
        self._cb = QCheckBox()
        self._cb.setChecked(self._selected)
        self._cb.setVisible(self.select_mode)
        self._cb.toggled.connect(lambda v: (
            setattr(self, '_selected', v),
            self._update_selection_style(),
            self.select_changed.emit(self.card.get("id", ""), v)
        ))
        r1.addWidget(self._cb)

        name_lbl = QLabel(nm[:16] + ("…" if len(nm) > 16 else ""))
        name_lbl.setStyleSheet("font-weight:bold;font-size:12px;color:#111827;")
        r1.addWidget(name_lbl, 1)

        # 地址按钮（低调样式，始终显示）
        open_url_btn = QPushButton("🌐")
        open_url_btn.setFixedSize(24, 24)
        open_url_btn.setToolTip("编辑默认访问地址")
        open_url_btn.setStyleSheet(
            "QPushButton{border:none;background:transparent;color:#9ca3af;font-size:13px;font-weight:bold;}"
            "QPushButton:hover{color:#0f766e;background:#ecfdf5;border-radius:4px;}"
        )
        open_url_btn.clicked.connect(lambda: self.open_url_clicked.emit(self.card))
        r1.addWidget(open_url_btn)

        # 备注按钮（低调样式，始终显示）
        remark_btn = QPushButton("···")
        remark_btn.setFixedSize(24, 24)
        remark_btn.setToolTip("编辑备注/账号密码")
        remark_btn.setStyleSheet(
            "QPushButton{border:none;background:transparent;color:#c0c0c0;font-size:14px;font-weight:bold;}"
            "QPushButton:hover{color:#9ca3af;background:#f3f4f6;border-radius:4px;}"
        )
        remark_btn.clicked.connect(lambda: self.remark_clicked.emit(self.card))
        r1.addWidget(remark_btn)
        layout.addLayout(r1)

        # 备注预览（前5字）
        remark = self.card.get("remark", "")
        if remark:
            remark_preview = remark[:5] + ("…" if len(remark) > 5 else "")
            r_lbl = QLabel(f"💬 {remark_preview}")
            r_lbl.setStyleSheet("color:#7c3aed;font-size:10px;")
            layout.addWidget(r_lbl)

        # 账号密码显示
        username = self.card.get("username", "")
        password = self.card.get("password", "")
        if username or password:
            cred_parts = []
            if username:
                cred_parts.append(f"👤{username[:10]}")
            if password:
                cred_parts.append(f"🔑{'*' * min(len(password), 8)}")
            cred_lbl = QLabel("  ".join(cred_parts))
            cred_lbl.setStyleSheet("color:#6b7280;font-size:10px;")
            layout.addWidget(cred_lbl)

        # 域名 + cookie数量
        domain = get_card_open_label(self.card, 30)
        ck_cnt = len(self.card.get("cookies", []))
        r2 = QLabel(f"🌐 {domain[:26]}  · {ck_cnt}条")
        r2.setStyleSheet("color:#6b7280;font-size:10px;")
        layout.addWidget(r2)

        # 测试结果标题
        test_title = self.card.get("test_title", "")
        test_ok = self.card.get("test_ok", None)
        if test_title:
            color = "#15803d" if test_ok else "#dc2626"
            icon = "✅" if test_ok else "❌"
            t_lbl = QLabel(f"{icon} {test_title[:22]}")
            t_lbl.setStyleSheet(f"color:{color};font-size:10px;")
            t_lbl.setToolTip(test_title)
            layout.addWidget(t_lbl)

        # 最后使用时间
        last = self.card.get("last_used_at", "")
        lm   = self.card.get("last_used_method", "")
        mmap = {"inject": "注入", "db_write": "DB写入", "default_open": "默认打开"}
        if last:
            r3 = QLabel(f"🕐 {last}  {mmap.get(lm, '')}")
            r3.setStyleSheet("color:#9ca3af;font-size:9px;")
            layout.addWidget(r3)

        # 按钮行（选择模式下隐藏）— 用 QWidget 包裹以便整体 setVisible
        self._btn_row_widget = QWidget()
        self._btn_row_widget.setVisible(not self.select_mode)
        br = QHBoxLayout(self._btn_row_widget)
        br.setSpacing(4)
        br.setContentsMargins(0, 2, 0, 0)

        def _small_btn(text, bg_color, hover_color, width=62):
            b = QPushButton(text)
            b.setFixedSize(width, 24)
            b.setStyleSheet(
                f"QPushButton{{background:{bg_color};color:white;border:none;"
                f"border-radius:5px;font-size:10px;}}"
                f"QPushButton:hover{{background:{hover_color};}}"
            )
            return b

        source = self.card.get("browser_source") or {}
        db_btn = _small_btn("默认打开", "#0f766e", "#0d6b63")
        db_btn.setToolTip(self._default_open_tooltip(source))
        db_btn.clicked.connect(lambda: self.default_open_clicked.emit(self.card))

        inj_btn = _small_btn("指定打开", "#1d4ed8", "#1e40af")
        inj_btn.setToolTip("选择其他浏览器注入Cookie并打开")
        inj_btn.clicked.connect(lambda: self.inject_clicked.emit(self.card))

        del_btn = QPushButton("删除")
        del_btn.setFixedSize(42, 24)
        del_btn.setStyleSheet(
            "QPushButton{background:transparent;color:#ef4444;"
            "border:1px solid #fca5a5;border-radius:5px;font-size:10px;}"
            "QPushButton:hover{background:#fef2f2;}"
        )
        del_btn.clicked.connect(lambda: self.delete_clicked.emit(self.card.get("id", "")))

        br.addWidget(db_btn)
        br.addWidget(inj_btn)
        br.addWidget(del_btn)
        layout.addWidget(self._btn_row_widget)

    def _default_open_tooltip(self, source: dict) -> str:
        t = source.get("type", "") if source else ""
        if t == "chrome_profile":
            return f"用系统 Chrome（{source.get('display_name','')}）打开，无需注入"
        if t == "self_built":
            return f"启动自建浏览器（端口{source.get('port','')}），恢复登录态"
        if t == "bitbrowser":
            return f"打开比特环境「{source.get('name','')}」并注入Cookie"
        return "用来源浏览器打开"

    def update_card(self, card: dict):
        self.card = card
        self._rebuild()


# ══════════════════════════════════════════════════════════════════
#  一级分组标题（可折叠）
# ══════════════════════════════════════════════════════════════════

class GroupHeader(QWidget):
    toggled = pyqtSignal(bool)

    def __init__(self, title: str, count: int, fg: str, bg: str, level=1, parent=None):
        super().__init__(parent)
        self._expanded = True
        self._title = title
        self._count = count
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8 if level == 1 else 20, 3, 8, 3)
        lay.setSpacing(8)

        self.arrow = QLabel("▼")
        self.arrow.setStyleSheet(f"color:{fg};font-size:{'12' if level==1 else '10'}px;")
        lay.addWidget(self.arrow)

        self.title_lbl = QLabel(title)
        self.title_lbl.setStyleSheet(
            f"font-weight:{'bold' if level==1 else '600'};"
            f"font-size:{'13' if level==1 else '11'}px;color:{fg};"
        )
        lay.addWidget(self.title_lbl)

        self.cnt_lbl = QLabel(f"{count} 张")
        self.cnt_lbl.setStyleSheet(
            f"color:{fg};font-size:10px;background:{bg};"
            f"padding:1px 8px;border-radius:8px;"
        )
        lay.addWidget(self.cnt_lbl)
        lay.addStretch()

        border_radius = "6px" if level == 1 else "4px"
        self.setStyleSheet(f"GroupHeader{{background:{bg};border-radius:{border_radius};}}")
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mousePressEvent(self, _):
        self._expanded = not self._expanded
        self.arrow.setText("▼" if self._expanded else "▶")
        self.toggled.emit(self._expanded)

    def set_count(self, count: int):
        self._count = count
        self.cnt_lbl.setText(f"{count} 张")


# ══════════════════════════════════════════════════════════════════
#  卡片流式布局
# ══════════════════════════════════════════════════════════════════

class FlowCardsWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._grid = QGridLayout(self)
        self._grid.setSpacing(8)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._cards: list = []
        self._cols = 4
        self._batch_depth = 0

    def set_columns(self, n: int):
        self._cols = max(1, n)
        self._relayout()

    def add_card(self, card_widget: QWidget):
        self._cards.append(card_widget)
        if self._batch_depth == 0:
            self._relayout()

    def remove_card(self, card_widget: QWidget):
        if card_widget in self._cards:
            self._cards.remove(card_widget)
            card_widget.setParent(None)
            self._relayout()

    def clear_cards(self):
        for w in self._cards:
            w.setParent(None)
        self._cards.clear()

    def begin_batch(self):
        self._batch_depth += 1

    def end_batch(self):
        if self._batch_depth > 0:
            self._batch_depth -= 1
        if self._batch_depth == 0:
            self._relayout()

    def refresh_layout(self):
        self._relayout()

    def _relayout(self):
        while self._grid.count():
            self._grid.takeAt(0)
        visible_cards = [w for w in self._cards if not w.isHidden()]
        for i, w in enumerate(visible_cards):
            row, col = divmod(i, self._cols)
            self._grid.addWidget(w, row, col, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)


# ══════════════════════════════════════════════════════════════════
#  打开浏览器对话框（新版，三标签页）
# ══════════════════════════════════════════════════════════════════

class OpenBrowserDialog(QDialog):
    browser_opened = pyqtSignal(dict)

    def __init__(self, cfg: dict, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self._scan_worker = None
        self._open_worker = None
        self._browsers_by_tab = {0: [], 1: [], 2: []}  # tab_idx: browsers
        self.setWindowTitle("打开浏览器")
        self.setMinimumSize(700, 580)
        self.setModal(True)
        self._build()

    def _build(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 16, 16, 12)
        lay.setSpacing(10)

        title = QLabel("🖥 打开浏览器")
        title.setStyleSheet("font-size:15px;font-weight:bold;color:#111827;")
        lay.addWidget(title)

        self.tabs = QTabWidget()
        self.tabs.setStyleSheet(
            "QTabBar::tab{padding:7px 18px;font-size:12px;}"
            "QTabBar::tab:selected{color:#0f766e;border-bottom:2px solid #0f766e;font-weight:bold;}"
        )

        # ── Tab 0: 系统Chrome ──
        t0, t0l = QWidget(), QVBoxLayout()
        t0l.setContentsMargins(8, 10, 8, 8); t0l.setSpacing(8)
        t0_tip = QLabel("扫描系统Chrome的Profile列表，可批量选择或双击直接打开。")
        t0_tip.setStyleSheet("color:#6b7280;font-size:11px;background:#f8fafc;padding:6px;border-radius:6px;")
        t0l.addWidget(t0_tip)
        scan0_row = QHBoxLayout()
        scan0_btn = QPushButton("🔍 扫描Profile")
        scan0_btn.setFixedHeight(28)
        scan0_btn.setStyleSheet("QPushButton{background:#1d4ed8;color:white;border:none;border-radius:5px;font-size:12px;padding:0 12px;}QPushButton:hover{background:#1e40af;}")
        scan0_btn.clicked.connect(lambda: self._do_scan_type(0, "chrome_profile"))
        self.status0 = QLabel("请点击扫描")
        self.status0.setStyleSheet("color:#6b7280;font-size:11px;")
        scan0_row.addWidget(scan0_btn); scan0_row.addWidget(self.status0, 1)
        t0l.addLayout(scan0_row)
        self.list0 = self._make_browser_list()
        self.list0.itemDoubleClicked.connect(lambda item: self._open_item(item, 0))
        t0l.addWidget(self.list0, 1)
        url0_row = QHBoxLayout()
        url0_row.addWidget(QLabel("打开URL:"))
        self.url0 = QLineEdit(); self.url0.setPlaceholderText("留空则打开新标签页")
        self.url0.setFixedHeight(28); self.url0.setStyleSheet("QLineEdit{border:1px solid #d1d5db;border-radius:5px;padding:0 8px;font-size:12px;}")
        url0_row.addWidget(self.url0, 1)
        t0l.addLayout(url0_row)
        btn0_row = QHBoxLayout(); btn0_row.addStretch()
        open0_btn = QPushButton("▶ 打开选中"); open0_btn.setFixedHeight(28)
        open0_btn.setStyleSheet("QPushButton{background:#0f766e;color:white;border:none;border-radius:5px;font-size:12px;padding:0 12px;}QPushButton:hover{background:#0d6b63;}")
        open0_btn.clicked.connect(lambda: self._open_selected(0))
        btn0_row.addWidget(open0_btn); t0l.addLayout(btn0_row)
        t0.setLayout(t0l); self.tabs.addTab(t0, "🌐 系统Chrome")

        # ── Tab 1: 自建浏览器 ──
        t1, t1l = QWidget(), QVBoxLayout()
        t1l.setContentsMargins(8, 10, 8, 8); t1l.setSpacing(8)
        t1_tip = QLabel("扫描已有的自建浏览器目录，或在下方创建全新的自建浏览器。")
        t1_tip.setStyleSheet("color:#6b7280;font-size:11px;background:#f8fafc;padding:6px;border-radius:6px;")
        t1l.addWidget(t1_tip)
        scan1_row = QHBoxLayout()
        scan1_btn = QPushButton("🔍 扫描自建浏览器")
        scan1_btn.setFixedHeight(28)
        scan1_btn.setStyleSheet("QPushButton{background:#15803d;color:white;border:none;border-radius:5px;font-size:12px;padding:0 12px;}QPushButton:hover{background:#166534;}")
        scan1_btn.clicked.connect(lambda: self._do_scan_type(1, "self_built"))
        self.status1 = QLabel("请点击扫描")
        self.status1.setStyleSheet("color:#6b7280;font-size:11px;")
        scan1_row.addWidget(scan1_btn); scan1_row.addWidget(self.status1, 1)
        t1l.addLayout(scan1_row)
        self.list1 = self._make_browser_list()
        self.list1.itemDoubleClicked.connect(lambda item: self._open_item(item, 1))
        t1l.addWidget(self.list1, 1)

        # 新建分割线
        sep = QFrame(); sep.setFrameShape(QFrame.Shape.HLine)
        sep.setStyleSheet("color:#e5e7eb;"); t1l.addWidget(sep)
        new_lbl = QLabel("── 新建自建浏览器 ──")
        new_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        new_lbl.setStyleSheet("color:#6b7280;font-size:11px;"); t1l.addWidget(new_lbl)

        new_row = QHBoxLayout()
        new_row.addWidget(QLabel("端口:"))
        self.new_port = QSpinBox(); self.new_port.setRange(1024, 65535); self.new_port.setValue(9222)
        self.new_port.setFixedSize(90, 28)
        self.new_port.setStyleSheet("QSpinBox{border:1px solid #d1d5db;border-radius:5px;padding:2px 4px;font-size:12px;}")
        new_row.addWidget(self.new_port)
        new_row.addWidget(QLabel("URL:"))
        self.new_url1 = QLineEdit(); self.new_url1.setPlaceholderText("留空打开空白页")
        self.new_url1.setFixedHeight(28); self.new_url1.setStyleSheet("QLineEdit{border:1px solid #d1d5db;border-radius:5px;padding:0 8px;font-size:12px;}")
        new_row.addWidget(self.new_url1, 1)
        create_btn = QPushButton("🚀 新建并打开")
        create_btn.setFixedHeight(28)
        create_btn.setStyleSheet("QPushButton{background:#7c3aed;color:white;border:none;border-radius:5px;font-size:12px;padding:0 10px;}QPushButton:hover{background:#6d28d9;}")
        create_btn.clicked.connect(self._create_new_self_built)
        new_row.addWidget(create_btn)
        t1l.addLayout(new_row)

        url1_row = QHBoxLayout()
        url1_row.addWidget(QLabel("打开URL（已有）:"))
        self.url1 = QLineEdit(); self.url1.setPlaceholderText("留空则不导航")
        self.url1.setFixedHeight(28); self.url1.setStyleSheet("QLineEdit{border:1px solid #d1d5db;border-radius:5px;padding:0 8px;font-size:12px;}")
        url1_row.addWidget(self.url1, 1)
        t1l.addLayout(url1_row)
        btn1_row = QHBoxLayout(); btn1_row.addStretch()
        open1_btn = QPushButton("▶ 打开选中"); open1_btn.setFixedHeight(28)
        open1_btn.setStyleSheet("QPushButton{background:#0f766e;color:white;border:none;border-radius:5px;font-size:12px;padding:0 12px;}QPushButton:hover{background:#0d6b63;}")
        open1_btn.clicked.connect(lambda: self._open_selected(1))
        btn1_row.addWidget(open1_btn); t1l.addLayout(btn1_row)
        t1.setLayout(t1l); self.tabs.addTab(t1, "🔧 自建浏览器")

        # ── Tab 2: 比特浏览器 ──
        t2, t2l = QWidget(), QVBoxLayout()
        t2l.setContentsMargins(8, 10, 8, 8); t2l.setSpacing(8)
        api_info = QLabel(f"API: {self.cfg.get('bit_api_url', 'http://127.0.0.1:54345')}  Token: {'已配置' if self.cfg.get('bit_api_token') else '未配置'}")
        api_info.setStyleSheet("color:#6b7280;font-size:10px;background:#fffbeb;padding:4px 8px;border-radius:4px;")
        t2l.addWidget(api_info)
        scan2_row = QHBoxLayout()
        scan2_btn = QPushButton("🔍 扫描比特浏览器环境")
        scan2_btn.setFixedHeight(28)
        scan2_btn.setStyleSheet("QPushButton{background:#92400e;color:white;border:none;border-radius:5px;font-size:12px;padding:0 12px;}QPushButton:hover{background:#78350f;}")
        scan2_btn.clicked.connect(lambda: self._do_scan_type(2, "bitbrowser"))
        self.status2 = QLabel("请点击扫描")
        self.status2.setStyleSheet("color:#6b7280;font-size:11px;")
        scan2_row.addWidget(scan2_btn); scan2_row.addWidget(self.status2, 1)
        t2l.addLayout(scan2_row)
        self.list2 = self._make_browser_list()
        self.list2.itemDoubleClicked.connect(lambda item: self._open_item(item, 2))
        t2l.addWidget(self.list2, 1)
        url2_row = QHBoxLayout()
        url2_row.addWidget(QLabel("打开URL:"))
        self.url2 = QLineEdit(); self.url2.setPlaceholderText("留空则不导航")
        self.url2.setFixedHeight(28); self.url2.setStyleSheet("QLineEdit{border:1px solid #d1d5db;border-radius:5px;padding:0 8px;font-size:12px;}")
        url2_row.addWidget(self.url2, 1)
        t2l.addLayout(url2_row)
        btn2_row = QHBoxLayout(); btn2_row.addStretch()
        open2_btn = QPushButton("▶ 打开选中"); open2_btn.setFixedHeight(28)
        open2_btn.setStyleSheet("QPushButton{background:#0f766e;color:white;border:none;border-radius:5px;font-size:12px;padding:0 12px;}QPushButton:hover{background:#0d6b63;}")
        open2_btn.clicked.connect(lambda: self._open_selected(2))
        btn2_row.addWidget(open2_btn); t2l.addLayout(btn2_row)
        t2.setLayout(t2l); self.tabs.addTab(t2, "🦊 比特浏览器")

        lay.addWidget(self.tabs, 1)
        self.global_status = QLabel("")
        self.global_status.setStyleSheet("color:#0f766e;font-size:11px;")
        lay.addWidget(self.global_status)
        brow = QHBoxLayout(); brow.addStretch()
        close_btn = QPushButton("关闭")
        close_btn.setFixedHeight(32)
        close_btn.setStyleSheet("QPushButton{background:white;color:#374151;border:1px solid #d1d5db;border-radius:6px;font-size:13px;padding:0 14px;}QPushButton:hover{background:#f9fafb;}")
        close_btn.clicked.connect(self.accept)
        brow.addWidget(close_btn); lay.addLayout(brow)

    def _make_browser_list(self):
        lw = QListWidget()
        lw.setSelectionMode(QListWidget.SelectionMode.MultiSelection)
        lw.setStyleSheet(
            "QListWidget{border:1px solid #e5e7eb;border-radius:8px;background:white;}"
            "QListWidget::item{padding:7px 12px;border-bottom:1px solid #f3f4f6;font-size:12px;}"
            "QListWidget::item:selected{background:#dbeafe;color:#1d4ed8;}"
            "QListWidget::item:hover{background:#f8fafc;}"
        )
        lw.setMinimumHeight(180)
        return lw

    def _get_url(self, tab_idx):
        return [self.url0, self.url1, self.url2][tab_idx].text().strip()

    def _get_list(self, tab_idx):
        return [self.list0, self.list1, self.list2][tab_idx]

    def _get_status(self, tab_idx):
        return [self.status0, self.status1, self.status2][tab_idx]

    def _do_scan_type(self, tab_idx: int, btype: str):
        self._get_status(tab_idx).setText("⏳ 扫描中...")
        w = ScanBrowserTypeWorker(btype, self.cfg)
        w.finished.connect(lambda results: self._on_scan_done(tab_idx, results))
        w.start()
        self._scan_worker = w

    def _on_scan_done(self, tab_idx: int, browsers: list):
        self._browsers_by_tab[tab_idx] = browsers
        lw = self._get_list(tab_idx)
        lw.clear()
        status = self._get_status(tab_idx)
        if not browsers:
            status.setText("未找到浏览器")
            lw.addItem("（未找到）")
            return
        for b in browsers:
            btype = b.get("type", "")
            icon  = BROWSER_TYPE_ICON.get(btype, "🌐")
            is_open = b.get("is_open", False)
            s = "🟢 运行中" if is_open else "⚪ 未打开"
            text = f"{icon}  {b.get('name', '未知')}  [{s}]"
            if b.get("port"):
                text += f"  :{b['port']}"
            if b.get("seq"):
                text = f"[{b['seq']}] " + text
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, b)
            lw.addItem(item)
        status.setText(f"✓ 共 {len(browsers)} 个")

    def _open_item(self, item: QListWidgetItem, tab_idx: int):
        """双击立刻打开"""
        b = item.data(Qt.ItemDataRole.UserRole)
        if not b:
            return
        url = self._get_url(tab_idx)
        self._do_open_browser(b, url)

    def _open_selected(self, tab_idx: int):
        lw = self._get_list(tab_idx)
        selected = [lw.item(i) for i in range(lw.count()) if lw.item(i).isSelected()]
        if not selected:
            QMessageBox.warning(self, "提示", "请先选择浏览器（可多选）")
            return
        url = self._get_url(tab_idx)
        for item in selected:
            b = item.data(Qt.ItemDataRole.UserRole)
            if b:
                self._do_open_browser(b, url)

    def _do_open_browser(self, b: dict, url: str):
        self.global_status.setText(f"⏳ 正在打开 {b.get('name', '')}...")
        w = OpenBrowserWorker(b, self.cfg, url)
        w.progress.connect(lambda m: self.global_status.setText(m))
        w.finished.connect(self._on_open_done)
        w.start()
        self._open_worker = w

    def _on_open_done(self, ok: bool, msg: str, info: dict):
        self.global_status.setText(f"{'✓' if ok else '✗'} {msg}")
        if ok:
            self.browser_opened.emit(info)
        else:
            QMessageBox.warning(self, "打开失败", msg)

    def _create_new_self_built(self):
        from browser import launch_self_built_browser, is_port_open
        import time, threading as _t
        port = self.new_port.value()
        url = self.new_url1.text().strip()
        base = Path(__file__).parent
        udd = str(base / f"chrome_user_data_port_{port}")

        if is_port_open(port):
            self.global_status.setText(f"✓ 端口 {port} 已在运行中")
            return

        self.global_status.setText(f"⏳ 正在启动端口 {port}...")
        err = launch_self_built_browser(port, udd, url)
        if err:
            QMessageBox.warning(self, "启动失败", err)
            return

        def _wait():
            for _ in range(30):
                if is_port_open(port):
                    info = {
                        "type": "self_built", "id": f"self_built_{port}",
                        "name": f"自建浏览器-端口{port}", "port": port,
                        "user_data_dir": udd, "is_open": True,
                    }
                    self.browser_opened.emit(info)
                    self.global_status.setText(f"✓ 端口 {port} 启动成功！")
                    return
                time.sleep(0.5)
            self.global_status.setText(f"✗ 端口 {port} 启动超时，请检查Chrome")
        _t.Thread(target=_wait, daemon=True).start()


# ══════════════════════════════════════════════════════════════════
#  离线导入对话框
# ══════════════════════════════════════════════════════════════════

class OfflineImportDialog(QDialog):
    do_import = pyqtSignal(str, str, list)

    def __init__(self, cfg: dict, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self._grouped = {}
        self._domain_checks = {}
        self._worker = None
        self._current_source_type = "chrome_profile"
        self._current_source_id = ""
        self.setWindowTitle("Cookie 离线导入")
        self.setMinimumSize(660, 600)
        self.setModal(True)
        self._build()

    def _build(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 14)
        lay.setSpacing(10)

        title = QLabel("📥 Cookie 离线导入")
        title.setStyleSheet("font-size:15px;font-weight:bold;color:#111827;")
        lay.addWidget(title)

        warn = QLabel("⚠️ 系统Chrome/自建浏览器导入前请完全关闭对应浏览器（含后台进程）")
        warn.setStyleSheet("color:#92400e;background:#fffbeb;padding:8px;border-radius:6px;font-size:12px;")
        lay.addWidget(warn)

        # 只过滤有效认证Cookie的提示
        filter_tip = QLabel(
            "💡 智能过滤：自动只保留含登录态的Cookie（httpOnly或包含session/token等关键词）\n"
            "   可同时勾选「按根域名合并」来将 www.example.com 和 example.com 合并为一张卡片"
        )
        filter_tip.setStyleSheet("color:#1d4ed8;background:#dbeafe;padding:6px 8px;border-radius:6px;font-size:11px;")
        filter_tip.setWordWrap(True)
        lay.addWidget(filter_tip)

        # 过滤选项行
        opt_row = QHBoxLayout()
        self.filter_auth_cb = QCheckBox("仅保留认证Cookie（推荐）")
        self.filter_auth_cb.setChecked(False)
        self.filter_auth_cb.setStyleSheet("font-size:12px;color:#374151;")
        self.merge_domain_cb = QCheckBox("按根域名合并子域（推荐）")
        self.merge_domain_cb.setChecked(False)
        self.merge_domain_cb.setStyleSheet("font-size:12px;color:#374151;")
        opt_row.addWidget(self.filter_auth_cb)
        opt_row.addWidget(self.merge_domain_cb)
        opt_row.addStretch()
        lay.addLayout(opt_row)

        tabs = QTabWidget()
        tabs.setStyleSheet(
            "QTabBar::tab{padding:6px 14px;font-size:12px;}"
            "QTabBar::tab:selected{color:#0f766e;border-bottom:2px solid #0f766e;}"
        )

        # Tab 1: 系统 Chrome Profile
        t1 = QWidget(); t1l = QVBoxLayout(t1)
        t1l.setContentsMargins(8, 8, 8, 8); t1l.setSpacing(6)
        t1l.addWidget(QLabel("选择 Chrome Profile:"))
        self.profile_combo = QComboBox(); self.profile_combo.setFixedHeight(30)
        self.profile_combo.setStyleSheet("QComboBox{border:1px solid #d1d5db;border-radius:6px;padding:0 8px;font-size:12px;}")
        t1l.addWidget(self.profile_combo)
        scan_profile_btn = QPushButton("🔍 扫描 Profile"); scan_profile_btn.setFixedHeight(28)
        scan_profile_btn.setStyleSheet("QPushButton{background:#0f766e;color:white;border:none;border-radius:5px;font-size:12px;padding:0 10px;}QPushButton:hover{background:#0d6b63;}")
        scan_profile_btn.clicked.connect(self._scan_profiles)
        t1l.addWidget(scan_profile_btn); t1l.addStretch()
        tabs.addTab(t1, "🌐 系统Chrome")

        # Tab 2: 自建浏览器
        t2 = QWidget(); t2l = QVBoxLayout(t2)
        t2l.setContentsMargins(8, 8, 8, 8); t2l.setSpacing(6)
        t2l.addWidget(QLabel("选择自建浏览器目录:"))
        self.selfbuilt_combo = QComboBox(); self.selfbuilt_combo.setFixedHeight(30)
        self.selfbuilt_combo.setStyleSheet("QComboBox{border:1px solid #d1d5db;border-radius:6px;padding:0 8px;font-size:12px;}")
        t2l.addWidget(self.selfbuilt_combo)
        scan_self_btn = QPushButton("🔍 扫描自建目录"); scan_self_btn.setFixedHeight(28)
        scan_self_btn.setStyleSheet("QPushButton{background:#0f766e;color:white;border:none;border-radius:5px;font-size:12px;padding:0 10px;}QPushButton:hover{background:#0d6b63;}")
        scan_self_btn.clicked.connect(self._scan_selfbuilt)
        t2l.addWidget(scan_self_btn); t2l.addStretch()
        tabs.addTab(t2, "🔧 自建浏览器")

        # Tab 3: 比特浏览器
        t3 = QWidget(); t3l = QVBoxLayout(t3)
        t3l.setContentsMargins(8, 8, 8, 8); t3l.setSpacing(6)
        bit_tip = QLabel("📌 比特浏览器通过官方API读取Cookie，比特浏览器主程序必须运行（环境窗口可关闭）。")
        bit_tip.setStyleSheet("color:#1d4ed8;background:#dbeafe;padding:8px;border-radius:6px;font-size:11px;")
        bit_tip.setWordWrap(True); t3l.addWidget(bit_tip)
        api_info = QLabel(f"当前API: {self.cfg.get('bit_api_url', 'http://127.0.0.1:54345')}  Token: {self.cfg.get('bit_api_token', '')[:8]}...")
        api_info.setStyleSheet("color:#6b7280;font-size:10px;"); t3l.addWidget(api_info)
        t3l.addWidget(QLabel("选择比特浏览器环境:"))
        self.bit_env_combo = QComboBox(); self.bit_env_combo.setFixedHeight(30)
        self.bit_env_combo.setStyleSheet("QComboBox{border:1px solid #d1d5db;border-radius:6px;padding:0 8px;font-size:12px;}")
        t3l.addWidget(self.bit_env_combo)
        scan_bit_btn = QPushButton("🔍 获取比特浏览器环境列表"); scan_bit_btn.setFixedHeight(28)
        scan_bit_btn.setStyleSheet("QPushButton{background:#92400e;color:white;border:none;border-radius:5px;font-size:12px;padding:0 10px;}QPushButton:hover{background:#78350f;}")
        scan_bit_btn.clicked.connect(self._scan_bitbrowser); t3l.addWidget(scan_bit_btn)
        self.bit_status_lbl = QLabel(""); self.bit_status_lbl.setStyleSheet("color:#6b7280;font-size:11px;")
        self.bit_status_lbl.setWordWrap(True); t3l.addWidget(self.bit_status_lbl)
        t3l.addStretch(); tabs.addTab(t3, "🦊 比特浏览器")
        self.source_tabs = tabs; lay.addWidget(tabs)

        load_row = QHBoxLayout()
        self.load_btn = QPushButton("📂 加载 Cookie"); self.load_btn.setFixedHeight(30)
        self.load_btn.setStyleSheet("QPushButton{background:#1d4ed8;color:white;border:none;border-radius:6px;font-size:12px;padding:0 14px;}QPushButton:hover{background:#1e40af;}")
        self.load_btn.clicked.connect(self._load_cookies)
        load_row.addStretch(); load_row.addWidget(self.load_btn); lay.addLayout(load_row)

        self.status_lbl = QLabel("请先选择来源并加载")
        self.status_lbl.setStyleSheet("color:#6b7280;font-size:11px;"); lay.addWidget(self.status_lbl)

        df = QFrame(); df.setStyleSheet("border:1px solid #e5e7eb;border-radius:8px;background:white;")
        dl = QVBoxLayout(df); dl.setContentsMargins(8, 8, 8, 8)
        selrow = QHBoxLayout()
        self.select_all_cb = QCheckBox("全选"); self.select_all_cb.setStyleSheet("font-size:12px;color:#374151;font-weight:bold;")
        self.select_all_cb.toggled.connect(lambda v: [cb.setChecked(v) for cb in self._domain_checks.values()])
        selrow.addWidget(self.select_all_cb); selrow.addStretch()
        self.count_lbl = QLabel(""); self.count_lbl.setStyleSheet("color:#6b7280;font-size:11px;")
        selrow.addWidget(self.count_lbl); dl.addLayout(selrow)
        scroll = QScrollArea(); scroll.setWidgetResizable(True); scroll.setStyleSheet("QScrollArea{border:none;}")
        self.domain_container = QWidget()
        self.domain_list_layout = QVBoxLayout(self.domain_container)
        self.domain_list_layout.setContentsMargins(0, 0, 0, 0); self.domain_list_layout.setSpacing(2)
        self.domain_list_layout.addStretch(); scroll.setWidget(self.domain_container)
        scroll.setMinimumHeight(160); dl.addWidget(scroll); lay.addWidget(df, 1)

        brow = QHBoxLayout(); brow.addStretch()
        cancel = QPushButton("取消"); cancel.setFixedHeight(32)
        cancel.setStyleSheet("QPushButton{background:white;color:#374151;border:1px solid #d1d5db;border-radius:6px;font-size:13px;padding:0 14px;}")
        cancel.clicked.connect(self.reject)
        self.import_btn = QPushButton("导入选中"); self.import_btn.setFixedHeight(32)
        self.import_btn.setStyleSheet("QPushButton{background:#0f766e;color:white;border:none;border-radius:6px;font-size:13px;padding:0 14px;}QPushButton:hover{background:#0d6b63;}")
        self.import_btn.clicked.connect(self._on_import); self.import_btn.setEnabled(False)
        brow.addWidget(cancel); brow.addWidget(self.import_btn); lay.addLayout(brow)

    def _scan_profiles(self):
        try:
            import importer
            profiles = importer.list_profiles()
            self.profile_combo.clear()
            if not profiles:
                self.profile_combo.addItem("未找到 Chrome Profile")
            else:
                for name, display, mod in profiles:
                    self.profile_combo.addItem(f"{display}  [{mod}]", name)
            self.status_lbl.setText(f"找到 {len(profiles)} 个 Profile")
        except Exception as e:
            QMessageBox.warning(self, "扫描失败", str(e))

    def _scan_selfbuilt(self):
        try:
            import importer
            dirs = importer.list_self_built_profiles()
            self.selfbuilt_combo.clear()
            if not dirs:
                self.selfbuilt_combo.addItem("未找到自建浏览器目录")
            else:
                for path_str, display, port in dirs:
                    self.selfbuilt_combo.addItem(display, path_str)
            self.status_lbl.setText(f"找到 {len(dirs)} 个自建浏览器目录")
        except Exception as e:
            QMessageBox.warning(self, "扫描失败", str(e))

    def _scan_bitbrowser(self):
        from browser import bit_check_health_detail, bit_get_browsers
        api_url = self.cfg.get("bit_api_url", "http://127.0.0.1:54345")
        token   = self.cfg.get("bit_api_token", "")
        self.bit_status_lbl.setText("⏳ 正在连接比特浏览器...")
        ok, msg = bit_check_health_detail(api_url, token)
        if not ok:
            self.bit_status_lbl.setText(f"❌ {msg}")
            QMessageBox.warning(self, "连接失败", msg)
            return
        browsers = bit_get_browsers(api_url, token)
        self.bit_env_combo.clear()
        if not browsers:
            self.bit_status_lbl.setText("⚠️ 连接成功但未找到环境")
            self.bit_env_combo.addItem("未找到环境")
            return
        for b in browsers:
            bid = b.get("id", "")
            name = b.get("name", bid)
            seq = b.get("seq", "")
            label = f"[{seq}] {name}" if seq else name
            self.bit_env_combo.addItem(label, bid)
        self.bit_status_lbl.setText(f"✅ 找到 {len(browsers)} 个环境")

    def _load_cookies(self):
        tab_idx = self.source_tabs.currentIndex()
        if tab_idx == 0:
            self._current_source_type = "chrome_profile"
            pn = self.profile_combo.currentData()
            if not pn:
                QMessageBox.warning(self, "提示", "请先扫描并选择 Profile"); return
            self._current_source_id = pn
            self._worker = ImportOfflineCookiesWorker("chrome_profile", profile_name=pn)
        elif tab_idx == 1:
            self._current_source_type = "self_built"
            udd = self.selfbuilt_combo.currentData()
            if not udd:
                QMessageBox.warning(self, "提示", "请先扫描并选择自建浏览器目录"); return
            self._current_source_id = udd
            self._worker = ImportOfflineCookiesWorker("self_built", user_data_dir=udd)
        else:
            self._current_source_type = "bitbrowser_api"
            bid = self.bit_env_combo.currentData()
            if not bid:
                QMessageBox.warning(self, "提示", "请先获取比特浏览器环境列表并选择"); return
            self._current_source_id = bid
            api_url = self.cfg.get("bit_api_url", "http://127.0.0.1:54345")
            token   = self.cfg.get("bit_api_token", "")
            self._worker = ImportOfflineCookiesWorker("bitbrowser_api", api_url=api_url, browser_id=bid, token=token)

        self.status_lbl.setText("⏳ 正在读取 Cookie...")
        self._worker.finished.connect(self._on_loaded)
        self._worker.start()

    def _on_loaded(self, ok, msg, grouped):
        if not ok:
            self.status_lbl.setText(f"✗ 失败: {msg}")
            QMessageBox.warning(self, "读取失败", msg); return

        from browser import filter_auth_cookies, group_cookies_by_root_domain

        # 处理过滤和合并
        all_cookies = []
        for domain, cookies in grouped.items():
            all_cookies.extend(cookies)

        if self.filter_auth_cb.isChecked():
            all_cookies = filter_auth_cookies(all_cookies)

        if self.merge_domain_cb.isChecked():
            self._grouped = group_cookies_by_root_domain(all_cookies)
        else:
            self._grouped = {}
            for ck in all_cookies:
                domain = ck.get("domain", "unknown")
                self._grouped.setdefault(domain, []).append(ck)

        total = sum(len(v) for v in self._grouped.values())
        self.status_lbl.setText(f"✓ 过滤后: {total} 条Cookie，{len(self._grouped)} 个域")
        self._domain_checks = {}
        while self.domain_list_layout.count() > 1:
            item = self.domain_list_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        for domain, cookies in sorted(self._grouped.items(), key=lambda x: -len(x[1])):
            row = QWidget(); rl = QHBoxLayout(row)
            rl.setContentsMargins(4, 2, 4, 2); rl.setSpacing(8)
            cb = QCheckBox(domain); cb.setStyleSheet("font-size:12px;color:#374151;")
            cb.toggled.connect(self._update_count)
            self._domain_checks[domain] = cb
            cnt = QLabel(f"{len(cookies)} 条"); cnt.setStyleSheet("color:#6b7280;font-size:11px;")

            # 标注是否含登录Cookie
            auth_count = len(filter_auth_cookies(cookies))
            hint = QLabel(f"({auth_count}条认证)" if auth_count > 0 else "⚠无认证Cookie")
            hint.setStyleSheet(f"color:{'#15803d' if auth_count > 0 else '#dc2626'};font-size:10px;")

            rl.addWidget(cb, 1); rl.addWidget(cnt); rl.addWidget(hint)
            self.domain_list_layout.insertWidget(self.domain_list_layout.count() - 1, row)

        self._update_count()
        self.import_btn.setEnabled(True)

    def _update_count(self):
        sel = sum(1 for cb in self._domain_checks.values() if cb.isChecked())
        total = sum(len(self._grouped[d]) for d, cb in self._domain_checks.items() if cb.isChecked())
        self.count_lbl.setText(f"已选 {sel} 个域 / {total} 条")

    def _on_import(self):
        selected = [
            {"domain": d, "cookies": self._grouped[d], "name": d.lstrip(".")}
            for d, cb in self._domain_checks.items() if cb.isChecked()
        ]
        if not selected:
            QMessageBox.warning(self, "提示", "请至少勾选一个域"); return
        self.do_import.emit(self._current_source_type, self._current_source_id, selected)
        self.accept()


# ══════════════════════════════════════════════════════════════════
#  快速抓取对话框
# ══════════════════════════════════════════════════════════════════

class QuickCaptureDialog(QDialog):
    captured = pyqtSignal(list, str, str, dict)

    def __init__(self, browsers: list, parent=None):
        super().__init__(parent)
        self.browsers = [b for b in browsers if b.get("is_open") and b.get("port")]
        self._countdown = 18
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)
        self._worker = None
        self._saved = False
        self.setWindowTitle("快速抓取 Cookie")
        self.setMinimumWidth(440)
        self.setModal(True)
        self._build()

    def _build(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 20, 20, 16)
        lay.setSpacing(12)
        title = QLabel("⚡ 快速抓取 Cookie")
        title.setStyleSheet("font-size:15px;font-weight:bold;color:#111827;")
        lay.addWidget(title)

        brow = QHBoxLayout(); brow.addWidget(QLabel("目标浏览器:"))
        self.browser_combo = QComboBox(); self.browser_combo.setFixedHeight(30)
        self.browser_combo.setStyleSheet("QComboBox{border:1px solid #d1d5db;border-radius:6px;padding:0 8px;font-size:12px;}")
        if not self.browsers:
            self.browser_combo.addItem("⚠ 没有已打开的浏览器")
        else:
            for b in self.browsers:
                icon = BROWSER_TYPE_ICON.get(b.get("type",""), "🌐")
                self.browser_combo.addItem(f"{icon} {b['name']}  :{b['port']}", b)
        brow.addWidget(self.browser_combo, 1); lay.addLayout(brow)

        nrow = QHBoxLayout(); nrow.addWidget(QLabel("账号名称:"))
        self.name_edit = QLineEdit(); self.name_edit.setPlaceholderText("例: 主账号_用户名")
        self.name_edit.setFixedHeight(30); self.name_edit.setStyleSheet("QLineEdit{border:1px solid #d1d5db;border-radius:6px;padding:0 8px;font-size:12px;}")
        nrow.addWidget(self.name_edit, 1); lay.addLayout(nrow)

        tip = QLabel("点击「开始」后，请在浏览器中完成登录。\n18 秒后自动抓取，也可点「⚡ 立即抓取」提前保存。")
        tip.setStyleSheet("color:#6b7280;font-size:12px;background:#f8fafc;padding:8px;border-radius:6px;")
        tip.setWordWrap(True); lay.addWidget(tip)

        self.progress = QProgressBar(); self.progress.setRange(0, 18); self.progress.setValue(0)
        self.progress.setFixedHeight(10)
        self.progress.setStyleSheet("QProgressBar{border:none;border-radius:5px;background:#f3f4f6;}QProgressBar::chunk{background:#0f766e;border-radius:5px;}")
        self.progress.setVisible(False); lay.addWidget(self.progress)

        self.countdown_lbl = QLabel(""); self.countdown_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.countdown_lbl.setStyleSheet("font-size:26px;font-weight:bold;color:#0f766e;")
        self.countdown_lbl.setVisible(False); lay.addWidget(self.countdown_lbl)

        self.status_lbl = QLabel(""); self.status_lbl.setStyleSheet("color:#6b7280;font-size:11px;")
        lay.addWidget(self.status_lbl)

        brow2 = QHBoxLayout(); brow2.addStretch()
        self.cancel_btn = QPushButton("取消"); self.cancel_btn.setFixedHeight(32)
        self.cancel_btn.setStyleSheet("QPushButton{background:white;color:#374151;border:1px solid #d1d5db;border-radius:6px;font-size:13px;padding:0 14px;}")
        self.cancel_btn.clicked.connect(self.reject)
        self.start_btn = QPushButton("▶ 开始"); self.start_btn.setFixedHeight(32)
        self.start_btn.setStyleSheet("QPushButton{background:#0f766e;color:white;border:none;border-radius:6px;font-size:13px;padding:0 14px;}")
        self.start_btn.clicked.connect(self._on_start)
        self.now_btn = QPushButton("⚡ 立即抓取"); self.now_btn.setFixedHeight(32)
        self.now_btn.setStyleSheet("QPushButton{background:#1d4ed8;color:white;border:none;border-radius:6px;font-size:13px;padding:0 14px;}")
        self.now_btn.clicked.connect(self._do_capture); self.now_btn.setVisible(False)
        brow2.addWidget(self.cancel_btn); brow2.addWidget(self.start_btn); brow2.addWidget(self.now_btn)
        lay.addLayout(brow2)

    def _on_start(self):
        if not self.name_edit.text().strip():
            QMessageBox.warning(self, "提示", "请输入账号名称"); return
        if not self.browser_combo.currentData():
            QMessageBox.warning(self, "提示", "没有可用浏览器"); return
        self.start_btn.setEnabled(False); self.progress.setVisible(True)
        self.countdown_lbl.setVisible(True); self.now_btn.setVisible(True)
        self._countdown = 18; self._timer.start(); self._update_display()
        self.status_lbl.setText("⏳ 请在浏览器中完成登录，18秒后自动抓取...")

    def _tick(self):
        self._countdown -= 1; self._update_display()
        if self._countdown <= 0:
            self._timer.stop(); self._do_capture()

    def _update_display(self):
        self.progress.setValue(18 - self._countdown)
        self.countdown_lbl.setText(str(self._countdown))

    def _do_capture(self):
        if self._saved: return
        self._timer.stop()
        b = self.browser_combo.currentData()
        if not b: return
        port = int(b.get("port", 0))
        self.now_btn.setEnabled(False); self.status_lbl.setText("⏳ 正在抓取...")
        self._worker = CaptureCookieWorker(port)
        self._worker.finished.connect(lambda ok, msg, ck, url: self._on_captured(ok, msg, ck, url, b))
        self._worker.start()

    def _on_captured(self, ok, msg, cookies, url, browser_info):
        if self._saved: return
        if ok:
            self._saved = True
            card_name = self.name_edit.text().strip()
            self.captured.emit(cookies, url, card_name, browser_info)
            self.accept()
        else:
            self.status_lbl.setText(f"抓取失败: {msg}")
            self.now_btn.setEnabled(True)


# ══════════════════════════════════════════════════════════════════
#  在线导入对话框（直接从运行中的浏览器提取，无倒计时）
# ══════════════════════════════════════════════════════════════════

class OnlineImportDialog(QDialog):
    captured = pyqtSignal(list, str, str, dict)

    def __init__(self, browsers: list, cfg: dict, parent=None):
        super().__init__(parent)
        self.browsers = [
            b for b in browsers
            if (b.get("type") == "chrome_profile") or (b.get("is_open") and b.get("port"))
        ]
        self.cfg = cfg
        self._worker = None
        self._saved = False
        self.setWindowTitle("在线导入 Cookie")
        self.setMinimumWidth(460)
        self.setModal(True)
        self._build()

    def _build(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 20, 20, 16)
        lay.setSpacing(12)

        title = QLabel("🌐 在线导入 Cookie")
        title.setStyleSheet("font-size:15px;font-weight:bold;color:#111827;")
        lay.addWidget(title)

        tip = QLabel(
            "可直接从运行中的浏览器提取 Cookie。\n"
            "系统 Chrome Profile 也会显示，并从对应 Profile 数据库读取 Cookie。"
        )
        tip.setStyleSheet("color:#1d4ed8;background:#dbeafe;padding:8px;border-radius:6px;font-size:12px;")
        tip.setWordWrap(True)
        lay.addWidget(tip)

        brow = QHBoxLayout()
        brow.addWidget(QLabel("目标浏览器:"))
        self.browser_combo = QComboBox()
        self.browser_combo.setFixedHeight(30)
        self.browser_combo.setStyleSheet("QComboBox{border:1px solid #d1d5db;border-radius:6px;padding:0 8px;font-size:12px;}")
        if not self.browsers:
            self.browser_combo.addItem("⚠ 没有已打开的浏览器")
        else:
            for b in self.browsers:
                icon = BROWSER_TYPE_ICON.get(b.get("type", ""), "🌐")
                if b.get("type") == "chrome_profile":
                    pn = b.get("profile_name", "")
                    dn = b.get("display_name", pn)
                    self.browser_combo.addItem(f"{icon} [系统Chrome] {dn}（{pn}）", b)
                else:
                    self.browser_combo.addItem(f"{icon} {b['name']}  :{b['port']}", b)
        brow.addWidget(self.browser_combo, 1)
        lay.addLayout(brow)

        nrow = QHBoxLayout()
        nrow.addWidget(QLabel("账号名称:"))
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("例: 主账号_用户名")
        self.name_edit.setFixedHeight(30)
        self.name_edit.setStyleSheet("QLineEdit{border:1px solid #d1d5db;border-radius:6px;padding:0 8px;font-size:12px;}")
        nrow.addWidget(self.name_edit, 1)
        lay.addLayout(nrow)

        self.status_lbl = QLabel("")
        self.status_lbl.setStyleSheet("color:#6b7280;font-size:11px;")
        lay.addWidget(self.status_lbl)

        brow2 = QHBoxLayout()
        brow2.addStretch()
        self.cancel_btn = QPushButton("取消")
        self.cancel_btn.setFixedHeight(32)
        self.cancel_btn.setStyleSheet("QPushButton{background:white;color:#374151;border:1px solid #d1d5db;border-radius:6px;font-size:13px;padding:0 14px;}")
        self.cancel_btn.clicked.connect(self.reject)
        self.capture_btn = QPushButton("⚡ 立即提取")
        self.capture_btn.setFixedHeight(32)
        self.capture_btn.setStyleSheet("QPushButton{background:#7c3aed;color:white;border:none;border-radius:6px;font-size:13px;padding:0 14px;}QPushButton:hover{background:#6d28d9;}")
        self.capture_btn.clicked.connect(self._do_capture)
        brow2.addWidget(self.cancel_btn)
        brow2.addWidget(self.capture_btn)
        lay.addLayout(brow2)

    def _do_capture(self):
        if self._saved:
            return
        if not self.name_edit.text().strip():
            QMessageBox.warning(self, "提示", "请输入账号名称")
            return
        b = self.browser_combo.currentData()
        if not b:
            QMessageBox.warning(self, "提示", "没有可用浏览器")
            return
        self.capture_btn.setEnabled(False)
        self.status_lbl.setText("⏳ 正在提取 Cookie...")
        btype = b.get("type", "")
        if btype == "bitbrowser":
            from workers import BitCaptureCookieWorker
            api_url = self.cfg.get("bit_api_url", "http://127.0.0.1:54345")
            token = self.cfg.get("bit_api_token", "")
            browser_id = b.get("id", "")
            self._worker = BitCaptureCookieWorker(api_url, browser_id, token)
            self._worker.finished.connect(lambda ok, msg, ck: self._on_bit_captured(ok, msg, ck, b))
        elif btype == "chrome_profile":
            from workers import ChromeProfileCaptureWorker
            profile_name = b.get("profile_name", "")
            self._worker = ChromeProfileCaptureWorker(profile_name)
            self._worker.finished.connect(lambda ok, msg, ck, url: self._on_captured(ok, msg, ck, url, b))
        else:
            from workers import CaptureCookieWorker
            port = int(b.get("port", 0))
            self._worker = CaptureCookieWorker(port)
            self._worker.finished.connect(lambda ok, msg, ck, url: self._on_captured(ok, msg, ck, url, b))
        self._worker.start()

    def _on_captured(self, ok, msg, cookies, url, browser_info):
        if self._saved:
            return
        if ok:
            self._saved = True
            card_name = self.name_edit.text().strip()
            self.captured.emit(cookies, url, card_name, browser_info)
            self.accept()
        else:
            self.status_lbl.setText(f"提取失败: {msg}")
            self.capture_btn.setEnabled(True)

    def _on_bit_captured(self, ok, msg, cookies, browser_info):
        if self._saved:
            return
        if ok:
            self._saved = True
            card_name = self.name_edit.text().strip()
            url = f"https://{browser_info.get('name', '')}"
            self.captured.emit(cookies, url, card_name, browser_info)
            self.accept()
        else:
            self.status_lbl.setText(f"提取失败: {msg}")
            self.capture_btn.setEnabled(True)


# ══════════════════════════════════════════════════════════════════
#  指定打开对话框
# ══════════════════════════════════════════════════════════════════

class InjectDialog(QDialog):
    confirmed = pyqtSignal(dict, int, str, str, str)

    def __init__(self, card: dict, browsers: list, parent=None):
        super().__init__(parent)
        self.card = card
        self.browsers = browsers
        self.setWindowTitle("指定打开 —— 选择目标浏览器")
        self.setMinimumWidth(520)
        self.setModal(True)
        self._build()

    def _build(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 20, 20, 16)
        lay.setSpacing(12)

        title = QLabel(f"指定打开：{self.card.get('name', '')}")
        title.setStyleSheet("font-size:15px;font-weight:bold;color:#111827;")
        lay.addWidget(title)

        src = self.card.get("browser_source") or {}
        src_type = src.get("type", "")
        src_info_map = {
            "chrome_profile": f"来源：系统Chrome · {src.get('display_name', src.get('profile_name', ''))}",
            "self_built": f"来源：自建浏览器 · 端口{src.get('port', '')}",
            "bitbrowser": f"来源：比特浏览器 · {src.get('name', '')}",
        }
        src_info = QLabel(f"ℹ️ {src_info_map.get(src_type, '来源：未知')}")
        src_info.setStyleSheet("color:#1d4ed8;background:#dbeafe;padding:6px 10px;border-radius:6px;font-size:11px;")
        lay.addWidget(src_info)

        g1 = QGroupBox("目标浏览器")
        g1.setStyleSheet("QGroupBox{font-size:12px;color:#374151;border:1px solid #e5e7eb;border-radius:8px;margin-top:8px;padding-top:10px;}")
        g1l = QVBoxLayout(g1)
        self.browser_combo = QComboBox(); self.browser_combo.setFixedHeight(32)
        self.browser_combo.setStyleSheet("QComboBox{border:1px solid #d1d5db;border-radius:6px;padding:0 10px;font-size:12px;}")

        if not self.browsers:
            self.browser_combo.addItem("⚠ 未检测到浏览器，请先扫描", None)
        else:
            open_browsers = [b for b in self.browsers if b.get("is_open") and b.get("port")]
            profile_browsers = [b for b in self.browsers if b.get("type") == "chrome_profile"]
            for b in open_browsers:
                icon = BROWSER_TYPE_ICON.get(b.get("type",""), "🌐")
                type_label = {"self_built": "自建", "bitbrowser": "比特"}.get(b.get("type",""), "")
                self.browser_combo.addItem(f"{icon} [{type_label}] {b['name']}  :{b['port']}  🟢 可注入", b)
            for b in profile_browsers:
                pn = b.get("profile_name", ""); dn = b.get("display_name", pn)
                self.browser_combo.addItem(f"🌐 [系统Chrome] {dn}（{pn}）  ⚪ 仅原登录态打开", b)

        g1l.addWidget(self.browser_combo)
        self.method_hint = QLabel(""); self.method_hint.setStyleSheet("color:#6b7280;font-size:11px;padding-top:4px;")
        self.method_hint.setWordWrap(True); g1l.addWidget(self.method_hint)
        self.browser_combo.currentIndexChanged.connect(self._on_browser_changed)
        self._on_browser_changed(0)
        lay.addWidget(g1)

        g2 = QGroupBox("注入方式（仅对有调试端口的浏览器有效）")
        g2.setStyleSheet("QGroupBox{font-size:12px;color:#374151;border:1px solid #e5e7eb;border-radius:8px;margin-top:8px;padding-top:10px;}")
        g2l = QVBoxLayout(g2)
        self.r_inject = QRadioButton("CDP 注入模式（推荐：通过 DevTools 协议直接写入内存，浏览器运行中使用）")
        self.r_inject.setChecked(True)
        self.r_db = QRadioButton("数据库写入（直写 SQLite，重启浏览器后生效，需浏览器已关闭）")
        for r in [self.r_inject, self.r_db]:
            r.setStyleSheet("font-size:12px;color:#374151;"); g2l.addWidget(r)
        lay.addWidget(g2)

        brow = QHBoxLayout(); brow.addStretch()
        cancel = QPushButton("取消"); cancel.setFixedHeight(32)
        cancel.setStyleSheet("QPushButton{background:white;color:#374151;border:1px solid #d1d5db;border-radius:6px;font-size:13px;padding:0 16px;}")
        cancel.clicked.connect(self.reject)
        ok_btn = QPushButton("确认"); ok_btn.setFixedHeight(32)
        ok_btn.setStyleSheet("QPushButton{background:#1d4ed8;color:white;border:none;border-radius:6px;font-size:13px;padding:0 16px;}")
        ok_btn.clicked.connect(self._on_ok)
        brow.addWidget(cancel); brow.addWidget(ok_btn); lay.addLayout(brow)

    def _on_browser_changed(self, idx):
        b = self.browser_combo.currentData()
        if not b:
            self.method_hint.setText(""); return
        btype = b.get("type", "")
        if btype == "chrome_profile":
            pn = b.get("profile_name", ""); dn = b.get("display_name", pn)
            self.method_hint.setText(
                f"⚠ 系统 Chrome Profile ({dn}) 将写入 Cookie 数据库（需目标 Profile 的 Chrome 窗口关闭）。"
            )
        else:
            port = b.get("port", 0)
            if port:
                self.method_hint.setText(f"✓ 端口 {port} 可用，将通过 CDP 注入 Cookie。")
            else:
                self.method_hint.setText("⚠ 此浏览器未运行，请先打开它。")

    def _on_ok(self):
        b = self.browser_combo.currentData()
        if not b:
            QMessageBox.warning(self, "提示", "请先扫描并选择浏览器"); return
        btype = b.get("type", "")
        if btype == "chrome_profile":
            # 写入目标 Profile 的 Cookie 数据库
            from pathlib import Path as _Path
            from browser import find_cookie_db_for_udd
            udd = b.get("user_data_dir", "")
            profile_name = b.get("profile_name", "")
            profile_udd = str(_Path(udd) / profile_name) if udd and profile_name else udd
            db_path, actual_udd = find_cookie_db_for_udd(profile_udd)
            if not db_path:
                QMessageBox.warning(self, "提示", f"找不到 Profile '{profile_name}' 的 Cookie 数据库，请确认该 Profile 的 Chrome 窗口已完全关闭")
                return
            self.confirmed.emit(self.card, 0, "db_write", profile_udd, "chrome_profile")
            self.accept(); return
        port = int(b.get("port", 0))
        if not port:
            QMessageBox.warning(self, "提示", "所选浏览器未运行，请先打开它"); return
        method = "inject" if self.r_inject.isChecked() else "db_write"
        udd = b.get("user_data_dir", "")
        self.confirmed.emit(self.card, port, method, udd, btype)
        self.accept()


# ══════════════════════════════════════════════════════════════════
#  设置对话框
# ══════════════════════════════════════════════════════════════════

class SettingsDialog(QDialog):
    settings_saved = pyqtSignal(dict)

    def __init__(self, cfg: dict, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.setWindowTitle("设置")
        self.setMinimumWidth(480)
        self.setModal(True)
        self._build()

    def _build(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 20, 20, 16)
        lay.setSpacing(12)
        title = QLabel("⚙ 设置"); title.setStyleSheet("font-size:15px;font-weight:bold;color:#111827;")
        lay.addWidget(title)
        es = "QLineEdit{border:1px solid #d1d5db;border-radius:6px;padding:0 8px;font-size:12px;}"
        form = QFormLayout(); form.setSpacing(10)
        self.bit_url = QLineEdit(self.cfg.get("bit_api_url", "http://127.0.0.1:54345"))
        self.bit_url.setFixedHeight(30); self.bit_url.setStyleSheet(es)
        self.bit_token = QLineEdit(self.cfg.get("bit_api_token", ""))
        self.bit_token.setFixedHeight(30); self.bit_token.setStyleSheet(es)
        form.addRow("比特浏览器 API 地址:", self.bit_url)
        form.addRow("比特浏览器 Token:", self.bit_token)
        lay.addLayout(form)

        bit_tip = QLabel("Token 在：比特浏览器 → 设置 → 本地API → Token")
        bit_tip.setStyleSheet("color:#6b7280;font-size:11px;"); lay.addWidget(bit_tip)

        test_row = QHBoxLayout()
        test_btn = QPushButton("🔌 测试比特浏览器连接"); test_btn.setFixedHeight(30)
        test_btn.setStyleSheet("QPushButton{background:#92400e;color:white;border:none;border-radius:6px;font-size:12px;padding:0 12px;}QPushButton:hover{background:#78350f;}")
        test_btn.clicked.connect(self._test_connection)
        test_row.addWidget(test_btn)
        self.test_result_lbl = QLabel(""); self.test_result_lbl.setStyleSheet("color:#6b7280;font-size:11px;")
        self.test_result_lbl.setWordWrap(True)
        test_row.addWidget(self.test_result_lbl, 1); lay.addLayout(test_row)

        brow = QHBoxLayout(); brow.addStretch()
        cancel = QPushButton("取消"); cancel.setFixedHeight(32)
        cancel.setStyleSheet("QPushButton{background:white;color:#374151;border:1px solid #d1d5db;border-radius:6px;font-size:13px;padding:0 14px;}")
        cancel.clicked.connect(self.reject)
        save = QPushButton("保存"); save.setFixedHeight(32)
        save.setStyleSheet("QPushButton{background:#0f766e;color:white;border:none;border-radius:6px;font-size:13px;padding:0 14px;}")
        save.clicked.connect(lambda: (
            self.settings_saved.emit({"bit_api_url": self.bit_url.text().strip(), "bit_api_token": self.bit_token.text().strip()}),
            self.accept(),
        ))
        brow.addWidget(cancel); brow.addWidget(save); lay.addLayout(brow)

    def _test_connection(self):
        from browser import bit_check_health_detail
        api_url = self.bit_url.text().strip()
        token = self.bit_token.text().strip()
        ok, msg = bit_check_health_detail(api_url, token)
        if ok:
            self.test_result_lbl.setText("✅ 连接成功")
            self.test_result_lbl.setStyleSheet("color:#15803d;font-size:11px;")
        else:
            self.test_result_lbl.setText(f"❌ {msg}")
            self.test_result_lbl.setStyleSheet("color:#dc2626;font-size:11px;")


# ══════════════════════════════════════════════════════════════════
#  主窗口
# ══════════════════════════════════════════════════════════════════

GROUP_ORDER = ["chrome_profile", "self_built", "bitbrowser", "unknown"]
GROUP_NAMES = {
    "chrome_profile": "🌐 系统 Chrome",
    "self_built":     "🔧 自建浏览器",
    "bitbrowser":     "🦊 比特浏览器",
    "unknown":        "❓ 未知来源",
}
SUB_GROUP_BG = {
    "chrome_profile": "#eff6ff", "self_built": "#f0fdf4",
    "bitbrowser": "#fffbeb", "unknown": "#f9fafb",
}
SUB_GROUP_FG = {
    "chrome_profile": "#1e40af", "self_built": "#166534",
    "bitbrowser": "#92400e", "unknown": "#6b7280",
}


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.data_lock = threading.Lock()
        self.cfg = data_module.load_cfg()
        self.app_data = data_module.load_data()
        self._active_workers: list = []
        self._available_browsers: list = []
        self._cards_widgets: dict = {}  # card_id -> CookieCard
        self._group_sections: dict = {}
        self._group_headers: dict = {}
        self._subgroup_meta: dict = {}
        self._card_group_map: dict = {}
        self._select_mode = False
        self._selected_ids: set = set()
        self._test_workers: list = []

        self.setWindowTitle("Cookie 卡片管理器 v5.0")
        self.setMinimumSize(1100, 680)
        self.resize(1440, 860)
        self.toast = Toast()
        self._search_timer = QTimer()
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(450)
        self._search_timer.timeout.connect(lambda: self._apply_search_filter(self.search_edit.text()))
        self._init_ui()

    def _init_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._build_topbar())

        body_w = QWidget()
        body_l = QHBoxLayout(body_w)
        body_l.setContentsMargins(0, 0, 0, 0)
        body_l.setSpacing(0)
        body_l.addWidget(self._build_main_area(), 1)
        self.log = LogPanel()
        body_l.addWidget(self.log)
        root.addWidget(body_w, 1)
        self.setStyleSheet(
            "QMainWindow{background:white;}"
            "QWidget{font-family:'Microsoft YaHei UI','PingFang SC',sans-serif;}"
        )
        self._rebuild_all_groups()

    def _build_topbar(self) -> QWidget:
        bar = QWidget(); bar.setFixedHeight(56)
        bar.setStyleSheet("background:white;border-bottom:1px solid #e5e7eb;")
        lay = QHBoxLayout(bar); lay.setContentsMargins(16, 0, 16, 0); lay.setSpacing(6)

        logo = QLabel("🍪 Cookie 卡片管理器 v5.0")
        logo.setStyleSheet("font-size:15px;font-weight:bold;color:#0f766e;"); lay.addWidget(logo)
        sep = QFrame(); sep.setFrameShape(QFrame.Shape.VLine); sep.setStyleSheet("color:#e5e7eb;"); lay.addWidget(sep)

        # 搜索框
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("🔍 搜索域名...")
        self.search_edit.setFixedHeight(32); self.search_edit.setFixedWidth(200)
        self.search_edit.setStyleSheet("QLineEdit{border:1px solid #d1d5db;border-radius:16px;padding:0 12px;font-size:12px;background:#f9fafb;}QLineEdit:focus{border-color:#0f766e;background:white;}")
        self.search_edit.textChanged.connect(self._on_search_changed)
        lay.addWidget(self.search_edit)

        # 搜索备注/标题选项
        self.search_remark_cb = QCheckBox("备注")
        self.search_remark_cb.setStyleSheet("font-size:11px;color:#6b7280;")
        self.search_remark_cb.setToolTip("勾选后同时搜索备注内容")
        self.search_remark_cb.toggled.connect(self._on_search_changed)
        lay.addWidget(self.search_remark_cb)

        self.search_title_cb = QCheckBox("标题")
        self.search_title_cb.setStyleSheet("font-size:11px;color:#6b7280;")
        self.search_title_cb.setToolTip("勾选后同时搜索测试标题")
        self.search_title_cb.toggled.connect(self._on_search_changed)
        lay.addWidget(self.search_title_cb)
        lay.addStretch()

        def _btn(text, style="", tip=""):
            b = QPushButton(text); b.setFixedHeight(32)
            b.setStyleSheet(style or (
                "QPushButton{background:white;color:#374151;border:1px solid #d1d5db;"
                "border-radius:6px;font-size:12px;padding:0 10px;}"
                "QPushButton:hover{background:#f9fafb;}"
            ))
            if tip: b.setToolTip(tip)
            return b

        # ── 新建/打开浏览器按钮（替代原来的浏览器管理）──
        open_browser_btn = _btn("🖥 打开浏览器",
            "QPushButton{background:#7c3aed;color:white;border:none;border-radius:6px;font-size:12px;padding:0 10px;}QPushButton:hover{background:#6d28d9;}",
            "扫描/打开/新建浏览器")
        open_browser_btn.clicked.connect(self._on_open_browser_dialog)
        lay.addWidget(open_browser_btn)

        capture_btn = _btn("⚡ 快速抓取",
            "QPushButton{background:#0f766e;color:white;border:none;border-radius:6px;font-size:12px;padding:0 12px;}QPushButton:hover{background:#0d6b63;}",
            "从已打开的浏览器抓取 Cookie")
        capture_btn.clicked.connect(self._on_quick_capture)
        lay.addWidget(capture_btn)

        online_import_btn = _btn("🌐 在线导入",
            "QPushButton{background:#7c3aed;color:white;border:none;border-radius:6px;font-size:12px;padding:0 12px;}QPushButton:hover{background:#6d28d9;}",
            "从运行中的浏览器直接提取Cookie（无需倒计时）")
        online_import_btn.clicked.connect(self._on_online_import)
        lay.addWidget(online_import_btn)

        import_btn = _btn("📥 离线导入", tip="从浏览器本地文件/比特API读取 Cookie")
        import_btn.clicked.connect(self._on_offline_import)
        lay.addWidget(import_btn)

        self.scan_btn = _btn("🔄 刷新状态", tip="重新扫描所有浏览器运行状态")
        self.scan_btn.clicked.connect(self._on_scan_browsers)
        lay.addWidget(self.scan_btn)

        self.browser_status_lbl = QLabel("未扫描")
        self.browser_status_lbl.setStyleSheet("color:#6b7280;font-size:11px;background:#f3f4f6;padding:3px 10px;border-radius:10px;")
        lay.addWidget(self.browser_status_lbl)

        # 选择模式按钮
        self.select_mode_btn = _btn("☑ 选择模式",
            "QPushButton{background:white;color:#374151;border:1px solid #d1d5db;border-radius:6px;font-size:12px;padding:0 10px;}QPushButton:hover{background:#f9fafb;}",
            "开启卡片多选模式，进行批量测试等操作")
        self.select_mode_btn.setCheckable(True)
        self.select_mode_btn.clicked.connect(self._on_toggle_select_mode)
        lay.addWidget(self.select_mode_btn)

        settings_btn = _btn("⚙ 设置")
        settings_btn.clicked.connect(self._on_settings)
        lay.addWidget(settings_btn)

        self.log_btn = _btn("📋 日志")
        self.log_btn.setCheckable(True); self.log_btn.setChecked(True)
        self.log_btn.setStyleSheet(
            "QPushButton{background:#f8fafc;color:#64748b;border:1px solid #d1d5db;border-radius:6px;font-size:12px;padding:0 10px;}"
            "QPushButton:checked{background:#e0f2fe;color:#0369a1;border-color:#7dd3fc;}"
        )
        self.log_btn.clicked.connect(lambda v: self.log.setVisible(v))
        lay.addWidget(self.log_btn)
        return bar

    def _build_main_area(self) -> QWidget:
        w = QWidget(); lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(0)

        # 统计/控制栏
        stats_bar = QWidget(); stats_bar.setFixedHeight(40)
        stats_bar.setStyleSheet("background:#f8fafc;border-bottom:1px solid #e5e7eb;")
        sl = QHBoxLayout(stats_bar); sl.setContentsMargins(16, 0, 16, 0)
        self.stats_lbl = QLabel("共 0 张卡片"); self.stats_lbl.setStyleSheet("color:#6b7280;font-size:12px;")
        sl.addWidget(self.stats_lbl)
        sl.addStretch()

        # 选择模式工具栏（默认隐藏）
        self.select_toolbar = QWidget()
        sel_lay = QHBoxLayout(self.select_toolbar); sel_lay.setContentsMargins(0, 0, 0, 0); sel_lay.setSpacing(6)
        self.select_all_btn = QPushButton("全选"); self.select_all_btn.setFixedHeight(26)
        self.select_all_btn.setStyleSheet("QPushButton{background:#e0f2fe;color:#0369a1;border:1px solid #7dd3fc;border-radius:5px;font-size:11px;padding:0 10px;}")
        self.select_all_btn.clicked.connect(self._select_all)
        sel_desel_btn = QPushButton("取消全选"); sel_desel_btn.setFixedHeight(26)
        sel_desel_btn.setStyleSheet("QPushButton{background:white;color:#6b7280;border:1px solid #d1d5db;border-radius:5px;font-size:11px;padding:0 10px;}")
        sel_desel_btn.clicked.connect(self._deselect_all)
        self.test_btn = QPushButton("🧪 测试选中"); self.test_btn.setFixedHeight(26)
        self.test_btn.setStyleSheet("QPushButton{background:#1d4ed8;color:white;border:none;border-radius:5px;font-size:11px;padding:0 10px;}QPushButton:hover{background:#1e40af;}")
        self.test_btn.clicked.connect(self._on_test_selected)
        self.selected_count_lbl = QLabel("已选 0 张"); self.selected_count_lbl.setStyleSheet("color:#6b7280;font-size:11px;")
        sel_lay.addWidget(QLabel("选择模式:")); sel_lay.addWidget(self.select_all_btn)
        sel_lay.addWidget(sel_desel_btn); sel_lay.addWidget(self.test_btn)
        sel_lay.addWidget(self.selected_count_lbl)
        self.select_toolbar.setVisible(False); sl.addWidget(self.select_toolbar)

        sl.addWidget(QLabel("列数:"))
        self.cols_spin = QSpinBox(); self.cols_spin.setRange(1, 8); self.cols_spin.setValue(4)
        self.cols_spin.setFixedWidth(55); self.cols_spin.setFixedHeight(28)
        self.cols_spin.setStyleSheet("QSpinBox{border:1px solid #d1d5db;border-radius:4px;padding:0 4px;font-size:11px;}")
        self.cols_spin.valueChanged.connect(self._on_cols_changed)
        sl.addWidget(self.cols_spin)
        lay.addWidget(stats_bar)

        scroll = QScrollArea(); scroll.setWidgetResizable(True)
        scroll.setStyleSheet("QScrollArea{border:none;background:#f9fafb;}")
        self.cards_container = QWidget(); self.cards_container.setStyleSheet("background:#f9fafb;")
        self.cards_main_layout = QVBoxLayout(self.cards_container)
        self.cards_main_layout.setContentsMargins(16, 12, 16, 16)
        self.cards_main_layout.setSpacing(10)
        self.cards_main_layout.addStretch()
        self.empty_lbl = QLabel("暂无卡片 —— 点击「⚡ 快速抓取」或「📥 离线导入」添加")
        self.empty_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_lbl.setStyleSheet("color:#9ca3af;font-size:14px;padding:60px;")
        self.cards_main_layout.insertWidget(0, self.empty_lbl)
        scroll.setWidget(self.cards_container); lay.addWidget(scroll, 1)
        return w

    # ── 搜索 ────────────────────────────────────────────────────────

    def _on_search_changed(self):
        self._search_timer.start()  # 300ms 防抖，每次输入重置计时器

    def _card_matches_filter(self, card: dict, q: str) -> bool:
        if not q:
            return True
        q = q.lower()
        search_remark = self.search_remark_cb.isChecked()
        search_title = self.search_title_cb.isChecked()
        return (
            q in card.get("name", "").lower()
            or q in card.get("url", "").lower()
            or q in card.get("open_url", "").lower()
            or q in card.get("domain", "").lower()
            or (search_remark and q in card.get("remark", "").lower())
            or (search_title and q in card.get("test_title", "").lower())
        )

    def _filter_cards(self, cards: list, q: str) -> list:
        return [c for c in cards if self._card_matches_filter(c, q)]

    def _apply_search_filter(self, filter_text=""):
        filter_text = (filter_text or "").strip()
        all_cards = self.app_data.get("cards", [])
        matched_ids = {
            card.get("id", "")
            for card in all_cards
            if self._card_matches_filter(card, filter_text)
        }

        self.cards_container.setUpdatesEnabled(False)
        try:
            for card_id, widget in self._cards_widgets.items():
                widget.setVisible(card_id in matched_ids)
            visible_total, has_any = self._update_group_and_subgroup_counts(matched_ids)

            total = len(all_cards)
            self.stats_lbl.setText(
                f"共 {total} 张卡片" + (f"  搜索: {visible_total} 结果" if filter_text else "")
            )
            self.empty_lbl.setVisible(not has_any)
        finally:
            self.cards_container.setUpdatesEnabled(True)
            self.cards_container.update()

    def _make_card_widget(self, card: dict, color_idx: int = 0) -> CookieCard:
        cid = card["id"]
        w = CookieCard(card, color_idx, self._select_mode)
        w.default_open_clicked.connect(self._on_default_open)
        w.inject_clicked.connect(self._on_inject_open)
        w.delete_clicked.connect(self._on_delete_card)
        w.remark_clicked.connect(self._on_remark)
        w.open_url_clicked.connect(self._on_edit_open_url)
        w.select_changed.connect(self._on_card_select_changed)
        if cid in self._selected_ids:
            w.set_selected(True)
        return w

    def _group_type_order(self, gtype: str) -> int:
        try:
            return GROUP_ORDER.index(gtype)
        except ValueError:
            return len(GROUP_ORDER)

    def _update_group_and_subgroup_counts(self, matched_ids: set[str]):
        total_visible = 0
        has_any = False
        for sub_key, meta in self._subgroup_meta.items():
            visible_count = sum(1 for cid in meta["card_ids"] if cid in matched_ids)
            if meta.get("header"):
                meta["header"].set_count(visible_count)
            meta["section"].setVisible(visible_count > 0)
            meta["flow"].refresh_layout()
        for gtype, meta in self._group_sections.items():
            visible_count = 0
            for sub_key in meta.get("sub_keys", []):
                sub_meta = self._subgroup_meta.get(sub_key)
                if not sub_meta:
                    continue
                count = sum(1 for cid in sub_meta["card_ids"] if cid in matched_ids)
                if count > 0:
                    visible_count += count
            header = self._group_headers.get(gtype)
            if header:
                header.set_count(visible_count)
            meta["section"].setVisible(visible_count > 0)
            total_visible += visible_count
            has_any = has_any or visible_count > 0
        return total_visible, has_any

    def _insert_card_incremental(self, card: dict, apply_filter: bool = True) -> bool:
        gtype = (card.get("browser_source") or {}).get("type", "unknown")
        sub_key = get_card_sub_group(card)
        if gtype not in self._group_sections or sub_key not in self._subgroup_meta:
            return False

        sub_meta = self._subgroup_meta[sub_key]
        color_idx = len(sub_meta["card_ids"])
        widget = self._make_card_widget(card, color_idx)
        cid = card["id"]

        self.cards_container.setUpdatesEnabled(False)
        try:
            self._cards_widgets[cid] = widget
            self._card_group_map[cid] = (gtype, sub_key)
            sub_meta["card_ids"].append(cid)
            sub_meta["flow"].add_card(widget)
            widget.show()
            if apply_filter:
                self._apply_search_filter(self.search_edit.text())
        finally:
            self.cards_container.setUpdatesEnabled(True)
            self.cards_container.update()
        return True

    def _remove_card_incremental(self, cid: str) -> bool:
        if cid not in self._cards_widgets or cid not in self._card_group_map:
            return False
        gtype, sub_key = self._card_group_map[cid]
        sub_meta = self._subgroup_meta.get(sub_key)
        group_meta = self._group_sections.get(gtype)
        if not sub_meta or not group_meta:
            return False

        if len(sub_meta["card_ids"]) <= 1:
            return False

        widget = self._cards_widgets.pop(cid)
        self._card_group_map.pop(cid, None)
        self._selected_ids.discard(cid)

        self.cards_container.setUpdatesEnabled(False)
        try:
            if cid in sub_meta["card_ids"]:
                sub_meta["card_ids"].remove(cid)
            sub_meta["flow"].remove_card(widget)
            widget.deleteLater()
            self._apply_search_filter(self.search_edit.text())
        finally:
            self.cards_container.setUpdatesEnabled(True)
            self.cards_container.update()
        return True

    # ── 两级分组刷新 ─────────────────────────────────────────────

    def _rebuild_all_groups(self, filter_text=""):
        all_cards = self.app_data.get("cards", [])
        hierarchical = group_cards_hierarchical(all_cards)
        cols = self.cols_spin.value()
        self.cards_container.setUpdatesEnabled(False)
        try:
            for sec_meta in self._group_sections.values():
                self.cards_main_layout.removeWidget(sec_meta["section"])
                sec_meta["section"].hide()
                sec_meta["section"].deleteLater()

            self._group_sections.clear()
            self._group_headers.clear()
            self._subgroup_meta.clear()
            self._card_group_map.clear()
            self._cards_widgets.clear()

            for gtype in GROUP_ORDER:
                sub_groups = hierarchical.get(gtype, {})
                if not sub_groups:
                    continue

                _, fg, bg = SRC_TYPE_LABEL.get(gtype, SRC_TYPE_LABEL[""])
                total_type = sum(len(v) for v in sub_groups.values())

                section = QWidget()
                sec_lay = QVBoxLayout(section)
                sec_lay.setContentsMargins(0, 0, 0, 6); sec_lay.setSpacing(4)

                h1 = GroupHeader(GROUP_NAMES.get(gtype, gtype), total_type, fg, bg, level=1)
                self._group_headers[gtype] = h1
                sec_lay.addWidget(h1)
                type_content = QWidget()
                type_content_lay = QVBoxLayout(type_content)
                type_content_lay.setContentsMargins(0, 0, 0, 0); type_content_lay.setSpacing(4)
                h1.toggled.connect(lambda expanded, tc=type_content: tc.setVisible(expanded))

                sub_fg = SUB_GROUP_FG.get(gtype, "#6b7280")
                sub_bg = SUB_GROUP_BG.get(gtype, "#f9fafb")
                sub_group_keys = sorted(sub_groups.keys())
                self._group_sections[gtype] = {"section": section, "sub_keys": sub_group_keys}

                for sub_key in sub_group_keys:
                    sub_cards = sub_groups[sub_key]
                    _, sub_id, sub_display = parse_sub_group_key(sub_key)
                    sub_section = QWidget()
                    sub_lay = QVBoxLayout(sub_section)
                    sub_lay.setContentsMargins(12, 0, 0, 0); sub_lay.setSpacing(4)

                    show_sub_header = len(sub_group_keys) > 1
                    h2 = None
                    if show_sub_header:
                        h2 = GroupHeader(sub_display, len(sub_cards), sub_fg, sub_bg, level=2)
                        sub_lay.addWidget(h2)

                    flow = FlowCardsWidget()
                    flow.begin_batch()
                    flow.set_columns(cols)
                    if show_sub_header:
                        h2.toggled.connect(lambda expanded, fw=flow: fw.setVisible(expanded))

                    card_ids = []
                    for idx, card in enumerate(sub_cards):
                        cid = card["id"]
                        w = self._make_card_widget(card, idx)
                        self._cards_widgets[cid] = w
                        self._card_group_map[cid] = (gtype, sub_key)
                        card_ids.append(cid)
                        flow.add_card(w)
                    flow.end_batch()

                    self._subgroup_meta[sub_key] = {
                        "section": sub_section,
                        "header": h2,
                        "flow": flow,
                        "card_ids": card_ids,
                        "group_type": gtype,
                    }

                    sub_lay.addWidget(flow)
                    type_content_lay.addWidget(sub_section)

                sec_lay.addWidget(type_content)
                self.cards_main_layout.insertWidget(self.cards_main_layout.count() - 1, section)

            self._update_selected_count()
            self._apply_search_filter(filter_text)
        finally:
            self.cards_container.setUpdatesEnabled(True)
            self.cards_container.update()

    def _on_cols_changed(self, n: int):
        self.cards_container.setUpdatesEnabled(False)
        try:
            for meta in self._subgroup_meta.values():
                meta["flow"].set_columns(n)
        finally:
            self.cards_container.setUpdatesEnabled(True)
            self.cards_container.update()

    def _track_worker(self, w: QThread):
        self._active_workers.append(w)
        w.finished.connect(
            lambda *_: self._active_workers.remove(w) if w in self._active_workers else None
        )

    # ── 选择模式 ────────────────────────────────────────────────────

    def _on_toggle_select_mode(self, on: bool):
        self._select_mode = on
        if not on:
            self._selected_ids.clear()
        self.select_toolbar.setVisible(on)
        self.select_mode_btn.setStyleSheet(
            "QPushButton{background:#dbeafe;color:#1d4ed8;border:1px solid #93c5fd;border-radius:6px;font-size:12px;padding:0 10px;}"
            if on else
            "QPushButton{background:white;color:#374151;border:1px solid #d1d5db;border-radius:6px;font-size:12px;padding:0 10px;}QPushButton:hover{background:#f9fafb;}"
        )
        for w in self._cards_widgets.values():
            w.set_select_mode(on)
        self._update_selected_count()

    def _on_card_select_changed(self, card_id: str, selected: bool):
        if selected:
            self._selected_ids.add(card_id)
        else:
            self._selected_ids.discard(card_id)
        self._update_selected_count()

    def _select_all(self):
        self._selected_ids = set(self._cards_widgets.keys())
        for w in self._cards_widgets.values():
            w.set_selected(True)
        self._update_selected_count()

    def _deselect_all(self):
        self._selected_ids.clear()
        for w in self._cards_widgets.values():
            w.set_selected(False)
        self._update_selected_count()

    def _update_selected_count(self):
        self.selected_count_lbl.setText(f"已选 {len(self._selected_ids)} 张")

    # ── 测试卡片 ────────────────────────────────────────────────────

    def _on_test_selected(self):
        if not self._selected_ids:
            QMessageBox.warning(self, "提示", "请先选择要测试的卡片")
            return
        cards = {c["id"]: c for c in self.app_data.get("cards", [])}
        to_test = [cards[cid] for cid in self._selected_ids if cid in cards]
        if not to_test:
            return

        self.test_btn.setEnabled(False)
        self.log.begin("test", f"开始测试 {len(to_test)} 张卡片...")
        self._test_pending = len(to_test)
        self._test_done = 0

        for card in to_test:
            url = get_card_open_url(card)
            cookies = card.get("cookies", [])
            cid = card.get("id", "")
            w = TestCardWorker(cid, url, cookies)
            w.result.connect(self._on_test_result)
            w.start()
            self._test_workers.append(w)

    def _on_test_result(self, card_id: str, ok: bool, title: str, detail: str):
        # 更新卡片数据
        for c in self.app_data.get("cards", []):
            if c["id"] == card_id:
                c["test_title"] = title or detail
                c["test_ok"] = ok
                break
        data_module.save_data(self.app_data, self.data_lock)

        # 更新卡片显示
        if card_id in self._cards_widgets:
            card_data = next((c for c in self.app_data.get("cards", []) if c["id"] == card_id), None)
            if card_data:
                self._cards_widgets[card_id].update_card(card_data)

        status = "✓ 登录有效" if ok else "✗ 可能失效"
        self.log.info(f"[{card_id[:6]}] {status}: {title or detail}")

        self._test_done = getattr(self, "_test_done", 0) + 1
        if self._test_done >= getattr(self, "_test_pending", 1):
            self.test_btn.setEnabled(True)
            self.log.end("test", f"测试完成 {self._test_done} 张")

    # ── 扫描浏览器 ──────────────────────────────────────────────────

    def _on_scan_browsers(self):
        self.scan_btn.setEnabled(False)
        self.browser_status_lbl.setText("⏳ 扫描中...")
        self.log.begin("scan", "扫描浏览器...")
        w = ScanBrowsersWorker(self.cfg)
        w.finished.connect(self._on_scan_done)
        self._track_worker(w)
        w.start()

    def _on_scan_done(self, browsers: list):
        self.scan_btn.setEnabled(True)
        self._available_browsers = browsers
        open_count = sum(1 for b in browsers if b.get("is_open"))
        total_count = len(browsers)
        if browsers:
            self.browser_status_lbl.setText(f"✓ {total_count}个  🟢{open_count}运行中")
            self.browser_status_lbl.setStyleSheet("color:#15803d;font-size:11px;background:#dcfce7;padding:3px 10px;border-radius:10px;")
            self.log.success(f"共 {total_count} 个浏览器，{open_count} 个运行中")
        else:
            self.browser_status_lbl.setText("未检测到浏览器")
            self.browser_status_lbl.setStyleSheet("color:#6b7280;font-size:11px;background:#f3f4f6;padding:3px 10px;border-radius:10px;")
            self.log.warning("未检测到可用浏览器")

    # ── 打开浏览器对话框 ──────────────────────────────────────────────

    def _on_open_browser_dialog(self):
        dlg = OpenBrowserDialog(self.cfg, self)
        dlg.browser_opened.connect(self._on_browser_opened)
        dlg.exec()
        # 对话框关闭后刷新状态
        self._on_scan_browsers()

    def _on_browser_opened(self, info: dict):
        existing = next((b for b in self._available_browsers if b.get("id") == info.get("id")), None)
        if existing:
            existing.update(info)
        else:
            self._available_browsers.append(info)
        self.log.success(f"浏览器已打开: {info.get('name', '')}")

    # ── 快速抓取 ────────────────────────────────────────────────────

    def _on_quick_capture(self):
        open_browsers = [b for b in self._available_browsers if b.get("is_open") and b.get("port")]
        if not open_browsers:
            ret = QMessageBox.question(
                self, "提示",
                "未检测到已打开的浏览器。\n是否先扫描浏览器？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
            )
            if ret == QMessageBox.StandardButton.Yes:
                self._on_scan_browsers()
            return
        dlg = QuickCaptureDialog(open_browsers, self)
        dlg.captured.connect(self._on_cookies_captured)
        dlg.exec()

    def _on_online_import(self):
        available_browsers = [
            b for b in self._available_browsers
            if (b.get("type") == "chrome_profile") or (b.get("is_open") and b.get("port"))
        ]
        if not available_browsers:
            ret = QMessageBox.question(
                self, "提示",
                "未检测到已打开的浏览器。\n是否先扫描浏览器？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
            )
            if ret == QMessageBox.StandardButton.Yes:
                self._on_scan_browsers()
            return
        dlg = OnlineImportDialog(available_browsers, self.cfg, self)
        dlg.captured.connect(self._on_cookies_captured)
        dlg.exec()

    def _on_cookies_captured(self, cookies, url, card_name, browser_info):
        btype = browser_info.get("type", "self_built")
        if btype == "bitbrowser":
            browser_source = {"type": "bitbrowser", "browser_id": browser_info.get("id", ""), "name": browser_info.get("display_name", browser_info.get("name", ""))}
        elif btype == "chrome_profile":
            browser_source = {"type": "chrome_profile", "profile_name": browser_info.get("profile_name", ""), "display_name": browser_info.get("display_name", "")}
        else:
            browser_source = {"type": "self_built", "port": browser_info.get("port", 0), "user_data_dir": browser_info.get("user_data_dir", ""), "name": browser_info.get("name", f"端口{browser_info.get('port','')}")}

        card = {
            "id": data_module.make_card_id(), "name": card_name, "url": url,
            "open_url": normalize_open_url(url, data_module.extract_domain(url)),
            "domain": data_module.extract_domain(url), "cookies": cookies,
            "source": "auto_capture", "saved_at": data_module.now_str(),
            "remark": "", "username": "", "password": "",
            "last_used_at": "", "last_used_method": "", "browser_source": browser_source,
        }
        self.app_data.setdefault("cards", []).insert(0, card)
        data_module.save_data(self.app_data, self.data_lock)
        if not self._insert_card_incremental(card, apply_filter=False):
            self._rebuild_all_groups(self.search_edit.text())
        else:
            self._apply_search_filter(self.search_edit.text())
        self.toast.show_message(self, f"已保存: {card_name}（{len(cookies)} 条）")
        self.log.success(f"快速抓取: {card_name}, {len(cookies)} 条")

    # ── 离线导入 ────────────────────────────────────────────────────

    def _on_offline_import(self):
        dlg = OfflineImportDialog(self.cfg, self)
        dlg.do_import.connect(self._on_import_done)
        dlg.exec()

    def _on_import_done(self, source_type: str, source_id: str, domain_groups: list):
        added = 0
        new_cards = []
        # 尝试读取登录数据（仅 chrome_profile 和 self_built 支持）
        _login_cache = {}
        try:
            import importer as _imp
            if source_type in ("chrome_profile", "self_built"):
                _login_cache = {"_src": source_type, "_id": source_id}
        except Exception:
            pass

        for grp in domain_groups:
            domain = grp["domain"]
            if source_type == "chrome_profile":
                import importer as imp_mod
                udd = imp_mod.get_chrome_user_data_dir()
                display = imp_mod._get_profile_display_name(udd, source_id)
                browser_source = {"type": "chrome_profile", "profile_name": source_id, "display_name": display}
                remark = f"从 Chrome Profile {source_id}({display}) 导入"
            elif source_type == "self_built":
                p = Path(source_id)
                try:
                    port = int(p.name.replace("chrome_user_data_port_", ""))
                except Exception:
                    port = 0
                browser_source = {"type": "self_built", "port": port, "user_data_dir": source_id, "name": f"端口{port}" if port else p.name}
                remark = f"从自建浏览器 {p.name} 导入"
            else:
                browser_source = {"type": "bitbrowser", "browser_id": source_id, "name": source_id[:8] if len(source_id) >= 8 else source_id}
                remark = f"从比特浏览器API导入（{source_id[:8]}）"

            # 尝试自动填充账号密码
            username, password = "", ""
            if _login_cache:
                try:
                    import importer as _imp2
                    if source_type == "chrome_profile":
                        username, password = _imp2.get_login_for_domain(domain, "chrome_profile", profile_name=source_id)
                    elif source_type == "self_built":
                        username, password = _imp2.get_login_for_domain(domain, "self_built", user_data_dir=source_id)
                except Exception:
                    pass

            card = {
                "id": data_module.make_card_id(), "name": grp["name"],
                "url": f"https://{domain.lstrip('.')}",
                "open_url": normalize_open_url("", domain),
                "domain": domain,
                "cookies": grp["cookies"], "source": "offline_import",
                "saved_at": data_module.now_str(), "remark": remark,
                "username": username, "password": password,
                "last_used_at": "", "last_used_method": "", "browser_source": browser_source,
            }
            self.app_data.setdefault("cards", []).insert(0, card)
            new_cards.append(card)
            added += 1

        data_module.save_data(self.app_data, self.data_lock)
        if new_cards and all(self._insert_card_incremental(card, apply_filter=False) for card in new_cards):
            self._apply_search_filter(self.search_edit.text())
        else:
            self._rebuild_all_groups(self.search_edit.text())
        self.toast.show_message(self, f"已导入 {added} 张卡片")
        self.log.success(f"离线导入 {added} 张 [{source_type}]")

    # ── 备注/密码 ────────────────────────────────────────────────────

    def _on_remark(self, card: dict):
        dlg = RemarkDialog(card, self)
        dlg.saved.connect(lambda remark, username, password: self._save_remark(card["id"], remark, username, password))
        dlg.exec()

    def _save_remark(self, card_id: str, remark: str, username: str, password: str):
        updated_card = None
        for c in self.app_data.get("cards", []):
            if c["id"] == card_id:
                c["remark"] = remark
                c["username"] = username
                c["password"] = password
                updated_card = c
                break
        data_module.save_data(self.app_data, self.data_lock)
        if updated_card and card_id in self._cards_widgets:
            self._cards_widgets[card_id].update_card(updated_card)
        self._apply_search_filter(self.search_edit.text())
        self.toast.show_message(self, "备注已保存")

    def _on_edit_open_url(self, card: dict):
        dlg = OpenUrlDialog(card, self)
        dlg.saved.connect(lambda open_url: self._save_open_url(card["id"], open_url))
        dlg.exec()

    def _save_open_url(self, card_id: str, open_url: str):
        updated_card = None
        for c in self.app_data.get("cards", []):
            if c["id"] == card_id:
                c["open_url"] = normalize_open_url(open_url, c.get("domain", ""))
                updated_card = c
                break
        data_module.save_data(self.app_data, self.data_lock)
        if updated_card and card_id in self._cards_widgets:
            self._cards_widgets[card_id].update_card(updated_card)
        self._apply_search_filter(self.search_edit.text())
        self.toast.show_message(self, "访问地址已保存")

    # ── 默认打开 ────────────────────────────────────────────────────

    def _on_default_open(self, card: dict):
        source = card.get("browser_source") or {}
        src_type = source.get("type", "")
        if not src_type:
            QMessageBox.warning(self, "提示", "此卡片没有来源浏览器信息，请使用「指定打开」")
            return
        self.log.begin("default_open", f"默认打开: {card.get('name','')}")
        w = DefaultOpenWorker(card, self.cfg)
        w.progress.connect(lambda msg: self.log.info(msg))
        w.finished.connect(lambda ok, msg: self._on_default_open_done(ok, msg, card))
        self._track_worker(w)
        w.start()

    def _on_default_open_done(self, ok: bool, msg: str, card: dict):
        self.log.end("default_open", f"{card.get('name','')}: {msg}", ok)
        if ok:
            updated_card = None
            for c in self.app_data.get("cards", []):
                if c["id"] == card["id"]:
                    c["last_used_at"] = data_module.now_str()
                    c["last_used_method"] = "default_open"
                    updated_card = c
                    break
            data_module.save_data(self.app_data, self.data_lock)
            if updated_card and card.get("id") in self._cards_widgets:
                self._cards_widgets[card["id"]].update_card(updated_card)
            self._apply_search_filter(self.search_edit.text())
            self.toast.show_message(self, msg)
        else:
            QMessageBox.warning(self, "默认打开失败", msg)

    # ── 指定打开 ────────────────────────────────────────────────────

    def _on_inject_open(self, card: dict):
        if not self._available_browsers:
            QMessageBox.information(self, "提示", "建议先点「🔄 刷新状态」扫描浏览器。")
        dlg = InjectDialog(card, self._available_browsers, self)
        dlg.confirmed.connect(self._execute_inject)
        dlg.exec()

    def _execute_inject(self, card, port, method, extra_param, btype):
        cookies = card.get("cookies", [])
        url = get_card_open_url(card)
        cid = card.get("id", "")

        if method == "chrome_profile_open":
            target_profile_name = extra_param
            from browser import open_url_with_system_chrome
            ok = open_url_with_system_chrome(url, target_profile_name)
            updated_card = None
            for c in self.app_data.get("cards", []):
                if c["id"] == cid:
                    c["last_used_at"] = data_module.now_str()
                    c["last_used_method"] = "default_open"
                    updated_card = c
                    break
            data_module.save_data(self.app_data, self.data_lock)
            if updated_card and cid in self._cards_widgets:
                self._cards_widgets[cid].update_card(updated_card)
            self._apply_search_filter(self.search_edit.text())
            if ok:
                self.toast.show_message(self, f"已用系统Chrome Profile打开")
                self.log.success(f"用系统Chrome Profile({target_profile_name})打开: {card.get('name','')}")
            else:
                QMessageBox.warning(self, "失败", "未找到系统 Chrome")
            return

        updated_card = None
        for c in self.app_data.get("cards", []):
            if c["id"] == cid:
                c["last_used_at"] = data_module.now_str()
                c["last_used_method"] = method
                updated_card = c
                break
        data_module.save_data(self.app_data, self.data_lock)
        if updated_card and cid in self._cards_widgets:
            self._cards_widgets[cid].update_card(updated_card)
        self._apply_search_filter(self.search_edit.text())

        if method == "db_write" and btype == "chrome_profile":
            self.log.begin("inject", f"写入系统Chrome数据库: {card.get('name','')} → {extra_param}")
            w = UseCardDbWriteWorker(0, cookies, extra_param)
        elif method == "inject":
            self.log.begin("inject", f"指定打开: {card.get('name','')} → 端口{port} (inject)")
            w = UseCardInjectWorker(port, url, cookies)
        else:
            self.log.begin("inject", f"指定打开: {card.get('name','')} → 端口{port} (db_write)")
            w = UseCardDbWriteWorker(port, cookies, extra_param)
        w.finished.connect(lambda ok, msg: self._on_inject_done(ok, msg, card.get("name", "")))
        self._track_worker(w)
        w.start()

    def _on_inject_done(self, ok: bool, msg: str, card_name: str):
        self.log.end("inject", f"{card_name}: {msg}", ok)
        self._apply_search_filter(self.search_edit.text())
        if ok:
            self.toast.show_message(self, msg)
        else:
            QMessageBox.warning(self, "操作失败", msg)

    # ── 删除卡片 ────────────────────────────────────────────────────

    def _on_delete_card(self, cid: str):
        reply = QMessageBox.question(
            self, "确认删除", "确认删除此 Cookie 卡片？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.app_data["cards"] = [c for c in self.app_data.get("cards", []) if c["id"] != cid]
            self._selected_ids.discard(cid)
            data_module.save_data(self.app_data, self.data_lock)
            if not self._remove_card_incremental(cid):
                self._rebuild_all_groups(self.search_edit.text())
            self.log.warning("已删除卡片")

    # ── 设置 ────────────────────────────────────────────────────────

    def _on_settings(self):
        dlg = SettingsDialog(self.cfg, self)
        dlg.settings_saved.connect(lambda nc: (
            self.cfg.update(nc),
            data_module.save_cfg(self.cfg),
            self.toast.show_message(self, "设置已保存"),
        ))
        dlg.exec()

    def closeEvent(self, event):
        for w in list(self._active_workers):
            if w.isRunning():
                w.quit(); w.wait(1000)
        event.accept()


# ══════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    import traceback
    try:
        app = QApplication(sys.argv)
        app.setApplicationName("Cookie卡片管理器")
        font = QFont()
        font.setFamily("Microsoft YaHei UI" if sys.platform == "win32" else "PingFang SC")
        font.setPointSize(10)
        app.setFont(font)
        win = MainWindow()
        win.show()
        sys.exit(app.exec())
    except Exception as _e:
        _msg = traceback.format_exc()
        # 写到日志文件
        try:
            with open("crash_log.txt", "w", encoding="utf-8") as _f:
                _f.write(_msg)
        except Exception:
            pass
        # 尝试弹出错误框
        try:
            from PyQt6.QtWidgets import QMessageBox, QApplication as _QApp
            _app2 = _QApp.instance() or _QApp(sys.argv)
            QMessageBox.critical(None, "启动错误", f"程序启动失败：\n\n{_msg[:800]}")
        except Exception:
            pass
        raise

