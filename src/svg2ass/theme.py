"""Graphite workbench. A neutral surround keeps judgement of artwork colours reliable."""

CSS = """
QWidget { color:#dfe2e6; outline:none; }
QMainWindow,QDialog { background:#24272b; }
QFrame#panel,QWidget#panel { background:#24272b; }
QFrame#header { background:#202226; border-bottom:1px solid #101113; }
QFrame#tools { background:#202226; border-right:1px solid #101113; }
QFrame#inspector { background:#25282d; border-left:1px solid #181a1d; }
QFrame#rule { background:#3b3f45; border:0; }
QFrame#well { background:#181a1e; border-radius:4px; }
QFrame#segments { background:#17191c; border:1px solid #141618; border-radius:5px; }
QFrame#floating { background:#292c31; border:1px solid #494c53; border-radius:5px; }
QFrame#toolbar { background:#202226; border-bottom:1px solid #17191b; }
QFrame#foot { background:#24262b; border-top:1px solid #383b40; }
QFrame#assPanel { background:#202226; border-top:1px solid #2b2f34; }
QLabel { background:transparent; border:0; }
QLabel#muted { color:#bfc4cc; }
QLabel#tiny { color:#a4abb5; font-size:12px; }
QLabel#strong { color:#e8ebef; font-weight:600; }
QLabel#intro {color:#eff1f4; font-size:22px; font-weight:600;}
QLabel#section { color:#e8ebef; font-weight:600; font-size:13px; }
QLabel#accent { color:#ffa479; font-weight:600; }
QLabel#danger { color:#ffad98; font-size:12px; }
QLabel#title { font-size:18px; font-weight:600; color:#f5f5f5; }
QLabel#mono { color:#b8b8b8; font-family:Consolas; font-size:13px; }
QLabel#count { color:#ffb897; background:#40312a; font-size:12px; padding:3px 7px; border-radius:2px; }
QLabel:disabled { color:#737373; }
QToolTip { color:#f5f5f5; background:#2e2e2e; border:1px solid #535353; padding:5px; }
QPushButton,QToolButton { color:#e2e2e2; background:#353940; border:1px solid #444950; padding:3px 10px; border-radius:5px; }
QPushButton:hover,QToolButton:hover { background:#41464d; border-color:#585e68; }
QPushButton:pressed,QToolButton:pressed { background:#1b1b1b; }
QPushButton:focus { border-color:#de7b51; }
QPushButton:disabled,QToolButton:disabled { color:#777; background:#292929; border-color:#353535; }
QPushButton:checked,QToolButton:checked { background:#49352c; color:#ffae85; border-color:#895237; }
QPushButton#primary { color:#221a15; font-weight:600; background:#ff9864; border:0; border-radius:5px; }
QPushButton#primary:hover { background:#ffac80; }
QPushButton#primary:pressed { background:#e78453; }
QPushButton#primary:disabled { background:#32353a; color:#828891; border:0; }
QPushButton#copyCode { color:#eff1f5; background:#393e45; border:none; padding:3px 13px; }
QPushButton#copyCode:hover { background:#4b515a; }
QPushButton#copyCode:pressed { background:#272a2e; }
QPushButton#copyCode:disabled { background:#2b2e33; color:#737c86; }
QPushButton#danger { color:#ffae99; background:#432c2d; border-color:#644040; }
QPushButton#flat,QToolButton#flat,QToolButton#tool { background:transparent; border:0; padding:1px; color:#d1d1d1; }
QPushButton#flat { padding:3px 8px; }
QPushButton#flat:disabled,QToolButton#flat:disabled { color:#666; }
QPushButton#flat:hover,QToolButton#flat:hover,QToolButton#tool:hover { background:#393939; color:white; }
QToolButton#tool:checked,QToolButton#flat:checked,QPushButton#flat:checked { background:#393939; color:#ff9465; }
QToolButton#tool { border-radius:6px; border:1px solid transparent; }
QToolButton#tool:checked { background:#45352e; border:1px solid #563e31; }
QPushButton#flat:pressed,QToolButton#flat:pressed,QToolButton#tool:pressed { background:#111; }
QToolButton::menu-indicator,QPushButton::menu-indicator { image:none; width:0; }
QMenuBar#mainMenu { background:transparent; border:0; padding:0; spacing:2px; }
QMenuBar#mainMenu::item { background:transparent; padding:6px 8px; color:#d4d4d4; border-radius:2px; }
QMenuBar#mainMenu::item:selected, QMenuBar#mainMenu::item:pressed { background:#393939; color:#fff; }
QPushButton#segment { background:transparent; border:0; padding:2px 4px; font-size:12px; color:#bfc4cc; border-radius:2px; }
QPushButton#segment:hover { color:white; background:#2d2d2d; }
QPushButton#segment:checked { background:#454545; color:#fff; }
QPushButton#tab { background:transparent; color:#adb3bc; font-size:13px; border:0; padding:3px 2px; border-radius:0; border-bottom:2px solid transparent; }
QPushButton#tab:hover { color:#fff; background:#292929; }
QPushButton#tab:checked { color:#f5f5f5; border-bottom:2px solid #f07344; font-weight:600; }
QLineEdit,QSpinBox,QDoubleSpinBox,QComboBox { background:#191b1f; border:1px solid #353940; border-radius:4px; padding:3px 7px; selection-color:white; selection-background-color:#905234; }
QLineEdit:hover,QSpinBox:hover,QDoubleSpinBox:hover,QComboBox:hover { border-color:#616161; }
QLineEdit:focus,QSpinBox:focus,QDoubleSpinBox:focus,QComboBox:focus { border-color:#e58255; }
QLineEdit:disabled,QSpinBox:disabled,QDoubleSpinBox:disabled,QComboBox:disabled { color:#797979; border-color:#303030; }
QComboBox { padding:3px 21px 3px 9px; background:#32363c; border-color:#41454c; }
QComboBox::drop-down { border:none; width:17px; }
QComboBox::down-arrow { image:none; width:0; }
QComboBox QAbstractItemView { color:#e8ebef; background:#2c2c2c; border:1px solid #494949; selection-color:#fff; selection-background-color:#574237; outline:0; padding:3px; }
QComboBox QAbstractItemView::item { min-height:27px; padding:3px 7px; border-radius:0px; }
QMenu { background:#292929; color:#e8ebef; border:1px solid #484848; padding:4px; }
QMenu::item { padding:6px 24px 6px 24px; border-radius:1px; }
QMenu::item:selected { color:#fff; background:#4c4c4c; }
QMenu::item:disabled { color:#767676; }
QMenu::separator { height:1px; background:#444; margin:4px 6px; }
QCheckBox { background:transparent; spacing:8px; color:#d6d6d6; }
QCheckBox:disabled { color:#737373; }
QSlider { background:transparent; }
QSlider::groove:horizontal { height:3px; background:#101010; border:none; border-radius:1px; }
QSlider::sub-page:horizontal { background:#aeb6c1; border-radius:1px; }
QSlider::handle:horizontal { background:#dadada; border:1px solid #181818; border-radius:6px; width:11px; height:11px; margin:-5px 0; }
QSlider::handle:horizontal:hover,QSlider::handle:horizontal:pressed { background:#ff925f; border-color:#272727; }
QSlider::handle:horizontal:disabled { background:#6f6f6f; }
QScrollArea,QScrollArea>QWidget>QWidget { border:none; background:transparent; }
QScrollBar:vertical { background:transparent; width:9px; margin:1px; }
QScrollBar:horizontal { background:transparent; height:9px; margin:1px; }
QScrollBar::handle { background:#545454; border-radius:3px; min-height:23px; min-width:23px; }
QScrollBar::handle:hover { background:#727272; }
QScrollBar::add-line,QScrollBar::sub-line { border:0; width:0; height:0; }
QScrollBar::add-page,QScrollBar::sub-page { background:transparent; }
QPlainTextEdit { background:#171717; color:#d4d4d4; border:1px solid #363636; border-radius:2px; padding:6px; selection-color:white; selection-background-color:#7f4832; }
QPlainTextEdit:focus { border-color:#a86444; }
QProgressBar { height:4px; background:#444; border:0; border-radius:1px; }
QProgressBar::chunk { background:#ef804a; border-radius:1px; }
QListView,QListWidget { background:#212121; color:#dedede; border:0; outline:none; }
QListView::item:selected,QListWidget::item:selected { background:#49372f; }
QListView::item:hover { background:#333; }
QPlainTextEdit#drawingCode { background:#17191c; border:1px solid #2c3036; border-radius:5px; padding:7px 10px; }
QPlainTextEdit#drawingCode:focus { border-color:#825338; }
QSplitter::handle { background:#111316; }
QSplitter::handle:hover { background:#e87844; }
QTextBrowser { background:#202020; color:#dedede; border:0; padding:8px; }
QMessageBox { background:#242424; }
QTreeWidget { background:#191919; color:#d5d5d5; border:1px solid #121212; outline:0; }
QTreeWidget::item { height:32px; padding:0 5px; border-bottom:1px solid #282828; }
QTreeWidget::item:hover { background:#292929; }
QTreeWidget::item:selected { color:white; background:#44342d; }
QHeaderView { background:#202020; }
QHeaderView::section { background:#303030; color:#bfbfbf; border:0; border-right:1px solid #1c1c1c; padding:6px 8px; }
"""
