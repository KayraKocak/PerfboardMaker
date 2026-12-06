"""
Interactive CAD/Paint-style canvas for the Part Maker editor.
Supports shapes (rect, ellipse, line, text), fill tool, grid/half-step/free pins,
Photoshop-style layer rendering, edge resize handles, and separately clickable mm/in dimension overlays.
"""
from __future__ import annotations

import base64
import copy
import math
import os
import re
import urllib.request
from typing import Any

from PyQt6.QtCore import Qt, QBuffer, QIODevice, QPointF, QRectF, pyqtSignal
from PyQt6.QtGui import (
    QBrush, QColor, QCursor, QDragEnterEvent, QDragMoveEvent, QDropEvent,
    QFont, QImage, QKeyEvent, QMouseEvent, QPainter, QPainterPath, QPen, QPixmap,
    QTransform, QWheelEvent,
)
from PyQt6.QtWidgets import (
    QFrame, QGraphicsScene, QGraphicsView, QHBoxLayout, QInputDialog,
    QLabel, QLineEdit, QPushButton, QWidget,
)

from app.part_maker.models import (
    MM_PER_HOLE, MM_PER_INCH, PartDocument, PartLayer, PartPin, PartShape,
    format_dim_pair, in_to_mm, mm_to_in,
)

PX_PER_MM = 12.0  # Scene units per millimeter


class _DimensionBadge(QFrame):
    """
    Floating dimension badge centered on an edge of a selected shape.
    The mm value and inch value are separately clickable to edit that axis directly.
    """
    value_committed = pyqtSignal(str, float)  # (axis: "x"|"y", new_mm_value)

    def __init__(self, axis: str, parent: QWidget):
        super().__init__(parent)
        self.axis = axis
        self._mm_val: float = 0.0
        self._editing_unit: str | None = None

        self.setStyleSheet("""
            _DimensionBadge {
                background-color: rgba(24, 25, 30, 235);
                border: 1px solid #5865f2;
                border-radius: 4px;
            }
            QPushButton {
                background: transparent;
                border: none;
                color: #f2f3f5;
                font-family: 'Segoe UI', Arial;
                font-size: 11px;
                font-weight: bold;
                padding: 1px 4px;
                border-radius: 3px;
            }
            QPushButton:hover {
                background-color: #5865f2;
                color: #ffffff;
            }
            QLabel {
                color: #80848e;
                font-size: 11px;
                font-weight: bold;
                background: transparent;
            }
            QLineEdit {
                background-color: #111214;
                color: #ffffff;
                border: 1px solid #00e6ff;
                border-radius: 3px;
                font-size: 11px;
                font-weight: bold;
                padding: 1px 4px;
            }
        """)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 2, 4, 2)
        layout.setSpacing(2)

        self.btn_mm = QPushButton("0.00 mm")
        self.btn_mm.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_mm.setToolTip("Click to edit dimension in millimeters (mm)")
        self.btn_mm.clicked.connect(lambda: self._start_edit("mm"))

        self.lbl_sep = QLabel("/")

        self.btn_in = QPushButton("0.00 in")
        self.btn_in.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_in.setToolTip("Click to edit dimension in inches (in)")
        self.btn_in.clicked.connect(lambda: self._start_edit("in"))

        self.edit_box = QLineEdit()
        self.edit_box.setFixedWidth(68)
        self.edit_box.hide()
        self.edit_box.returnPressed.connect(self._commit_edit)
        self.edit_box.editingFinished.connect(self._cancel_or_commit_on_blur)

        layout.addWidget(self.btn_mm)
        layout.addWidget(self.lbl_sep)
        layout.addWidget(self.btn_in)
        layout.addWidget(self.edit_box)
        self.hide()

    def set_dimension_mm(self, mm_val: float):
        self._mm_val = max(0.0, float(mm_val))
        if self._editing_unit is None:
            self.btn_mm.setText(f"{self._mm_val:.2f} mm")
            self.btn_in.setText(f"{mm_to_in(self._mm_val):.2f} in")
            self.adjustSize()

    def _start_edit(self, unit: str):
        self._editing_unit = unit
        self.btn_mm.hide()
        self.lbl_sep.hide()
        self.btn_in.hide()
        val = self._mm_val if unit == "mm" else mm_to_in(self._mm_val)
        self.edit_box.setText(f"{val:.3f}".rstrip("0").rstrip(".") if "." in f"{val:.3f}" else f"{val:.3f}")
        self.edit_box.show()
        self.edit_box.selectAll()
        self.edit_box.setFocus()
        self.adjustSize()

    def _finish_edit_ui(self):
        self._editing_unit = None
        self.edit_box.hide()
        self.btn_mm.show()
        self.lbl_sep.show()
        self.btn_in.show()
        self.adjustSize()

    def _commit_edit(self):
        if self._editing_unit is None:
            return
        unit = self._editing_unit
        txt = self.edit_box.text().strip().replace(",", ".")
        self._finish_edit_ui()
        try:
            num = float(txt)
        except ValueError:
            return
        if num <= 0.0:
            return
        new_mm = num if unit == "mm" else in_to_mm(num)
        self.value_committed.emit(self.axis, new_mm)

    def _cancel_or_commit_on_blur(self):
        if self._editing_unit is not None:
            self._commit_edit()


class PartMakerCanvas(QGraphicsView):
    """Interactive 2D CAD/Paint canvas for Part Maker."""

    selection_changed = pyqtSignal(object)  # PartShape | PartPin | None
    document_changed = pyqtSignal()
    cursor_moved = pyqtSignal(float, float, str)  # (x_mm, y_mm, snap_label)
    live_dim_changed = pyqtSignal(str)  # formatted dimension text
    tool_changed = pyqtSignal(str)  # current tool key

    def __init__(self, doc: PartDocument, parent=None):
        super().__init__(parent)
        self.doc = doc
        self.active_layer_uid: str = doc.layers[0].uid if doc.layers else ""
        self.current_tool: str = "select"  # select, rect, ellipse, line, text, fill, pin

        # Current style settings
        self.fill_color: str = "#1e7a3c"
        self.no_fill: bool = False
        self.stroke_color: str = "#0f3d1e"
        self.stroke_width_mm: float = 0.25
        self.corner_radius_mm: float = 0.3
        self.font_size_mm: float = 1.8
        self.text_bold: bool = True
        self.pin_type: str = "io"

        # Selection & interaction state
        self.selected_item: PartShape | PartPin | None = None
        self._drag_mode: str = ""  # "", "move", "resize", "draw", "pan"
        self._resize_handle: str = ""  # "tl","t","tr","r","br","b","bl","l","p1","p2"
        self._drag_start_mm = QPointF()
        self._orig_shape_snapshot: dict[str, Any] | None = None
        self._orig_pin_pos: tuple[float, float] | None = None
        self._drawing_shape: PartShape | None = None
        self._hover_pin_mm: tuple[float, float, str] | None = None
        self._snap_guides_x: list[float] = []
        self._snap_guides_y: list[float] = []

        self._is_panning = False
        self._pan_start = QPointF()
        self._space_down = False

        # Undo / Redo stacks
        self._undo_stack: list[dict[str, Any]] = [self.doc.to_dict()]
        self._redo_stack: list[dict[str, Any]] = []

        self.scene = QGraphicsScene(self)
        self.scene.setSceneRect(-120 * PX_PER_MM, -120 * PX_PER_MM, 240 * PX_PER_MM, 240 * PX_PER_MM)
        self.setScene(self.scene)

        self.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.FullViewportUpdate)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._pixmap_cache: dict[str, QPixmap] = {}

        # Edge dimension overlays (separately clickable mm / in)
        self.dim_badge_x = _DimensionBadge("x", self.viewport())
        self.dim_badge_y = _DimensionBadge("y", self.viewport())
        self.dim_badge_x.value_committed.connect(self._on_dim_badge_committed)
        self.dim_badge_y.value_committed.connect(self._on_dim_badge_committed)

        self.scale(1.6, 1.6)
        self.centerOn(2.54 * PX_PER_MM, 2.54 * PX_PER_MM)

    # --- Layer helpers ---
    def get_active_layer(self) -> PartLayer | None:
        for layer in self.doc.layers:
            if layer.uid == self.active_layer_uid:
                return layer
        return self.doc.layers[0] if self.doc.layers else None

    def set_active_layer(self, uid: str):
        if self.active_layer_uid == uid:
            return
        self.active_layer_uid = uid
        if self.selected_item is not None:
            self.selected_item = None
            self.selection_changed.emit(None)
        self._update_dim_badges()
        self.viewport().update()

    def set_tool(self, tool: str):
        self.current_tool = tool
        self._drawing_shape = None
        self._hover_pin_mm = None
        if tool == "select":
            self.setCursor(Qt.CursorShape.ArrowCursor)
        elif tool == "fill":
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.setCursor(Qt.CursorShape.CrossCursor)
        self.viewport().update()

    # --- Undo / Redo ---
    def push_undo(self):
        snap = self.doc.to_dict()
        if self._undo_stack and self._undo_stack[-1] == snap:
            return
        self._undo_stack.append(snap)
        if len(self._undo_stack) > 100:
            self._undo_stack.pop(0)
        self._redo_stack.clear()

    def undo(self):
        if len(self._undo_stack) <= 1:
            return
        cur = self._undo_stack.pop()
        self._redo_stack.append(cur)
        self._restore_snapshot(self._undo_stack[-1])

    def redo(self):
        if not self._redo_stack:
            return
        nxt = self._redo_stack.pop()
        self._undo_stack.append(nxt)
        self._restore_snapshot(nxt)

    def _restore_snapshot(self, snap: dict[str, Any]):
        restored = PartDocument.from_dict(copy.deepcopy(snap))
        self.doc.name = restored.name
        self.doc.default_label = restored.default_label
        self.doc.category = restored.category
        self.doc.description = restored.description
        self.doc.tags = restored.tags
        self.doc.layers = restored.layers
        self.selected_item = None
        if not any(l.uid == self.active_layer_uid for l in self.doc.layers) and self.doc.layers:
            self.active_layer_uid = self.doc.layers[0].uid
        self.selection_changed.emit(None)
        self.document_changed.emit()
        self._update_dim_badges()
        self.viewport().update()

    # --- Coordinate helpers ---
    def _scene_to_mm(self, pt: QPointF) -> QPointF:
        return QPointF(pt.x() / PX_PER_MM, pt.y() / PX_PER_MM)

    def _mm_to_scene(self, x_mm: float, y_mm: float) -> QPointF:
        return QPointF(x_mm * PX_PER_MM, y_mm * PX_PER_MM)

    def _snap_pin_mm(self, x_mm: float, y_mm: float, modifiers: Qt.KeyboardModifiers) -> tuple[float, float, str]:
        if modifiers & Qt.KeyboardModifier.ShiftModifier:
            return (round(x_mm, 2), round(y_mm, 2), "FREE (Shift)")
        if modifiers & Qt.KeyboardModifier.ControlModifier:
            step = MM_PER_HOLE / 2.0  # 1.27 mm
            return (round(x_mm / step) * step, round(y_mm / step) * step, "HALF-STEP 1.27mm (Ctrl)")
        step = MM_PER_HOLE  # 2.54 mm
        return (round(x_mm / step) * step, round(y_mm / step) * step, "GRID 2.54mm")

    def _snap_shape_move(
        self,
        orig: dict[str, Any],
        dx: float,
        dy: float,
        modifiers: Qt.KeyboardModifiers,
    ) -> tuple[float, float, list[float], list[float]]:
        """
        Snaps a moving shape's Left/Middle-X/Right and Top/Middle-Y/Bottom to the
        perfboard grid (2.54mm), half-step (1.27mm with Ctrl), or free (Shift).
        Returns (snapped_dx, snapped_dy, guides_x_mm, guides_y_mm).
        """
        if modifiers & Qt.KeyboardModifier.ShiftModifier:
            return (dx, dy, [], [])

        step = (MM_PER_HOLE / 2.0) if (modifiers & Qt.KeyboardModifier.ControlModifier) else MM_PER_HOLE

        if orig["kind"] == "line":
            rx1, ry1 = orig["x"] + dx, orig["y"] + dy
            rx2, ry2 = orig["x2"] + dx, orig["y2"] + dy
            raw_bx, raw_by = min(rx1, rx2), min(ry1, ry2)
            bw, bh = abs(rx2 - rx1), abs(ry2 - ry1)
        else:
            raw_bx, raw_by = orig["x"] + dx, orig["y"] + dy
            bw, bh = max(0.1, orig["w"]), max(0.1, orig["h"])

        x_anchors = (raw_bx, raw_bx + bw / 2.0, raw_bx + bw)
        best_dx = min((round(ax / step) * step - ax for ax in x_anchors), key=abs)

        y_anchors = (raw_by, raw_by + bh / 2.0, raw_by + bh)
        best_dy = min((round(ay / step) * step - ay for ay in y_anchors), key=abs)

        final_bx = raw_bx + best_dx
        final_by = raw_by + best_dy

        guides_x: list[float] = []
        for ax in (final_bx, final_bx + bw / 2.0, final_bx + bw):
            gx = round(ax / step) * step
            if abs(ax - gx) < 1e-4 and not any(abs(gx - existing) < 1e-4 for existing in guides_x):
                guides_x.append(gx)

        guides_y: list[float] = []
        for ay in (final_by, final_by + bh / 2.0, final_by + bh):
            gy = round(ay / step) * step
            if abs(ay - gy) < 1e-4 and not any(abs(gy - existing) < 1e-4 for existing in guides_y):
                guides_y.append(gy)

        return (dx + best_dx, dy + best_dy, guides_x, guides_y)

    def _next_pin_name(self) -> str:
        existing = {p.name for l in self.doc.layers for p in l.pins}
        idx = 1
        while f"P{idx}" in existing:
            idx += 1
        return f"P{idx}"

    # --- Hit testing ---
    def _find_item_at_mm(self, pt_mm: QPointF) -> tuple[PartLayer, PartShape | PartPin] | None:
        tol = 0.85
        layer = self.get_active_layer()
        if layer is None or not layer.visible or layer.locked:
            return None
        # Pins on top of shapes in the active layer
        for pin in reversed(layer.pins):
            if math.hypot(pt_mm.x() - pin.x_mm, pt_mm.y() - pin.y_mm) <= 1.2:
                return (layer, pin)
        for s in reversed(layer.shapes):
            if s.kind == "line":
                if s.curved:
                    if self._dist_to_quad_bezier(pt_mm, QPointF(s.x, s.y), QPointF(s.cx, s.cy), QPointF(s.x2, s.y2)) <= max(tol, s.stroke_width_mm):
                        return (layer, s)
                elif self._dist_to_segment(pt_mm, QPointF(s.x, s.y), QPointF(s.x2, s.y2)) <= max(tol, s.stroke_width_mm):
                    return (layer, s)
            elif s.kind == "ellipse":
                rx = max(0.2, s.w / 2.0)
                ry = max(0.2, s.h / 2.0)
                cx = s.x + rx
                cy = s.y + ry
                norm = ((pt_mm.x() - cx) / (rx + 0.4)) ** 2 + ((pt_mm.y() - cy) / (ry + 0.4)) ** 2
                if norm <= 1.0:
                    return (layer, s)
            else:
                bx, by, bw, bh = s.bounds_mm()
                px, py = pt_mm.x(), pt_mm.y()
                if s.kind == "image" and abs(s.rotation) > 1e-6:
                    cx, cy = bx + bw / 2.0, by + bh / 2.0
                    rad = math.radians(-s.rotation)
                    dx, dy = px - cx, py - cy
                    px = cx + dx * math.cos(rad) - dy * math.sin(rad)
                    py = cy + dx * math.sin(rad) + dy * math.cos(rad)
                if (bx - 0.4) <= px <= (bx + bw + 0.4) and (by - 0.4) <= py <= (by + bh + 0.4):
                    return (layer, s)
        return None

    @staticmethod
    def _dist_to_segment(p: QPointF, a: QPointF, b: QPointF) -> float:
        dx = b.x() - a.x()
        dy = b.y() - a.y()
        len_sq = dx * dx + dy * dy
        if len_sq <= 1e-9:
            return math.hypot(p.x() - a.x(), p.y() - a.y())
        t = max(0.0, min(1.0, ((p.x() - a.x()) * dx + (p.y() - a.y()) * dy) / len_sq))
        proj = QPointF(a.x() + t * dx, a.y() + t * dy)
        return math.hypot(p.x() - proj.x(), p.y() - proj.y())

    @staticmethod
    def _dist_to_quad_bezier(p: QPointF, p0: QPointF, p1: QPointF, p2: QPointF, steps: int = 24) -> float:
        min_d = float("inf")
        prev = p0
        for i in range(1, steps + 1):
            t = i / steps
            mt = 1.0 - t
            qx = mt * mt * p0.x() + 2 * mt * t * p1.x() + t * t * p2.x()
            qy = mt * mt * p0.y() + 2 * mt * t * p1.y() + t * t * p2.y()
            cur = QPointF(qx, qy)
            d = PartMakerCanvas._dist_to_segment(p, prev, cur)
            if d < min_d:
                min_d = d
            prev = cur
        return min_d

    def _get_resize_handles_scene(self, shape: PartShape) -> dict[str, QPointF]:
        if shape.kind == "line":
            out = {
                "p1": self._mm_to_scene(shape.x, shape.y),
                "p2": self._mm_to_scene(shape.x2, shape.y2),
            }
            if shape.curved:
                out["cp"] = self._mm_to_scene(shape.cx, shape.cy)
            return out
        bx, by, bw, bh = shape.bounds_mm()
        cx = bx + bw / 2.0
        cy = by + bh / 2.0
        pts_mm = {
            "tl": (bx, by),
            "t":  (cx, by),
            "tr": (bx + bw, by),
            "r":  (bx + bw, cy),
            "br": (bx + bw, by + bh),
            "b":  (cx, by + bh),
            "bl": (bx, by + bh),
            "l":  (bx, cy),
        }
        if shape.kind == "image":
            zoom_scale = max(0.05, abs(self.transform().m11()))
            stem_mm = 22.0 / (PX_PER_MM * zoom_scale)
            pts_mm["rot"] = (cx, by - stem_mm)

        if shape.kind == "image" and abs(shape.rotation) > 1e-6:
            rad = math.radians(shape.rotation)
            cos_a, sin_a = math.cos(rad), math.sin(rad)
            out: dict[str, QPointF] = {}
            for k, (px, py) in pts_mm.items():
                dx, dy = px - cx, py - cy
                out[k] = self._mm_to_scene(cx + dx * cos_a - dy * sin_a, cy + dx * sin_a + dy * cos_a)
            return out

        return {k: self._mm_to_scene(px, py) for k, (px, py) in pts_mm.items()}

    def _hit_resize_handle(self, view_pos: QPointF) -> str:
        if not isinstance(self.selected_item, PartShape):
            return ""
        handles = self._get_resize_handles_scene(self.selected_item)
        for name, s_pt in handles.items():
            vp = self.mapFromScene(s_pt)
            if math.hypot(view_pos.x() - vp.x(), view_pos.y() - vp.y()) <= 8.0:
                return name
        return ""

    # --- Dimension Overlay Badges ---
    def _update_dim_badges(self):
        if not isinstance(self.selected_item, PartShape) or self.selected_item.kind == "text":
            self.dim_badge_x.hide()
            self.dim_badge_y.hide()
            return

        s = self.selected_item
        bx, by, bw, bh = s.bounds_mm()

        self.dim_badge_x.set_dimension_mm(bw)
        self.dim_badge_y.set_dimension_mm(bh)

        # Position X badge centered above top edge
        top_center_vp = self.mapFromScene(self._mm_to_scene(bx + bw / 2.0, by))
        x_w = self.dim_badge_x.width()
        x_h = self.dim_badge_x.height()
        self.dim_badge_x.move(int(top_center_vp.x() - x_w / 2), max(4, int(top_center_vp.y() - x_h - 14)))
        self.dim_badge_x.show()

        # Position Y badge centered to the right of right edge
        right_center_vp = self.mapFromScene(self._mm_to_scene(bx + bw, by + bh / 2.0))
        y_h = self.dim_badge_y.height()
        self.dim_badge_y.move(int(right_center_vp.x() + 14), max(4, int(right_center_vp.y() - y_h / 2)))
        self.dim_badge_y.show()

    def _on_dim_badge_committed(self, axis: str, new_mm: float):
        if not isinstance(self.selected_item, PartShape):
            return
        s = self.selected_item
        if s.kind == "line":
            if axis == "x":
                sign = 1.0 if s.x2 >= s.x else -1.0
                s.x2 = s.x + sign * new_mm
            else:
                sign = 1.0 if s.y2 >= s.y else -1.0
                s.y2 = s.y + sign * new_mm
        else:
            if axis == "x":
                s.w = max(0.2, new_mm)
            else:
                s.h = max(0.2, new_mm)
        self.push_undo()
        self._update_dim_badges()
        self.selection_changed.emit(self.selected_item)
        self.document_changed.emit()
        self.viewport().update()

    # --- Drawing Background Grid & Foreground Shapes ---
    def drawBackground(self, painter: QPainter, rect: QRectF):
        painter.fillRect(rect, QColor("#1b1d21"))

        min_x_mm = int(math.floor(rect.left() / PX_PER_MM / MM_PER_HOLE)) - 1
        max_x_mm = int(math.ceil(rect.right() / PX_PER_MM / MM_PER_HOLE)) + 1
        min_y_mm = int(math.floor(rect.top() / PX_PER_MM / MM_PER_HOLE)) - 1
        max_y_mm = int(math.ceil(rect.bottom() / PX_PER_MM / MM_PER_HOLE)) + 1

        # Half-step minor grid (1.27 mm)
        half = MM_PER_HOLE / 2.0
        painter.setPen(QPen(QColor("#23252a"), 0.8))
        for gx in range(min_x_mm * 2, max_x_mm * 2 + 1):
            x = gx * half * PX_PER_MM
            painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
        for gy in range(min_y_mm * 2, max_y_mm * 2 + 1):
            y = gy * half * PX_PER_MM
            painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))

        # Major 2.54 mm perfboard grid
        painter.setPen(QPen(QColor("#2e3138"), 1.0))
        for gx in range(min_x_mm, max_x_mm + 1):
            x = gx * MM_PER_HOLE * PX_PER_MM
            painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
        for gy in range(min_y_mm, max_y_mm + 1):
            y = gy * MM_PER_HOLE * PX_PER_MM
            painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))

        # Perfboard hole dots at 2.54 mm intersections
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#4a4f5c"))
        for gx in range(min_x_mm, max_x_mm + 1):
            x = gx * MM_PER_HOLE * PX_PER_MM
            for gy in range(min_y_mm, max_y_mm + 1):
                y = gy * MM_PER_HOLE * PX_PER_MM
                painter.drawEllipse(QPointF(x, y), 1.6, 1.6)

        # Origin (0, 0) crosshair
        painter.setPen(QPen(QColor(88, 101, 242, 130), 1.4, Qt.PenStyle.DashLine))
        painter.drawLine(QPointF(0, rect.top()), QPointF(0, rect.bottom()))
        painter.drawLine(QPointF(rect.left(), 0), QPointF(rect.right(), 0))

    def drawForeground(self, painter: QPainter, rect: QRectF):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        cutter_union_mm = self.doc.cutter_union_path_mm()

        # Render bottom-most layer first
        for layer in reversed(self.doc.layers):
            if not layer.visible:
                continue
            for s in layer.shapes:
                self._paint_shape(painter, s, cutter_union_mm=cutter_union_mm)
            for p in layer.pins:
                self._paint_pin(painter, p)

        # Live shape being drawn
        if self._drawing_shape is not None:
            self._paint_shape(painter, self._drawing_shape, is_preview=True)

        # Live pin ghost preview
        if self.current_tool == "pin" and self._hover_pin_mm is not None:
            px_mm, py_mm, snap_lbl = self._hover_pin_mm
            pt = self._mm_to_scene(px_mm, py_mm)
            painter.setPen(QPen(QColor("#00e6ff"), 1.6, Qt.PenStyle.DashLine))
            painter.setBrush(QColor(0, 230, 255, 70))
            painter.drawEllipse(pt, 0.95 * PX_PER_MM, 0.95 * PX_PER_MM)
            painter.setPen(QColor("#00e6ff"))
            painter.setFont(QFont("Arial", 8, QFont.Weight.Bold))
            painter.drawText(QPointF(pt.x() + 12, pt.y() - 10), f"{snap_lbl} ({px_mm:.2f}, {py_mm:.2f} mm)")

        # Pink Photoshop-style Smart Snap Guides while drawing, moving, or resizing
        if self._drag_mode in ("draw", "move", "resize") and (self._snap_guides_x or self._snap_guides_y):
            is_line_snap = (
                (self._drawing_shape is not None and self._drawing_shape.kind == "line")
                or (self._drag_mode in ("move", "resize") and isinstance(self.selected_item, PartShape) and self.selected_item.kind == "line")
            )
            guide_pen = QPen(
                QColor(255, 79, 216, 120),
                1.0 if is_line_snap else 1.5,
                Qt.PenStyle.SolidLine,
            )
            if is_line_snap:
                guide_pen.setCosmetic(True)
            painter.setPen(guide_pen)
            for gx_mm in self._snap_guides_x:
                sx = gx_mm * PX_PER_MM
                painter.drawLine(QPointF(sx, rect.top()), QPointF(sx, rect.bottom()))
            for gy_mm in self._snap_guides_y:
                sy = gy_mm * PX_PER_MM
                painter.drawLine(QPointF(rect.left(), sy), QPointF(rect.right(), sy))

        # Selection outline & handles (zoom-invariant screen size)
        if self.selected_item is not None:
            zoom_scale = max(0.05, abs(self.transform().m11()))
            if isinstance(self.selected_item, PartShape):
                s = self.selected_item
                sel_pen = QPen(QColor("#5865f2"), 1.4, Qt.PenStyle.DashLine)
                sel_pen.setCosmetic(True)
                painter.setPen(sel_pen)
                if s.kind == "line":
                    p1 = self._mm_to_scene(s.x, s.y)
                    p2 = self._mm_to_scene(s.x2, s.y2)
                    if s.curved:
                        cp = self._mm_to_scene(s.cx, s.cy)
                        painter.drawLine(p1, cp)
                        painter.drawLine(cp, p2)
                    else:
                        painter.drawLine(p1, p2)
                else:
                    bx, by, bw, bh = s.bounds_mm()
                    r = QRectF(bx * PX_PER_MM, by * PX_PER_MM, bw * PX_PER_MM, bh * PX_PER_MM)
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    if s.kind == "image" and abs(s.rotation) > 1e-6:
                        painter.save()
                        sc = self._mm_to_scene(bx + bw / 2.0, by + bh / 2.0)
                        painter.translate(sc)
                        painter.rotate(s.rotation)
                        painter.translate(-sc)
                        painter.drawRect(r)
                        painter.restore()
                    else:
                        painter.drawRect(r)

                # Resize & rotate handles: fixed 8x8 screen pixels regardless of zoom
                handles = self._get_resize_handles_scene(s)
                if "rot" in handles and "t" in handles:
                    stem_pen = QPen(QColor("#00e6ff"), 1.2)
                    stem_pen.setCosmetic(True)
                    painter.setPen(stem_pen)
                    painter.drawLine(handles["t"], handles["rot"])

                half_s = 4.0 / zoom_scale
                handle_pen = QPen(QColor("#ffffff"), 1.2)
                handle_pen.setCosmetic(True)
                painter.setPen(handle_pen)
                for k, h_pt in handles.items():
                    if k in ("rot", "cp"):
                        painter.setBrush(QColor("#00e6ff"))
                        painter.drawEllipse(h_pt, half_s * 1.25, half_s * 1.25)
                    else:
                        painter.setBrush(QColor("#5865f2"))
                        painter.drawRect(QRectF(h_pt.x() - half_s, h_pt.y() - half_s, half_s * 2.0, half_s * 2.0))
            elif isinstance(self.selected_item, PartPin):
                pt = self._mm_to_scene(self.selected_item.x_mm, self.selected_item.y_mm)
                painter.setPen(QPen(QColor("#5865f2"), 2.0))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawEllipse(pt, 1.3 * PX_PER_MM, 1.3 * PX_PER_MM)

        painter.restore()
        self._update_dim_badges()

    def _paint_shape(self, painter: QPainter, s: PartShape, is_preview: bool = False, cutter_union_mm: QPainterPath | None = None):
        painter.save()
        if is_preview:
            painter.setOpacity(0.75)

        if s.is_cutter and s.kind in ("rect", "ellipse", "line"):
            c_pen = QPen(QColor(255, 90, 110, 200), 1.4, Qt.PenStyle.DashLine)
            c_pen.setCosmetic(True)
            painter.setPen(c_pen)
            painter.setBrush(QColor(255, 90, 110, 25))
            c_path = QTransform.fromScale(PX_PER_MM, PX_PER_MM).map(s.to_painter_path_mm())
            painter.drawPath(c_path)
            painter.restore()
            return

        if (
            not is_preview
            and cutter_union_mm is not None
            and not cutter_union_mm.isEmpty()
            and s.kind in ("rect", "ellipse", "line")
        ):
            sp_mm = s.to_painter_path_mm()
            if sp_mm.intersects(cutter_union_mm):
                sub_mm = self.doc.subtract_paths_high_res(sp_mm, cutter_union_mm)
                if not sub_mm.isEmpty():
                    sub_scene = QTransform.fromScale(PX_PER_MM, PX_PER_MM).map(sub_mm)
                    if s.kind == "line":
                        col = QColor(s.stroke_color or s.fill_color or "#ffffff")
                        painter.setPen(Qt.PenStyle.NoPen)
                        painter.setBrush(QBrush(col))
                    else:
                        brush = QBrush(QColor(s.fill_color)) if s.fill_color else Qt.BrushStyle.NoBrush
                        pen = QPen(QColor(s.stroke_color), s.stroke_width_mm * PX_PER_MM) if (s.stroke_color and s.stroke_width_mm > 0) else Qt.PenStyle.NoPen
                        painter.setBrush(brush)
                        painter.setPen(pen)
                    painter.drawPath(sub_scene)
                painter.restore()
                return

        if s.kind == "rect":
            r = QRectF(s.x * PX_PER_MM, s.y * PX_PER_MM, s.w * PX_PER_MM, s.h * PX_PER_MM)
            brush = QBrush(QColor(s.fill_color)) if s.fill_color else Qt.BrushStyle.NoBrush
            pen = QPen(QColor(s.stroke_color), s.stroke_width_mm * PX_PER_MM) if (s.stroke_color and s.stroke_width_mm > 0) else Qt.PenStyle.NoPen
            painter.setBrush(brush)
            painter.setPen(pen)
            rad = s.corner_radius_mm * PX_PER_MM
            painter.drawRoundedRect(r, rad, rad)

        elif s.kind == "ellipse":
            r = QRectF(s.x * PX_PER_MM, s.y * PX_PER_MM, s.w * PX_PER_MM, s.h * PX_PER_MM)
            brush = QBrush(QColor(s.fill_color)) if s.fill_color else Qt.BrushStyle.NoBrush
            pen = QPen(QColor(s.stroke_color), s.stroke_width_mm * PX_PER_MM) if (s.stroke_color and s.stroke_width_mm > 0) else Qt.PenStyle.NoPen
            painter.setBrush(brush)
            painter.setPen(pen)
            painter.drawEllipse(r)

        elif s.kind == "line":
            col = QColor(s.stroke_color or s.fill_color or "#ffffff")
            pen = QPen(col, max(0.15, s.stroke_width_mm) * PX_PER_MM, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            if s.curved:
                lp = QPainterPath()
                lp.moveTo(self._mm_to_scene(s.x, s.y))
                lp.quadTo(self._mm_to_scene(s.cx, s.cy), self._mm_to_scene(s.x2, s.y2))
                painter.drawPath(lp)
            else:
                painter.drawLine(self._mm_to_scene(s.x, s.y), self._mm_to_scene(s.x2, s.y2))

        elif s.kind == "text":
            col = QColor(s.fill_color or "#ffffff")
            painter.setPen(col)
            font = QFont("Arial")
            font.setPixelSize(max(6, int(round(s.font_size_mm * PX_PER_MM))))
            font.setBold(s.bold)
            painter.setFont(font)
            bx, by, bw, bh = s.bounds_mm()
            painter.drawText(QRectF(bx * PX_PER_MM, by * PX_PER_MM, max(bw * PX_PER_MM, 20), max(bh * PX_PER_MM, 12)),
                             Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, s.text)

        elif s.kind == "image":
            pix = self._get_pixmap_for_shape(s)
            if pix is not None and not pix.isNull():
                painter.setOpacity(max(0.05, min(1.0, s.opacity)))
                cx = (s.x + s.w / 2.0) * PX_PER_MM
                cy = (s.y + s.h / 2.0) * PX_PER_MM
                painter.translate(cx, cy)
                if abs(s.rotation) > 1e-6:
                    painter.rotate(s.rotation)
                target = QRectF(-s.w * 0.5 * PX_PER_MM, -s.h * 0.5 * PX_PER_MM, s.w * PX_PER_MM, s.h * PX_PER_MM)
                painter.drawPixmap(target.toRect(), pix)

        painter.restore()

    def _get_pixmap_for_shape(self, s: PartShape) -> QPixmap | None:
        if not s.image_b64:
            return None
        key = f"{s.uid}:{len(s.image_b64)}"
        pix = self._pixmap_cache.get(key)
        if pix is None:
            raw = base64.b64decode(s.image_b64.encode("ascii"))
            pix = QPixmap()
            pix.loadFromData(raw)
            self._pixmap_cache[key] = pix
        return pix

    def _paint_pin(self, painter: QPainter, p: PartPin):
        pt = self._mm_to_scene(p.x_mm, p.y_mm)
        pad_col = QColor("#d7af4b")
        if p.pin_type == "power":
            pad_col = QColor("#e05353")
        elif p.pin_type == "ground":
            pad_col = QColor("#5090e0")

        painter.setPen(QPen(QColor("#6e561d"), 0.18 * PX_PER_MM))
        painter.setBrush(pad_col)
        painter.drawEllipse(pt, 0.88 * PX_PER_MM, 0.88 * PX_PER_MM)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#18191c"))
        painter.drawEllipse(pt, 0.38 * PX_PER_MM, 0.38 * PX_PER_MM)

        # Pin label
        painter.setPen(QColor("#f2f3f5"))
        painter.setFont(QFont("Arial", 8, QFont.Weight.Bold))
        painter.drawText(QPointF(pt.x() + 0.95 * PX_PER_MM, pt.y() + 3), p.name)

    # --- Mouse & Keyboard Events ---
    def wheelEvent(self, event: QWheelEvent):
        factor = 1.15 if event.angleDelta().y() > 0 else 1.0 / 1.15
        self.scale(factor, factor)
        self._update_dim_badges()

    def keyPressEvent(self, event: QKeyEvent):
        if event.key() == Qt.Key.Key_Space:
            self._space_down = True
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            event.accept()
            return
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.delete_selected()
            event.accept()
            return
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            if event.key() == Qt.Key.Key_Z:
                self.undo()
                event.accept()
                return
            if event.key() == Qt.Key.Key_Y:
                self.redo()
                event.accept()
                return
            if event.key() == Qt.Key.Key_D:
                self.duplicate_selected()
                event.accept()
                return
        if self.current_tool == "pin" and self._hover_pin_mm is not None:
            # Refresh modifier snap preview when Shift/Ctrl pressed
            vp = self.mapFromGlobal(QCursor.pos())
            mm = self._scene_to_mm(self.mapToScene(vp))
            self._hover_pin_mm = self._snap_pin_mm(mm.x(), mm.y(), event.modifiers())
            self.viewport().update()
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event: QKeyEvent):
        if event.key() == Qt.Key.Key_Space:
            self._space_down = False
            self.set_tool(self.current_tool)
            event.accept()
            return
        if self.current_tool == "pin" and self._hover_pin_mm is not None:
            vp = self.mapFromGlobal(QCursor.pos())
            mm = self._scene_to_mm(self.mapToScene(vp))
            self._hover_pin_mm = self._snap_pin_mm(mm.x(), mm.y(), event.modifiers())
            self.viewport().update()
        super().keyReleaseEvent(event)

    def mousePressEvent(self, event: QMouseEvent):
        if event.button() == Qt.MouseButton.MiddleButton or (
            event.button() == Qt.MouseButton.LeftButton and self._space_down
        ):
            self._is_panning = True
            self._pan_start = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return

        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return

        scene_pt = self.mapToScene(event.position().toPoint())
        pt_mm = self._scene_to_mm(scene_pt)

        if self.current_tool == "select":
            handle = self._hit_resize_handle(event.position())
            if handle and isinstance(self.selected_item, PartShape):
                self._drag_mode = "rotate" if handle == "rot" else "resize"
                self._resize_handle = handle
                self._drag_start_mm = pt_mm
                self._orig_shape_snapshot = self.selected_item.to_dict()
                event.accept()
                return

            hit = self._find_item_at_mm(pt_mm)
            if hit is not None:
                layer, item = hit
                self.active_layer_uid = layer.uid
                self.selected_item = item
                self._drag_mode = "move"
                self._drag_start_mm = pt_mm
                if isinstance(item, PartShape):
                    self._orig_shape_snapshot = item.to_dict()
                elif isinstance(item, PartPin):
                    self._orig_pin_pos = (item.x_mm, item.y_mm)
                self.selection_changed.emit(item)
            else:
                self.selected_item = None
                self._drag_mode = ""
                self.selection_changed.emit(None)
            self.viewport().update()
            event.accept()
            return

        layer = self.get_active_layer()
        if layer is None or layer.locked or not layer.visible:
            return

        if self.current_tool == "fill":
            hit = self._find_item_at_mm(pt_mm)
            if hit is not None and isinstance(hit[1], PartShape):
                s = hit[1]
                s.fill_color = "" if self.no_fill else self.fill_color
                self.selected_item = s
                self.push_undo()
                self.selection_changed.emit(s)
                self.document_changed.emit()
                self.viewport().update()
            event.accept()
            return

        if self.current_tool == "pin":
            px_mm, py_mm, snap_lbl = self._snap_pin_mm(pt_mm.x(), pt_mm.y(), event.modifiers())
            snap_mode = "free" if (event.modifiers() & Qt.KeyboardModifier.ShiftModifier) else (
                "half" if (event.modifiers() & Qt.KeyboardModifier.ControlModifier) else "grid"
            )
            pin = PartPin(
                name=self._next_pin_name(),
                x_mm=px_mm,
                y_mm=py_mm,
                pin_type=self.pin_type,
                snap_mode=snap_mode,
            )
            layer.pins.append(pin)
            self.selected_item = pin
            self.push_undo()
            self.selection_changed.emit(pin)
            self.document_changed.emit()
            self.viewport().update()
            event.accept()
            return

        if self.current_tool == "text":
            txt, ok = QInputDialog.getText(self, "Add Text", "Surface text:", text="Label")
            if ok and txt.strip():
                s = PartShape(
                    kind="text",
                    x=pt_mm.x(),
                    y=pt_mm.y(),
                    w=max(3.0, len(txt) * self.font_size_mm * 0.6),
                    h=self.font_size_mm * 1.3,
                    fill_color=self.stroke_color if self.no_fill else self.fill_color,
                    stroke_color="",
                    text=txt.strip(),
                    font_size_mm=self.font_size_mm,
                    bold=self.text_bold,
                )
                layer.shapes.append(s)
                self.selected_item = s
                self.push_undo()
                self.selection_changed.emit(s)
                self.document_changed.emit()
                self.set_tool("select")
                self.tool_changed.emit("select")
                self.viewport().update()
            event.accept()
            return

        if self.current_tool in ("rect", "ellipse", "line"):
            self._drag_mode = "draw"
            if self.current_tool == "line":
                sx, sy, _ = self._snap_pin_mm(pt_mm.x(), pt_mm.y(), event.modifiers())
                self._drag_start_mm = QPointF(sx, sy)
                if not (event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
                    self._snap_guides_x = [sx]
                    self._snap_guides_y = [sy]
                else:
                    self._snap_guides_x = []
                    self._snap_guides_y = []
            else:
                sx, sy = pt_mm.x(), pt_mm.y()
                self._drag_start_mm = pt_mm
            fill_val = "" if self.no_fill else self.fill_color
            self._drawing_shape = PartShape(
                kind=self.current_tool,
                x=sx,
                y=sy,
                w=0.2,
                h=0.2,
                x2=sx,
                y2=sy,
                fill_color=fill_val,
                stroke_color=self.stroke_color,
                stroke_width_mm=self.stroke_width_mm,
                corner_radius_mm=self.corner_radius_mm,
            )
            self.viewport().update()
            event.accept()

    def mouseMoveEvent(self, event: QMouseEvent):
        if self._is_panning:
            delta = event.position() - self._pan_start
            self._pan_start = event.position()
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - int(delta.x()))
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - int(delta.y()))
            self._update_dim_badges()
            event.accept()
            return

        scene_pt = self.mapToScene(event.position().toPoint())
        pt_mm = self._scene_to_mm(scene_pt)
        px_mm, py_mm, snap_lbl = self._snap_pin_mm(pt_mm.x(), pt_mm.y(), event.modifiers())
        self.cursor_moved.emit(pt_mm.x(), pt_mm.y(), snap_lbl)

        if self.current_tool == "pin":
            self._hover_pin_mm = (px_mm, py_mm, snap_lbl)
            self.live_dim_changed.emit(f"Pin @ {px_mm:.2f} mm / {mm_to_in(px_mm):.2f} in, {py_mm:.2f} mm / {mm_to_in(py_mm):.2f} in [{snap_lbl}]")
            self.viewport().update()

        if self._drag_mode == "draw" and self._drawing_shape is not None:
            if self._drawing_shape.kind == "line":
                ex, ey, _ = self._snap_pin_mm(pt_mm.x(), pt_mm.y(), event.modifiers())
                self._drawing_shape.x2 = ex
                self._drawing_shape.y2 = ey
                if not (event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
                    self._snap_guides_x = [ex]
                    self._snap_guides_y = [ey]
                else:
                    self._snap_guides_x = []
                    self._snap_guides_y = []
                dx = ex - self._drawing_shape.x
                dy = ey - self._drawing_shape.y
                length = math.hypot(dx, dy)
                self.live_dim_changed.emit(f"Line: {format_dim_pair(length)}  (ΔX: {format_dim_pair(abs(dx))}, ΔY: {format_dim_pair(abs(dy))})")
            else:
                dx = pt_mm.x() - self._drag_start_mm.x()
                dy = pt_mm.y() - self._drag_start_mm.y()
                if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                    side = max(abs(dx), abs(dy))
                    dx = side if dx >= 0 else -side
                    dy = side if dy >= 0 else -side
                self._drawing_shape.x = min(self._drag_start_mm.x(), self._drag_start_mm.x() + dx)
                self._drawing_shape.y = min(self._drag_start_mm.y(), self._drag_start_mm.y() + dy)
                self._drawing_shape.w = max(0.2, abs(dx))
                self._drawing_shape.h = max(0.2, abs(dy))
                self.live_dim_changed.emit(f"W: {format_dim_pair(self._drawing_shape.w)}   |   H: {format_dim_pair(self._drawing_shape.h)}")
            self.viewport().update()
            event.accept()
            return

        if self._drag_mode == "move" and self.selected_item is not None:
            dx = pt_mm.x() - self._drag_start_mm.x()
            dy = pt_mm.y() - self._drag_start_mm.y()
            if isinstance(self.selected_item, PartShape) and self._orig_shape_snapshot:
                orig = self._orig_shape_snapshot
                if self.selected_item.kind == "image":
                    self._snap_guides_x = []
                    self._snap_guides_y = []
                    self.selected_item.x = orig["x"] + dx
                    self.selected_item.y = orig["y"] + dy
                else:
                    sdx, sdy, gx, gy = self._snap_shape_move(orig, dx, dy, event.modifiers())
                    self._snap_guides_x = gx
                    self._snap_guides_y = gy
                    self.selected_item.x = orig["x"] + sdx
                    self.selected_item.y = orig["y"] + sdy
                    self.selected_item.x2 = orig["x2"] + sdx
                    self.selected_item.y2 = orig["y2"] + sdy
                    self.selected_item.cx = orig.get("cx", 0.0) + sdx
                    self.selected_item.cy = orig.get("cy", 0.0) + sdy
            elif isinstance(self.selected_item, PartPin) and self._orig_pin_pos:
                self._snap_guides_x = []
                self._snap_guides_y = []
                nx, ny, _ = self._snap_pin_mm(self._orig_pin_pos[0] + dx, self._orig_pin_pos[1] + dy, event.modifiers())
                self.selected_item.x_mm = nx
                self.selected_item.y_mm = ny
            self.selection_changed.emit(self.selected_item)
            self.viewport().update()
            event.accept()
            return

        if self._drag_mode == "rotate" and isinstance(self.selected_item, PartShape):
            s = self.selected_item
            bx, by, bw, bh = s.bounds_mm()
            cx, cy = bx + bw / 2.0, by + bh / 2.0
            angle = math.degrees(math.atan2(pt_mm.y() - cy, pt_mm.x() - cx)) + 90.0
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                angle = round(angle / 15.0) * 15.0
            s.rotation = ((angle + 180.0) % 360.0) - 180.0
            self.live_dim_changed.emit(f"Rotation: {s.rotation:.1f}°")
            self.selection_changed.emit(s)
            self.viewport().update()
            event.accept()
            return

        if self._drag_mode == "resize" and isinstance(self.selected_item, PartShape) and self._orig_shape_snapshot:
            orig = self._orig_shape_snapshot
            s = self.selected_item
            dx = pt_mm.x() - self._drag_start_mm.x()
            dy = pt_mm.y() - self._drag_start_mm.y()
            h = self._resize_handle
            if s.kind == "line":
                if h == "p1":
                    nx, ny, _ = self._snap_pin_mm(orig["x"] + dx, orig["y"] + dy, event.modifiers())
                    s.x = nx
                    s.y = ny
                elif h == "p2":
                    nx, ny, _ = self._snap_pin_mm(orig["x2"] + dx, orig["y2"] + dy, event.modifiers())
                    s.x2 = nx
                    s.y2 = ny
                elif h == "cp":
                    nx, ny, _ = self._snap_pin_mm(orig.get("cx", (s.x + s.x2) / 2.0) + dx, orig.get("cy", (s.y + s.y2) / 2.0) + dy, event.modifiers())
                    s.cx = nx
                    s.cy = ny
                else:
                    nx, ny = s.x, s.y
                if not (event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
                    self._snap_guides_x = [nx]
                    self._snap_guides_y = [ny]
                else:
                    self._snap_guides_x = []
                    self._snap_guides_y = []
                ldx = abs(s.x2 - s.x)
                ldy = abs(s.y2 - s.y)
                self.live_dim_changed.emit(f"Line: {format_dim_pair(math.hypot(ldx, ldy))}  (ΔX: {format_dim_pair(ldx)}, ΔY: {format_dim_pair(ldy)})")
            else:
                ox, oy, ow, oh = orig["x"], orig["y"], orig["w"], orig["h"]
                nx, ny, nw, nh = ox, oy, ow, oh
                free = (s.kind == "image") or bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
                step = (MM_PER_HOLE / 2.0) if (event.modifiers() & Qt.KeyboardModifier.ControlModifier) else MM_PER_HOLE
                gx: list[float] = []
                gy: list[float] = []

                if "l" in h:
                    raw_l = ox + dx
                    target_l = raw_l if free else round(raw_l / step) * step
                    nx = min(ox + ow - 0.3, target_l)
                    nw = max(0.3, ox + ow - nx)
                    if not free and abs(nx - target_l) < 1e-4:
                        gx.append(nx)
                if "r" in h:
                    raw_r = ox + ow + dx
                    target_r = raw_r if free else round(raw_r / step) * step
                    nw = max(0.3, target_r - nx)
                    if not free and abs((nx + nw) - target_r) < 1e-4:
                        gx.append(nx + nw)
                if "t" in h:
                    raw_t = oy + dy
                    target_t = raw_t if free else round(raw_t / step) * step
                    ny = min(oy + oh - 0.3, target_t)
                    nh = max(0.3, oy + oh - ny)
                    if not free and abs(ny - target_t) < 1e-4:
                        gy.append(ny)
                if "b" in h:
                    raw_b = oy + oh + dy
                    target_b = raw_b if free else round(raw_b / step) * step
                    nh = max(0.3, target_b - ny)
                    if not free and abs((ny + nh) - target_b) < 1e-4:
                        gy.append(ny + nh)

                self._snap_guides_x = gx
                self._snap_guides_y = gy
                s.x, s.y, s.w, s.h = nx, ny, nw, nh
                self.live_dim_changed.emit(f"W: {format_dim_pair(s.w)}   |   H: {format_dim_pair(s.h)}")
            self.selection_changed.emit(s)
            self.viewport().update()
            event.accept()
            return

        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent):
        if self._is_panning:
            self._is_panning = False
            self.set_tool(self.current_tool)
            event.accept()
            return

        if self._drag_mode == "draw" and self._drawing_shape is not None:
            s = self._drawing_shape
            self._drawing_shape = None
            layer = self.get_active_layer()
            bx, by, bw, bh = s.bounds_mm()
            if layer is not None and (bw >= 0.4 or bh >= 0.4):
                layer.shapes.append(s)
                self.selected_item = s
                self.push_undo()
                self.selection_changed.emit(s)
                self.document_changed.emit()
            self._drag_mode = ""
            self._snap_guides_x = []
            self._snap_guides_y = []
            if layer is not None and (bw >= 0.4 or bh >= 0.4):
                self.set_tool("select")
                self.tool_changed.emit("select")
            self.viewport().update()
            event.accept()
            return

        if self._drag_mode in ("move", "resize", "rotate"):
            self._drag_mode = ""
            self._orig_shape_snapshot = None
            self._orig_pin_pos = None
            self._snap_guides_x = []
            self._snap_guides_y = []
            self.push_undo()
            self.document_changed.emit()
            self.viewport().update()
            event.accept()
            return

        super().mouseReleaseEvent(event)

    # --- Drag & Drop Reference Image (Local files + Browser images/URLs/data URIs) ---
    _IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".gif"}

    def _extract_image_path(self, mime) -> str | None:
        if mime.hasUrls():
            for url in mime.urls():
                if url.isLocalFile():
                    p = url.toLocalFile()
                    if os.path.splitext(p)[1].lower() in self._IMAGE_EXTS and os.path.isfile(p):
                        return p
        return None

    def _extract_image_urls(self, mime) -> list[str]:
        urls: list[str] = []
        if mime.hasUrls():
            for url in mime.urls():
                if not url.isLocalFile():
                    s = url.toString()
                    if s.startswith(("http://", "https://", "data:image/")):
                        urls.append(s)
        if mime.hasHtml():
            for m in re.finditer(r'<img[^>]+src=["\']([^"\']+)["\']', mime.html(), re.IGNORECASE):
                src = m.group(1).strip()
                if src.startswith(("http://", "https://", "data:image/")) and src not in urls:
                    urls.append(src)
        if mime.hasText():
            txt = mime.text().strip()
            if txt.startswith(("http://", "https://", "data:image/")) and txt not in urls:
                urls.append(txt)
        return urls

    def _can_accept_image_drop(self, mime) -> bool:
        if self._extract_image_path(mime):
            return True
        if mime.hasImage():
            return True
        if self._extract_image_urls(mime):
            return True
        return False

    def _load_pixmap_from_mime(self, mime) -> QPixmap | None:
        local_path = self._extract_image_path(mime)
        if local_path:
            pix = QPixmap(local_path)
            if not pix.isNull():
                return pix

        if mime.hasImage():
            img_data = mime.imageData()
            if isinstance(img_data, QPixmap) and not img_data.isNull():
                return img_data
            if isinstance(img_data, QImage) and not img_data.isNull():
                return QPixmap.fromImage(img_data)

        for src in self._extract_image_urls(mime):
            if src.startswith("data:image/"):
                if "," in src:
                    try:
                        raw = base64.b64decode(src.split(",", 1)[1])
                        pix = QPixmap()
                        if pix.loadFromData(raw) and not pix.isNull():
                            return pix
                    except Exception:
                        pass
            elif src.startswith(("http://", "https://")):
                try:
                    req = urllib.request.Request(
                        src,
                        headers={"User-Agent": "Mozilla/5.0 PerfBoardMaker-PartMaker"},
                    )
                    with urllib.request.urlopen(req, timeout=8) as resp:
                        raw = resp.read()
                    pix = QPixmap()
                    if pix.loadFromData(raw) and not pix.isNull():
                        return pix
                except Exception:
                    continue
        return None

    def dragEnterEvent(self, event: QDragEnterEvent):
        if self._can_accept_image_drop(event.mimeData()):
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event: QDragMoveEvent):
        if self._can_accept_image_drop(event.mimeData()):
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event: QDropEvent):
        pix = self._load_pixmap_from_mime(event.mimeData())
        if pix is not None and not pix.isNull():
            scene_pt = self.mapToScene(event.position().toPoint())
            pt_mm = self._scene_to_mm(scene_pt)
            self.add_reference_image_pixmap(pix, drop_pos_mm=pt_mm)
            event.acceptProposedAction()
        else:
            super().dropEvent(event)

    def add_reference_image(self, filepath: str, drop_pos_mm: QPointF | None = None) -> PartShape | None:
        pix = QPixmap(filepath)
        if pix.isNull():
            return None
        return self.add_reference_image_pixmap(pix, drop_pos_mm=drop_pos_mm)

    def add_reference_image_pixmap(self, pix: QPixmap, drop_pos_mm: QPointF | None = None) -> PartShape | None:
        if pix.isNull():
            return None
        buf = QBuffer()
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        pix.save(buf, "PNG")
        b64 = base64.b64encode(bytes(buf.data())).decode("ascii")
        buf.close()

        aspect = pix.height() / max(1, pix.width())
        init_w_mm = 20.0
        init_h_mm = max(2.0, init_w_mm * aspect)
        cx = drop_pos_mm.x() if drop_pos_mm is not None else 0.0
        cy = drop_pos_mm.y() if drop_pos_mm is not None else 0.0

        layer = self.get_active_layer()
        if layer is None or layer.locked or not layer.visible:
            layer = next((l for l in self.doc.layers if l.visible and not l.locked), None)
        if layer is None:
            return None

        self.active_layer_uid = layer.uid
        img_shape = PartShape(
            kind="image",
            x=cx - init_w_mm / 2.0,
            y=cy - init_h_mm / 2.0,
            w=init_w_mm,
            h=init_h_mm,
            opacity=0.55,
            rotation=0.0,
            image_b64=b64,
        )
        layer.shapes.append(img_shape)
        self.selected_item = img_shape
        self.push_undo()
        self.set_tool("select")
        self.tool_changed.emit("select")
        self.selection_changed.emit(img_shape)
        self.document_changed.emit()
        self.viewport().update()
        return img_shape

    def delete_selected(self):
        if self.selected_item is None:
            return
        for layer in self.doc.layers:
            if layer.locked:
                continue
            if isinstance(self.selected_item, PartShape) and self.selected_item in layer.shapes:
                layer.shapes.remove(self.selected_item)
                self.selected_item = None
                self.push_undo()
                self.selection_changed.emit(None)
                self.document_changed.emit()
                self.viewport().update()
                return
            if isinstance(self.selected_item, PartPin) and self.selected_item in layer.pins:
                layer.pins.remove(self.selected_item)
                self.selected_item = None
                self.push_undo()
                self.selection_changed.emit(None)
                self.document_changed.emit()
                self.viewport().update()
                return

    def duplicate_selected(self):
        if self.selected_item is None:
            return
        layer = self.get_active_layer()
        if layer is None or layer.locked:
            return
        if isinstance(self.selected_item, PartShape):
            d = self.selected_item.to_dict()
            d.pop("uid", None)
            dup = PartShape.from_dict(d)
            dup.x += MM_PER_HOLE
            dup.y += MM_PER_HOLE
            dup.x2 += MM_PER_HOLE
            dup.y2 += MM_PER_HOLE
            layer.shapes.append(dup)
            self.selected_item = dup
            self.push_undo()
            self.selection_changed.emit(dup)
            self.document_changed.emit()
            self.viewport().update()
        elif isinstance(self.selected_item, PartPin):
            dup = PartPin(
                name=self._next_pin_name(),
                x_mm=self.selected_item.x_mm + MM_PER_HOLE,
                y_mm=self.selected_item.y_mm,
                pin_type=self.selected_item.pin_type,
                snap_mode=self.selected_item.snap_mode,
            )
            layer.pins.append(dup)
            self.selected_item = dup
            self.push_undo()
            self.selection_changed.emit(dup)
            self.document_changed.emit()
            self.viewport().update()
