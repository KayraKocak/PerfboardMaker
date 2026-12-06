"""
Part Maker Main Window — dedicated CAD/Paint-style editor for creating custom PerfBoardMaker components.
"""
from __future__ import annotations

import os
import re
import uuid

from PyQt6.QtCore import Qt, QRectF, QSize, pyqtSignal
from PyQt6.QtGui import (
    QAction, QActionGroup, QColor, QCursor, QFont, QIcon, QKeySequence,
    QPainter, QPainterPath, QPen, QPixmap,
)
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QColorDialog, QComboBox, QDoubleSpinBox, QFileDialog,
    QFormLayout, QFrame, QGroupBox, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QPushButton, QScrollArea,
    QSlider, QSplitter, QToolBar, QToolButton, QVBoxLayout, QWidget,
)

from app.components.fritzing_part import FritzingComponentDef, save_downloaded_part
from app.models.component_def import OffGridPinDef, PinDef
from app.part_maker.canvas import PartMakerCanvas
from app.part_maker.models import (
    MM_PER_HOLE, PartDocument, PartLayer, PartPin, PartShape, doc_to_component_def, mm_to_in,
)
from app.views.styles import DARK_THEME


class _ColorSwatchButton(QPushButton):
    color_changed = pyqtSignal(str)

    def __init__(self, initial_hex: str, title: str, parent=None):
        super().__init__(parent)
        self._hex = initial_hex
        self._title = title
        self.setFixedSize(26, 22)
        self.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.clicked.connect(self._pick)
        self._refresh_style()

    def set_color(self, hex_col: str):
        self._hex = hex_col
        self._refresh_style()

    def _refresh_style(self):
        self.setStyleSheet(
            f"QPushButton {{ background-color: {self._hex}; border: 2px solid #555963; border-radius: 4px; }}"
            f"QPushButton:hover {{ border-color: #7983f5; }}"
        )

    def _pick(self):
        col = QColorDialog.getColor(QColor(self._hex), self, self._title)
        if col.isValid():
            self._hex = col.name()
            self._refresh_style()
            self.color_changed.emit(self._hex)


class PartMakerWindow(QMainWindow):
    """Standalone or integrated Part Maker window."""

    part_saved = pyqtSignal(object)  # emits FritzingComponentDef when saved to library

    def __init__(self, initial_query: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle("PerfBoardMaker — Part Maker")
        self.resize(1220, 780)
        self.setStyleSheet(DARK_THEME)

        self.doc = PartDocument()
        if initial_query.strip():
            self.doc.name = initial_query.strip()
            self.doc.default_label = initial_query.strip()[:6].upper()
            self.doc.tags = ["custom", initial_query.strip().lower()]

        self._current_project_path: str | None = None
        self._updating_props = False
        self._editing_from_panel = False

        self.canvas = PartMakerCanvas(self.doc, self)
        self.setCentralWidget(self._build_center_area())

        self._build_toolbar()
        self._build_right_panel()
        self._build_statusbar()

        # Connect canvas signals
        self.canvas.selection_changed.connect(self._on_selection_changed)
        self.canvas.document_changed.connect(self._on_document_changed)
        self.canvas.cursor_moved.connect(self._on_cursor_moved)
        self.canvas.live_dim_changed.connect(self._on_live_dim_changed)
        self.canvas.tool_changed.connect(self._on_canvas_tool_changed)

        self._refresh_layers_list()
        self._refresh_selected_props()

    def _build_center_area(self) -> QWidget:
        wrapper = QWidget()
        v = QVBoxLayout(wrapper)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        # Top style & options strip
        style_bar = QFrame()
        style_bar.setStyleSheet("background-color: #23252a; border-bottom: 1px solid #383a40;")
        h = QHBoxLayout(style_bar)
        h.setContentsMargins(10, 6, 10, 6)
        h.setSpacing(10)

        h.addWidget(QLabel("Fill:"))
        self.btn_fill_color = _ColorSwatchButton(self.canvas.fill_color, "Select Fill Color")
        self.btn_fill_color.color_changed.connect(self._on_fill_color_changed)
        h.addWidget(self.btn_fill_color)

        self.chk_no_fill = QCheckBox("No Fill")
        self.chk_no_fill.toggled.connect(self._on_no_fill_toggled)
        h.addWidget(self.chk_no_fill)

        h.addWidget(self._vsep())
        h.addWidget(QLabel("Stroke:"))
        self.btn_stroke_color = _ColorSwatchButton(self.canvas.stroke_color, "Select Stroke Color")
        self.btn_stroke_color.color_changed.connect(self._on_stroke_color_changed)
        h.addWidget(self.btn_stroke_color)

        self.spin_stroke_w = QDoubleSpinBox()
        self.spin_stroke_w.setRange(0.0, 5.0)
        self.spin_stroke_w.setSingleStep(0.05)
        self.spin_stroke_w.setValue(self.canvas.stroke_width_mm)
        self.spin_stroke_w.setSuffix(" mm")
        self.spin_stroke_w.setFixedWidth(82)
        self.spin_stroke_w.valueChanged.connect(self._on_stroke_width_changed)
        h.addWidget(self.spin_stroke_w)

        self.chk_rounded_rect = QCheckBox("Rounded Rect")
        self.chk_rounded_rect.setChecked(self.canvas.corner_radius_mm > 0.0)
        self.chk_rounded_rect.setToolTip("Toggle between rounded corners and sharp 90° corners for rectangles")
        self.chk_rounded_rect.toggled.connect(self._on_rounded_rect_toggled)
        h.addWidget(self.chk_rounded_rect)

        h.addWidget(self._vsep())
        h.addWidget(QLabel("Text Size:"))
        self.spin_font_mm = QDoubleSpinBox()
        self.spin_font_mm.setRange(0.6, 12.0)
        self.spin_font_mm.setSingleStep(0.2)
        self.spin_font_mm.setValue(self.canvas.font_size_mm)
        self.spin_font_mm.setSuffix(" mm")
        self.spin_font_mm.setFixedWidth(82)
        self.spin_font_mm.valueChanged.connect(self._on_font_size_changed)
        h.addWidget(self.spin_font_mm)

        h.addWidget(self._vsep())
        h.addWidget(QLabel("Pin Type:"))
        self.combo_pin_type = QComboBox()
        self.combo_pin_type.addItems(["io", "power", "ground"])
        self.combo_pin_type.currentTextChanged.connect(self._on_pin_type_changed)
        h.addWidget(self.combo_pin_type)

        h.addStretch()

        self.lbl_snap_hint = QLabel("Pins: Grid 2.54 mm | Ctrl: Half-Step 1.27 mm | Shift: Free")
        self.lbl_snap_hint.setStyleSheet("color: #949ba4; font-size: 11px;")
        h.addWidget(self.lbl_snap_hint)

        v.addWidget(style_bar)
        v.addWidget(self.canvas, 1)
        return wrapper

    @staticmethod
    def _vsep() -> QFrame:
        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.VLine)
        sep.setStyleSheet("color: #3f4147;")
        return sep

    def _build_toolbar(self):
        tb = QToolBar("Tools", self)
        tb.setMovable(False)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, tb)

        self.tool_group = QActionGroup(self)
        self.tool_group.setExclusive(True)
        self._tool_actions: dict[str, QAction] = {}

        tools = [
            ("select", "🖱 Select (V)", "V", "Select, move, resize shapes & click mm/in edges"),
            ("rect", "▭ Rectangle (R)", "R", "Draw rectangle (hold Shift for square)"),
            ("ellipse", "◯ Circle (C)", "C", "Draw circle/ellipse (hold Shift for circle)"),
            ("line", "╱ Line (L)", "L", "Draw straight line"),
            ("text", "T Text (T)", "T", "Add text on part surface"),
            ("fill", "🪣 Fill (F)", "F", "Click a shape to fill with selected color"),
            ("pin", "📍 Add Pin (P)", "P", "Add pin (Grid 2.54mm | Ctrl: Half-Step | Shift: Free)"),
        ]

        for key, text, shortcut, tip in tools:
            act = QAction(text, self)
            act.setCheckable(True)
            act.setShortcut(QKeySequence(shortcut))
            act.setToolTip(tip)
            act.triggered.connect(lambda checked, k=key: self._select_tool(k))
            self.tool_group.addAction(act)
            tb.addAction(act)
            self._tool_actions[key] = act

        self._tool_actions["select"].setChecked(True)
        tb.addSeparator()

        act_undo = QAction("↶ Undo", self)
        act_undo.setShortcut(QKeySequence("Ctrl+Z"))
        act_undo.triggered.connect(self.canvas.undo)
        tb.addAction(act_undo)

        act_redo = QAction("↷ Redo", self)
        act_redo.setShortcut(QKeySequence("Ctrl+Y"))
        act_redo.triggered.connect(self.canvas.redo)
        tb.addAction(act_redo)

        act_del = QAction("🗑 Delete", self)
        act_del.triggered.connect(self.canvas.delete_selected)
        tb.addAction(act_del)

        act_dup = QAction("⧉ Duplicate", self)
        act_dup.triggered.connect(self.canvas.duplicate_selected)
        tb.addAction(act_dup)

        tb.addSeparator()

        act_new = QAction("📄 New", self)
        act_new.triggered.connect(self._new_part)
        tb.addAction(act_new)

        act_open = QAction("📂 Open .pmpart", self)
        act_open.triggered.connect(self._open_project)
        tb.addAction(act_open)

        act_save_proj = QAction("💾 Save .pmpart", self)
        act_save_proj.triggered.connect(self._save_project)
        tb.addAction(act_save_proj)

        act_export_svg = QAction("🖼 Export SVG", self)
        act_export_svg.triggered.connect(self._export_svg)
        tb.addAction(act_export_svg)

        act_add_img = QAction("📷 Ref Image", self)
        act_add_img.setToolTip("Add a reference image (or drag & drop an image onto the canvas)")
        act_add_img.triggered.connect(self._add_reference_image_dialog)
        tb.addAction(act_add_img)

        tb.addSeparator()

        btn_save_lib = QPushButton("✅ Save to PerfBoardMaker")
        btn_save_lib.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_save_lib.setStyleSheet(
            "QPushButton { background-color: #248046; color: #ffffff; font-weight: bold; "
            "padding: 6px 12px; border-radius: 5px; border: none; }"
            "QPushButton:hover { background-color: #1a6334; }"
        )
        btn_save_lib.clicked.connect(self._save_to_library)
        tb.addWidget(btn_save_lib)

    def _build_right_panel(self):
        dock = QWidget()
        dock.setFixedWidth(320)
        dock.setStyleSheet("background-color: #1e1f22; border-left: 1px solid #383a40;")
        layout = QVBoxLayout(dock)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(10)

        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.setChildrenCollapsible(False)

        # 1. Part Metadata
        meta_grp = QGroupBox("Part Details")
        meta_form = QFormLayout(meta_grp)
        meta_form.setSpacing(6)

        self.edit_part_name = QLineEdit(self.doc.name)
        self.edit_part_name.textChanged.connect(lambda t: setattr(self.doc, "name", t))
        meta_form.addRow("Name:", self.edit_part_name)

        self.edit_part_label = QLineEdit(self.doc.default_label)
        self.edit_part_label.textChanged.connect(lambda t: setattr(self.doc, "default_label", t))
        meta_form.addRow("Label:", self.edit_part_label)

        self.edit_part_cat = QLineEdit(self.doc.category)
        self.edit_part_cat.textChanged.connect(lambda t: setattr(self.doc, "category", t))
        meta_form.addRow("Category:", self.edit_part_cat)

        self.edit_part_tags = QLineEdit(", ".join(self.doc.tags))
        self.edit_part_tags.textChanged.connect(
            lambda t: setattr(self.doc, "tags", [x.strip() for x in t.split(",") if x.strip()])
        )
        meta_form.addRow("Tags:", self.edit_part_tags)

        # 2. Photoshop-style Layers Panel
        layers_grp = QGroupBox("Layers")
        layers_v = QVBoxLayout(layers_grp)
        layers_v.setSpacing(6)

        self.layers_list = QListWidget()
        self.layers_list.setStyleSheet(
            "QListWidget { background-color: #2b2d31; border: 1px solid #383a40; border-radius: 4px; } "
            "QListWidget::item { padding: 3px; border-bottom: 1px solid #35373c; } "
            "QListWidget::item:selected { background-color: #3f4249; border-left: 3px solid #5865f2; }"
        )
        self.layers_list.currentRowChanged.connect(self._on_layer_row_selected)
        self.layers_list.itemDoubleClicked.connect(self._on_layer_double_clicked)
        layers_v.addWidget(self.layers_list, 1)

        l_btns = QHBoxLayout()
        l_btns.setSpacing(4)
        for text, tip, cb in [
            ("+ New", "Create new layer", self._add_layer),
            ("Dup", "Duplicate active layer", self._dup_layer),
            ("▲", "Move layer up", lambda: self._move_layer(-1)),
            ("▼", "Move layer down", lambda: self._move_layer(1)),
            ("🗑", "Delete active layer", self._del_layer),
        ]:
            b = QPushButton(text)
            b.setToolTip(tip)
            b.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            b.setStyleSheet("padding: 4px 6px; font-size: 11px;")
            b.clicked.connect(cb)
            l_btns.addWidget(b)
        layers_v.addLayout(l_btns)

        # 3. Selected Object Properties
        self.sel_grp = QGroupBox("Selected Item")
        sel_scroll = QScrollArea()
        sel_scroll.setWidgetResizable(True)
        sel_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.sel_container = QWidget()
        self.sel_layout = QFormLayout(self.sel_container)
        self.sel_layout.setSpacing(6)
        sel_scroll.setWidget(self.sel_container)
        sg_v = QVBoxLayout(self.sel_grp)
        sg_v.setContentsMargins(4, 6, 4, 4)
        sg_v.addWidget(sel_scroll)

        splitter.addWidget(meta_grp)
        splitter.addWidget(layers_grp)
        splitter.addWidget(self.sel_grp)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setStretchFactor(2, 1)

        layout.addWidget(splitter)

        # Attach right dock next to central widget
        main_split = QSplitter(Qt.Orientation.Horizontal, self)
        main_split.setChildrenCollapsible(False)
        main_split.addWidget(self.takeCentralWidget())
        main_split.addWidget(dock)
        main_split.setStretchFactor(0, 1)
        main_split.setStretchFactor(1, 0)
        self.setCentralWidget(main_split)

    def _build_statusbar(self):
        sb = self.statusBar()
        self.lbl_cursor = QLabel("X: 0.00 mm / 0.00 in  |  Y: 0.00 mm / 0.00 in")
        self.lbl_dims = QLabel("Ready — Select a shape to edit mm/in dimensions or grab an edge.")
        sb.addWidget(self.lbl_cursor)
        sb.addPermanentWidget(self.lbl_dims)

    # --- Tool & Style Handlers ---
    def _select_tool(self, key: str):
        self.canvas.set_tool(key)
        if key in self._tool_actions:
            self._tool_actions[key].setChecked(True)

    def _on_canvas_tool_changed(self, key: str):
        if key in self._tool_actions:
            self._tool_actions[key].setChecked(True)

    def _on_fill_color_changed(self, hex_col: str):
        self.canvas.fill_color = hex_col
        if isinstance(self.canvas.selected_item, PartShape) and not self.canvas.no_fill:
            self.canvas.selected_item.fill_color = hex_col
            self.canvas.push_undo()
            self.canvas.viewport().update()

    def _on_no_fill_toggled(self, checked: bool):
        self.canvas.no_fill = checked
        if isinstance(self.canvas.selected_item, PartShape):
            self.canvas.selected_item.fill_color = "" if checked else self.canvas.fill_color
            self.canvas.push_undo()
            self.canvas.viewport().update()

    def _on_stroke_color_changed(self, hex_col: str):
        self.canvas.stroke_color = hex_col
        if isinstance(self.canvas.selected_item, PartShape):
            self.canvas.selected_item.stroke_color = hex_col
            self.canvas.push_undo()
            self.canvas.viewport().update()

    def _on_stroke_width_changed(self, val: float):
        self.canvas.stroke_width_mm = val
        if isinstance(self.canvas.selected_item, PartShape):
            self.canvas.selected_item.stroke_width_mm = val
            self.canvas.push_undo()
            self.canvas.viewport().update()

    def _on_rounded_rect_toggled(self, checked: bool):
        new_r = 0.3 if checked else 0.0
        self.canvas.corner_radius_mm = new_r
        if isinstance(self.canvas.selected_item, PartShape) and self.canvas.selected_item.kind == "rect":
            self.canvas.selected_item.corner_radius_mm = new_r
            self.canvas.push_undo()
            self._refresh_selected_props()
            self.canvas.viewport().update()

    def _on_font_size_changed(self, val: float):
        self.canvas.font_size_mm = val
        if isinstance(self.canvas.selected_item, PartShape) and self.canvas.selected_item.kind == "text":
            self.canvas.selected_item.font_size_mm = val
            self.canvas.push_undo()
            self.canvas.viewport().update()

    def _on_pin_type_changed(self, ptype: str):
        self.canvas.pin_type = ptype
        if isinstance(self.canvas.selected_item, PartPin):
            self.canvas.selected_item.pin_type = ptype
            self.canvas.push_undo()
            self.canvas.viewport().update()

    # --- Layer Icons & Panel ---
    @staticmethod
    def _make_eye_icon(hidden: bool) -> QIcon:
        size = 22
        pix = QPixmap(size, size)
        pix.fill(Qt.GlobalColor.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        col = QColor(150, 155, 165) if hidden else QColor(235, 238, 242)
        p.setPen(QPen(col, 1.9))
        p.setBrush(Qt.BrushStyle.NoBrush)
        eye_path = QPainterPath()
        eye_path.moveTo(2.0, size / 2.0)
        eye_path.quadTo(size / 2.0, 2.5, size - 2.0, size / 2.0)
        eye_path.quadTo(size / 2.0, size - 2.5, 2.0, size / 2.0)
        p.drawPath(eye_path)
        p.setBrush(col)
        p.drawEllipse(QRectF(size / 2.0 - 3.0, size / 2.0 - 3.0, 6.0, 6.0))
        if hidden:
            p.setPen(QPen(QColor(240, 80, 80), 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(3, size - 3, size - 3, 3)
        p.end()
        return QIcon(pix)

    @staticmethod
    def _make_lock_icon(locked: bool) -> QIcon:
        size = 22
        pix = QPixmap(size, size)
        pix.fill(Qt.GlobalColor.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        col = QColor(245, 185, 60) if locked else QColor(170, 175, 185)
        p.setPen(QPen(col, 1.9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.setBrush(Qt.BrushStyle.NoBrush)
        shackle = QPainterPath()
        if locked:
            shackle.moveTo(6.5, 10.5)
            shackle.lineTo(6.5, 6.5)
            shackle.arcTo(QRectF(6.5, 2.8, 9.0, 7.4), 180, -180)
            shackle.lineTo(15.5, 10.5)
        else:
            shackle.moveTo(6.5, 10.5)
            shackle.lineTo(6.5, 6.0)
            shackle.arcTo(QRectF(6.5, 2.5, 9.0, 7.0), 180, -135)
        p.drawPath(shackle)
        p.setBrush(col if locked else Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(4.5, 10.5, 13.0, 8.5), 2.0, 2.0)
        p.end()
        return QIcon(pix)

    def _refresh_layers_list(self):
        self.layers_list.blockSignals(True)
        self.layers_list.clear()
        active_row = 0
        for idx, layer in enumerate(self.doc.layers):
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, layer.uid)
            row_w = QWidget()
            row_w.setStyleSheet("background: transparent;")
            h = QHBoxLayout(row_w)
            h.setContentsMargins(4, 3, 4, 3)
            h.setSpacing(6)

            btn_vis = QToolButton()
            btn_vis.setIcon(self._make_eye_icon(not layer.visible))
            btn_vis.setIconSize(QSize(20, 20))
            btn_vis.setFixedSize(26, 26)
            btn_vis.setToolTip("Show / Hide Layer")
            btn_vis.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            btn_vis.setStyleSheet("QToolButton { background: transparent; border: none; padding: 2px; border-radius: 4px; } QToolButton:hover { background: #35373c; }")
            btn_vis.clicked.connect(lambda _=False, uid=layer.uid: self._toggle_layer_vis_by_uid(uid))
            h.addWidget(btn_vis)

            btn_lock = QToolButton()
            btn_lock.setIcon(self._make_lock_icon(layer.locked))
            btn_lock.setIconSize(QSize(20, 20))
            btn_lock.setFixedSize(26, 26)
            btn_lock.setToolTip("Lock / Unlock Layer")
            btn_lock.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            btn_lock.setStyleSheet("QToolButton { background: transparent; border: none; padding: 2px; border-radius: 4px; } QToolButton:hover { background: #35373c; }")
            btn_lock.clicked.connect(lambda _=False, uid=layer.uid: self._toggle_layer_lock_by_uid(uid))
            h.addWidget(btn_lock)

            lbl = QLabel(layer.name)
            lbl.setStyleSheet("color: #f2f3f5; font-weight: bold;" if layer.visible else "color: #6d727c;")
            h.addWidget(lbl, 1)

            cnt = QLabel(f"({len(layer.shapes) + len(layer.pins)})")
            cnt.setStyleSheet("color: #949ba4; font-size: 10px;")
            h.addWidget(cnt)

            item.setSizeHint(row_w.sizeHint())
            self.layers_list.addItem(item)
            self.layers_list.setItemWidget(item, row_w)
            if layer.uid == self.canvas.active_layer_uid:
                active_row = idx

        if self.layers_list.count() > 0:
            self.layers_list.setCurrentRow(active_row)
        self.layers_list.blockSignals(False)

    def _on_layer_row_selected(self, row: int):
        if 0 <= row < len(self.doc.layers):
            self.canvas.set_active_layer(self.doc.layers[row].uid)

    def _on_layer_double_clicked(self, item: QListWidgetItem):
        uid = item.data(Qt.ItemDataRole.UserRole)
        for layer in self.doc.layers:
            if layer.uid == uid:
                new_name, ok = QInputDialog.getText(self, "Rename Layer", "Layer name:", text=layer.name)
                if ok and new_name.strip():
                    layer.name = new_name.strip()
                    self.canvas.push_undo()
                    self._refresh_layers_list()
                break

    def _toggle_layer_vis_by_uid(self, uid: str):
        for layer in self.doc.layers:
            if layer.uid == uid:
                self._toggle_layer_vis(layer)
                return

    def _toggle_layer_lock_by_uid(self, uid: str):
        for layer in self.doc.layers:
            if layer.uid == uid:
                self._toggle_layer_lock(layer)
                return

    def _toggle_layer_vis(self, layer: PartLayer):
        layer.visible = not layer.visible
        if not layer.visible and self.canvas.selected_item is not None:
            if self.canvas.selected_item in layer.shapes or self.canvas.selected_item in layer.pins:
                self.canvas.selected_item = None
                self.canvas._update_dim_badges()
                self._refresh_selected_props()
        self.canvas.push_undo()
        self._refresh_layers_list()
        self.canvas.viewport().update()

    def _toggle_layer_lock(self, layer: PartLayer):
        layer.locked = not layer.locked
        if layer.locked and self.canvas.selected_item is not None:
            if self.canvas.selected_item in layer.shapes or self.canvas.selected_item in layer.pins:
                self.canvas.selected_item = None
                self.canvas._update_dim_badges()
                self._refresh_selected_props()
        self.canvas.push_undo()
        self._refresh_layers_list()
        self.canvas.viewport().update()

    def _add_layer(self):
        new_layer = PartLayer(name=f"Layer {len(self.doc.layers) + 1}")
        self.doc.layers.insert(0, new_layer)
        self.canvas.set_active_layer(new_layer.uid)
        self.canvas.push_undo()
        self._refresh_layers_list()

    def _dup_layer(self):
        cur = self.canvas.get_active_layer()
        if cur is None:
            return
        d = cur.to_dict()
        d["uid"] = uuid.uuid4().hex[:10]
        d["name"] = f"{cur.name} Copy"
        for s in d["shapes"]:
            s["uid"] = uuid.uuid4().hex[:10]
        for p in d["pins"]:
            p["uid"] = uuid.uuid4().hex[:10]
        dup = PartLayer.from_dict(d)
        idx = self.doc.layers.index(cur)
        self.doc.layers.insert(idx, dup)
        self.canvas.set_active_layer(dup.uid)
        self.canvas.push_undo()
        self._refresh_layers_list()
        self.canvas.viewport().update()

    def _move_layer(self, delta: int):
        cur = self.canvas.get_active_layer()
        if cur is None:
            return
        idx = self.doc.layers.index(cur)
        new_idx = idx + delta
        if 0 <= new_idx < len(self.doc.layers):
            self.doc.layers[idx], self.doc.layers[new_idx] = self.doc.layers[new_idx], self.doc.layers[idx]
            self.canvas.push_undo()
            self._refresh_layers_list()
            self.canvas.scene.update()
            self.canvas.viewport().update()

    def _del_layer(self):
        if len(self.doc.layers) <= 1:
            QMessageBox.information(self, "Layers", "At least one layer must remain.")
            return
        cur = self.canvas.get_active_layer()
        if cur is None:
            return
        self.doc.layers.remove(cur)
        self.canvas.set_active_layer(self.doc.layers[0].uid)
        self.canvas.selected_item = None
        self.canvas.push_undo()
        self._refresh_layers_list()
        self._refresh_selected_props()
        self.canvas.viewport().update()

    # --- Selected Item Inspector ---
    def _clear_sel_layout(self):
        while self.sel_layout.rowCount() > 0:
            self.sel_layout.removeRow(0)

    def _refresh_selected_props(self):
        if self._editing_from_panel:
            return
        self._updating_props = True
        try:
            self._clear_sel_layout()
            item = self.canvas.selected_item
            if item is None:
                lbl = QLabel("No item selected.\nClick a shape or pin, or click an edge mm/in badge to resize.")
                lbl.setWordWrap(True)
                lbl.setStyleSheet("color: #80848e; font-size: 11px;")
                self.sel_layout.addRow(lbl)
                return

            if isinstance(item, PartShape):
                self.sel_layout.addRow("Type:", QLabel(item.kind.capitalize()))

                if item.kind == "text":
                    txt_edit = QLineEdit(item.text)
                    txt_edit.textChanged.connect(lambda t: self._update_shape_field(item, "text", t))
                    self.sel_layout.addRow("Text:", txt_edit)

                    fs_spin = QDoubleSpinBox()
                    fs_spin.setRange(0.5, 20.0)
                    fs_spin.setSingleStep(0.2)
                    fs_spin.setValue(item.font_size_mm)
                    fs_spin.setSuffix(" mm")
                    fs_spin.valueChanged.connect(lambda v: self._update_shape_field(item, "font_size_mm", v))
                    self.sel_layout.addRow("Font Size:", fs_spin)

                bx, by, bw, bh = item.bounds_mm()
                w_spin = QDoubleSpinBox()
                w_spin.setRange(0.2, 200.0)
                w_spin.setDecimals(2)
                w_spin.setValue(bw)
                w_spin.setSuffix(f" mm ({mm_to_in(bw):.2f} in)")
                w_spin.valueChanged.connect(lambda v, s=item, sp=w_spin: self._on_panel_dim_changed(s, "x", v, sp))
                self.sel_layout.addRow("Width (X):", w_spin)

                h_spin = QDoubleSpinBox()
                h_spin.setRange(0.2, 200.0)
                h_spin.setDecimals(2)
                h_spin.setValue(bh)
                h_spin.setSuffix(f" mm ({mm_to_in(bh):.2f} in)")
                h_spin.valueChanged.connect(lambda v, s=item, sp=h_spin: self._on_panel_dim_changed(s, "y", v, sp))
                self.sel_layout.addRow("Height (Y):", h_spin)

                if item.kind == "rect":
                    chk_round = QCheckBox("Rounded Corners")
                    chk_round.setChecked(item.corner_radius_mm > 0.0)
                    self.sel_layout.addRow("", chk_round)

                    cr_spin = QDoubleSpinBox()
                    cr_spin.setRange(0.0, 20.0)
                    cr_spin.setSingleStep(0.1)
                    cr_spin.setValue(item.corner_radius_mm)
                    cr_spin.setSuffix(" mm")
                    cr_spin.valueChanged.connect(lambda v, chk=chk_round: self._on_panel_corner_radius_changed(item, v, chk))
                    chk_round.toggled.connect(lambda ch, sp=cr_spin: sp.setValue(0.3 if ch else 0.0))
                    self.sel_layout.addRow("Corner R:", cr_spin)

                if item.kind == "line":
                    chk_curved = QCheckBox("Curved Line")
                    chk_curved.setChecked(item.curved)
                    chk_curved.setToolTip("Enable a draggable curve control handle on this line")
                    chk_curved.toggled.connect(lambda ch, s=item: self._on_panel_line_curved_toggled(s, ch))
                    self.sel_layout.addRow("", chk_curved)

                if item.kind in ("rect", "ellipse", "line"):
                    th_spin = QDoubleSpinBox()
                    th_spin.setRange(0.05 if item.kind == "line" else 0.0, 10.0)
                    th_spin.setSingleStep(0.05)
                    th_spin.setDecimals(2)
                    th_spin.setValue(item.stroke_width_mm)
                    th_spin.setSuffix(" mm")
                    th_spin.valueChanged.connect(lambda v, s=item: self._on_panel_thickness_changed(s, v))
                    self.sel_layout.addRow("Thickness:" if item.kind == "line" else "Stroke W:", th_spin)

                    chk_cutter = QCheckBox("Cutter (Through-Hole)")
                    chk_cutter.setChecked(item.is_cutter)
                    chk_cutter.setToolTip("Subtract this shape as a through-hole from all shapes it touches")
                    chk_cutter.toggled.connect(lambda ch, s=item: self._on_panel_cutter_toggled(s, ch))
                    self.sel_layout.addRow("", chk_cutter)

                if item.kind == "image":
                    op_row = QHBoxLayout()
                    op_slider = QSlider(Qt.Orientation.Horizontal)
                    op_slider.setRange(5, 100)
                    op_slider.setValue(int(round(item.opacity * 100)))
                    op_lbl = QLabel(f"{int(round(item.opacity * 100))}%")
                    op_lbl.setFixedWidth(36)
                    op_slider.valueChanged.connect(
                        lambda v, s=item, l=op_lbl: self._on_panel_image_opacity_changed(s, v, l)
                    )
                    op_row.addWidget(op_slider, 1)
                    op_row.addWidget(op_lbl)
                    self.sel_layout.addRow("Opacity:", op_row)

                    rot_spin = QDoubleSpinBox()
                    rot_spin.setRange(-360.0, 360.0)
                    rot_spin.setSingleStep(5.0)
                    rot_spin.setDecimals(1)
                    rot_spin.setValue(item.rotation)
                    rot_spin.setSuffix("°")
                    rot_spin.valueChanged.connect(lambda v, s=item: self._on_panel_image_rot_changed(s, v))
                    self.sel_layout.addRow("Rotation:", rot_spin)

            elif isinstance(item, PartPin):
                name_edit = QLineEdit(item.name)
                name_edit.textChanged.connect(lambda t: self._update_pin_field(item, "name", t))
                self.sel_layout.addRow("Pin Name:", name_edit)

                type_combo = QComboBox()
                type_combo.addItems(["io", "power", "ground"])
                type_combo.setCurrentText(item.pin_type)
                type_combo.currentTextChanged.connect(lambda t: self._update_pin_field(item, "pin_type", t))
                self.sel_layout.addRow("Pin Type:", type_combo)

                x_spin = QDoubleSpinBox()
                x_spin.setRange(-200.0, 200.0)
                x_spin.setDecimals(2)
                x_spin.setValue(item.x_mm)
                x_spin.setSuffix(f" mm ({mm_to_in(item.x_mm):.2f} in)")
                x_spin.valueChanged.connect(lambda v, p=item, sp=x_spin: self._on_panel_pin_pos_changed(p, "x_mm", v, sp))
                self.sel_layout.addRow("X Pos:", x_spin)

                y_spin = QDoubleSpinBox()
                y_spin.setRange(-200.0, 200.0)
                y_spin.setDecimals(2)
                y_spin.setValue(item.y_mm)
                y_spin.setSuffix(f" mm ({mm_to_in(item.y_mm):.2f} in)")
                y_spin.valueChanged.connect(lambda v, p=item, sp=y_spin: self._on_panel_pin_pos_changed(p, "y_mm", v, sp))
                self.sel_layout.addRow("Y Pos:", y_spin)
        finally:
            self._updating_props = False

    def _on_panel_dim_changed(self, shape: PartShape, axis: str, new_mm: float, spin: QDoubleSpinBox):
        if self._updating_props:
            return
        self._editing_from_panel = True
        try:
            if shape.kind == "line":
                if axis == "x":
                    sign = 1.0 if shape.x2 >= shape.x else -1.0
                    shape.x2 = shape.x + sign * new_mm
                else:
                    sign = 1.0 if shape.y2 >= shape.y else -1.0
                    shape.y2 = shape.y + sign * new_mm
            else:
                if axis == "x":
                    shape.w = max(0.2, new_mm)
                else:
                    shape.h = max(0.2, new_mm)
            spin.blockSignals(True)
            spin.setSuffix(f" mm ({mm_to_in(new_mm):.2f} in)")
            spin.blockSignals(False)
            self.canvas.push_undo()
            self.canvas._update_dim_badges()
            self.canvas.viewport().update()
        finally:
            self._editing_from_panel = False

    def _on_panel_corner_radius_changed(self, shape: PartShape, val: float, chk: QCheckBox):
        if self._updating_props:
            return
        self._editing_from_panel = True
        try:
            shape.corner_radius_mm = val
            chk.blockSignals(True)
            chk.setChecked(val > 0.0)
            chk.blockSignals(False)
            self.canvas.push_undo()
            self.canvas.viewport().update()
        finally:
            self._editing_from_panel = False

    def _on_panel_line_curved_toggled(self, shape: PartShape, checked: bool):
        if self._updating_props:
            return
        self._editing_from_panel = True
        try:
            shape.curved = bool(checked)
            if shape.curved and shape.cx == 0.0 and shape.cy == 0.0:
                shape.cx = (shape.x + shape.x2) / 2.0
                shape.cy = (shape.y + shape.y2) / 2.0
            self.canvas.push_undo()
            self.canvas.viewport().update()
        finally:
            self._editing_from_panel = False

    def _on_panel_thickness_changed(self, shape: PartShape, val: float):
        if self._updating_props:
            return
        self._editing_from_panel = True
        try:
            shape.stroke_width_mm = float(val)
            self.canvas.push_undo()
            self.canvas.viewport().update()
        finally:
            self._editing_from_panel = False

    def _on_panel_cutter_toggled(self, shape: PartShape, checked: bool):
        if self._updating_props:
            return
        self._editing_from_panel = True
        try:
            shape.is_cutter = bool(checked)
            self.canvas.push_undo()
            self.canvas.viewport().update()
        finally:
            self._editing_from_panel = False

    def _on_panel_image_opacity_changed(self, shape: PartShape, pct: int, lbl: QLabel):
        if self._updating_props:
            return
        self._editing_from_panel = True
        try:
            shape.opacity = max(0.05, min(1.0, pct / 100.0))
            lbl.setText(f"{pct}%")
            self.canvas.viewport().update()
        finally:
            self._editing_from_panel = False

    def _on_panel_image_rot_changed(self, shape: PartShape, deg: float):
        if self._updating_props:
            return
        self._editing_from_panel = True
        try:
            shape.rotation = deg
            self.canvas.viewport().update()
        finally:
            self._editing_from_panel = False

    def _add_reference_image_dialog(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Select Reference Image", "",
            "Images (*.png *.jpg *.jpeg *.bmp *.webp *.gif);;All Files (*)",
        )
        if path:
            self.canvas.add_reference_image(path)

    def _on_panel_pin_pos_changed(self, pin: PartPin, field: str, val: float, spin: QDoubleSpinBox):
        if self._updating_props:
            return
        self._editing_from_panel = True
        try:
            setattr(pin, field, val)
            spin.blockSignals(True)
            spin.setSuffix(f" mm ({mm_to_in(val):.2f} in)")
            spin.blockSignals(False)
            self.canvas.push_undo()
            self.canvas.viewport().update()
        finally:
            self._editing_from_panel = False

    def _update_shape_field(self, shape: PartShape, field: str, val):
        if self._updating_props:
            return
        setattr(shape, field, val)
        self.canvas.viewport().update()

    def _update_pin_field(self, pin: PartPin, field: str, val):
        if self._updating_props:
            return
        setattr(pin, field, val)
        self.canvas.viewport().update()

    def _on_selection_changed(self, item):
        self._refresh_layers_list()
        self._refresh_selected_props()

    def _on_document_changed(self):
        self._refresh_layers_list()
        self._refresh_selected_props()

    def _on_cursor_moved(self, x_mm: float, y_mm: float, snap_lbl: str):
        self.lbl_cursor.setText(
            f"X: {x_mm:.2f} mm / {mm_to_in(x_mm):.2f} in  |  Y: {y_mm:.2f} mm / {mm_to_in(y_mm):.2f} in  [{snap_lbl}]"
        )

    def _on_live_dim_changed(self, text: str):
        self.lbl_dims.setText(text)

    # --- File & Export Operations ---
    def _new_part(self):
        self.doc = PartDocument()
        self._current_project_path = None
        self.canvas.doc = self.doc
        self.canvas.active_layer_uid = self.doc.layers[0].uid
        self.canvas.selected_item = None
        self.canvas._undo_stack = [self.doc.to_dict()]
        self.canvas._redo_stack.clear()
        self.edit_part_name.setText(self.doc.name)
        self.edit_part_label.setText(self.doc.default_label)
        self.edit_part_cat.setText(self.doc.category)
        self.edit_part_tags.setText(", ".join(self.doc.tags))
        self._refresh_layers_list()
        self._refresh_selected_props()
        self.canvas.viewport().update()

    def _save_project(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Part Maker Project", f"{self.doc.name}.pmpart",
            "Part Maker Project (*.pmpart);;All Files (*)",
        )
        if not path:
            return
        with open(path, "w", encoding="utf-8") as f:
            f.write(self.doc.to_json())
        self._current_project_path = path

    def _open_project(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Open Part Maker Project", "",
            "Part Maker Project (*.pmpart);;All Files (*)",
        )
        if not path:
            return
        with open(path, "r", encoding="utf-8") as f:
            self.doc = PartDocument.from_json(f.read())
        self._current_project_path = path
        self.canvas.doc = self.doc
        self.canvas.active_layer_uid = self.doc.layers[0].uid if self.doc.layers else ""
        self.canvas.selected_item = None
        self.canvas._pixmap_cache.clear()
        self.canvas._undo_stack = [self.doc.to_dict()]
        self.canvas._redo_stack.clear()
        self.edit_part_name.setText(self.doc.name)
        self.edit_part_label.setText(self.doc.default_label)
        self.edit_part_cat.setText(self.doc.category)
        self.edit_part_tags.setText(", ".join(self.doc.tags))
        self._refresh_layers_list()
        self._refresh_selected_props()
        self.canvas._update_dim_badges()
        self.canvas.scene.update()
        self.canvas.viewport().update()

    def _export_svg(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Export SVG", f"{self.doc.name}.svg", "SVG Files (*.svg);;All Files (*)"
        )
        if not path:
            return
        with open(path, "wb") as f:
            f.write(self.doc.to_svg_bytes())
        QMessageBox.information(self, "Export SVG", f"SVG saved to:\n{path}")

    def build_component_def(self) -> FritzingComponentDef:
        """Converts the PartDocument into a PerfBoardMaker-compatible FritzingComponentDef."""
        return doc_to_component_def(self.doc)

    def _save_to_library(self):
        comp_def = self.build_component_def()
        save_downloaded_part(comp_def)
        self.part_saved.emit(comp_def)
        QMessageBox.information(
            self,
            "Saved to Library",
            f"'{comp_def.name}' has been saved to PerfBoardMaker!\n\n"
            f"Category: {comp_def.category}\n"
            f"Grid Pins: {len(comp_def.pins)} | Off-Grid/Jumper Pins: {len(comp_def.off_grid_pins)}",
        )
