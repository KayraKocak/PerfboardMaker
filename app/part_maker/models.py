"""
Data models, unit conversions, and SVG/JSON serialization for the Part Maker editor.
All coordinates and dimensions are stored in millimeters (mm) for CAD precision.
"""
from __future__ import annotations

import html
import json
import math
import re
import uuid
from dataclasses import dataclass, field
from typing import Any

from PyQt6.QtCore import Qt, QPointF, QRectF
from PyQt6.QtGui import QPainterPath, QPainterPathStroker, QTransform

MM_PER_HOLE = 2.54
MM_PER_INCH = 25.4


def mm_to_in(mm: float) -> float:
    return mm / MM_PER_INCH


def in_to_mm(inches: float) -> float:
    return inches * MM_PER_INCH


def format_dim_pair(mm: float) -> str:
    return f"{mm:.2f} mm / {mm_to_in(mm):.2f} in"


@dataclass
class PartShape:
    """A vector shape or text element on a layer, stored in millimeters."""
    uid: str = field(default_factory=lambda: uuid.uuid4().hex[:10])
    kind: str = "rect"  # "rect", "ellipse", "line", "text", "image"
    x: float = 0.0
    y: float = 0.0
    w: float = 5.08
    h: float = 5.08
    x2: float = 5.08  # used for "line"
    y2: float = 0.0   # used for "line"
    fill_color: str = "#1e7a3c"  # hex or "" for no fill
    stroke_color: str = "#0f3d1e"
    stroke_width_mm: float = 0.25
    corner_radius_mm: float = 0.3
    text: str = "Label"
    font_size_mm: float = 1.8
    bold: bool = True
    rotation: float = 0.0
    opacity: float = 0.55
    image_b64: str = ""
    is_cutter: bool = False
    curved: bool = False
    cx: float = 0.0
    cy: float = 0.0

    def to_painter_path_mm(self, offset_x: float = 0.0, offset_y: float = 0.0) -> QPainterPath:
        """Builds a QPainterPath for this shape in mm (shifted by offset_x, offset_y)."""
        path = QPainterPath()
        if self.kind == "rect":
            r = QRectF(self.x + offset_x, self.y + offset_y, max(0.1, self.w), max(0.1, self.h))
            rx = max(0.0, min(self.corner_radius_mm, self.w / 2.0, self.h / 2.0))
            if rx > 0.0:
                path.addRoundedRect(r, rx, rx)
            else:
                path.addRect(r)
        elif self.kind == "ellipse":
            r = QRectF(self.x + offset_x, self.y + offset_y, max(0.1, self.w), max(0.1, self.h))
            path.addEllipse(r)
        elif self.kind == "line":
            lp = QPainterPath()
            lp.moveTo(QPointF(self.x + offset_x, self.y + offset_y))
            if self.curved:
                lp.quadTo(
                    QPointF(self.cx + offset_x, self.cy + offset_y),
                    QPointF(self.x2 + offset_x, self.y2 + offset_y),
                )
            else:
                lp.lineTo(QPointF(self.x2 + offset_x, self.y2 + offset_y))
            stroker = QPainterPathStroker()
            stroker.setCapStyle(Qt.PenCapStyle.RoundCap)
            stroker.setWidth(max(0.15, self.stroke_width_mm))
            path = stroker.createStroke(lp)
        return path

    def bounds_mm(self) -> tuple[float, float, float, float]:
        """Returns (min_x, min_y, width, height) in mm."""
        if self.kind == "line":
            if self.curved:
                min_x = min(self.x, self.x2, self.cx)
                max_x = max(self.x, self.x2, self.cx)
                min_y = min(self.y, self.y2, self.cy)
                max_y = max(self.y, self.y2, self.cy)
                return (min_x, min_y, max_x - min_x, max_y - min_y)
            min_x = min(self.x, self.x2)
            min_y = min(self.y, self.y2)
            w = abs(self.x2 - self.x)
            h = abs(self.y2 - self.y)
            return (min_x, min_y, w, h)
        return (self.x, self.y, max(0.1, self.w), max(0.1, self.h))

    def to_dict(self) -> dict[str, Any]:
        return {
            "uid": self.uid,
            "kind": self.kind,
            "x": self.x,
            "y": self.y,
            "w": self.w,
            "h": self.h,
            "x2": self.x2,
            "y2": self.y2,
            "fill_color": self.fill_color,
            "stroke_color": self.stroke_color,
            "stroke_width_mm": self.stroke_width_mm,
            "corner_radius_mm": self.corner_radius_mm,
            "text": self.text,
            "font_size_mm": self.font_size_mm,
            "bold": self.bold,
            "rotation": self.rotation,
            "opacity": self.opacity,
            "image_b64": self.image_b64,
            "is_cutter": self.is_cutter,
            "curved": self.curved,
            "cx": self.cx,
            "cy": self.cy,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "PartShape":
        return cls(
            uid=str(d.get("uid") or uuid.uuid4().hex[:10]),
            kind=str(d.get("kind", "rect")),
            x=float(d.get("x", 0.0)),
            y=float(d.get("y", 0.0)),
            w=float(d.get("w", 5.08)),
            h=float(d.get("h", 5.08)),
            x2=float(d.get("x2", 5.08)),
            y2=float(d.get("y2", 0.0)),
            fill_color=str(d.get("fill_color", "#1e7a3c")),
            stroke_color=str(d.get("stroke_color", "#0f3d1e")),
            stroke_width_mm=float(d.get("stroke_width_mm", 0.25)),
            corner_radius_mm=float(d.get("corner_radius_mm", 0.3)),
            text=str(d.get("text", "Label")),
            font_size_mm=float(d.get("font_size_mm", 1.8)),
            bold=bool(d.get("bold", True)),
            rotation=float(d.get("rotation", 0.0)),
            opacity=float(d.get("opacity", 0.55)),
            image_b64=str(d.get("image_b64", "")),
            is_cutter=bool(d.get("is_cutter", False)),
            curved=bool(d.get("curved", False)),
            cx=float(d.get("cx", 0.0)),
            cy=float(d.get("cy", 0.0)),
        )


@dataclass
class PartPin:
    """An electrical pin placed on a layer, stored in millimeters."""
    uid: str = field(default_factory=lambda: uuid.uuid4().hex[:10])
    name: str = "P1"
    x_mm: float = 0.0
    y_mm: float = 0.0
    pin_type: str = "io"  # "io", "power", "ground"
    description: str = ""
    snap_mode: str = "grid"  # "grid", "half", "free"

    def to_dict(self) -> dict[str, Any]:
        return {
            "uid": self.uid,
            "name": self.name,
            "x_mm": self.x_mm,
            "y_mm": self.y_mm,
            "pin_type": self.pin_type,
            "description": self.description,
            "snap_mode": self.snap_mode,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "PartPin":
        return cls(
            uid=str(d.get("uid") or uuid.uuid4().hex[:10]),
            name=str(d.get("name", "P1")),
            x_mm=float(d.get("x_mm", 0.0)),
            y_mm=float(d.get("y_mm", 0.0)),
            pin_type=str(d.get("pin_type", "io")),
            description=str(d.get("description", "")),
            snap_mode=str(d.get("snap_mode", "grid")),
        )


@dataclass
class PartLayer:
    """A Photoshop-style layer containing shapes and/or pins."""
    uid: str = field(default_factory=lambda: uuid.uuid4().hex[:10])
    name: str = "Layer 1"
    visible: bool = True
    locked: bool = False
    shapes: list[PartShape] = field(default_factory=list)
    pins: list[PartPin] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "uid": self.uid,
            "name": self.name,
            "visible": self.visible,
            "locked": self.locked,
            "shapes": [s.to_dict() for s in self.shapes],
            "pins": [p.to_dict() for p in self.pins],
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "PartLayer":
        return cls(
            uid=str(d.get("uid") or uuid.uuid4().hex[:10]),
            name=str(d.get("name", "Layer")),
            visible=bool(d.get("visible", True)),
            locked=bool(d.get("locked", False)),
            shapes=[PartShape.from_dict(s) for s in d.get("shapes", [])],
            pins=[PartPin.from_dict(p) for p in d.get("pins", [])],
        )


@dataclass
class PartDocument:
    """Complete custom part document."""
    name: str = "Custom Part"
    default_label: str = "U1"
    category: str = "Custom Parts"
    description: str = "Custom part created with Part Maker."
    tags: list[str] = field(default_factory=lambda: ["custom"])
    layers: list[PartLayer] = field(default_factory=list)

    def __post_init__(self):
        if not self.layers:
            self.layers = [
                PartLayer(name="Pins"),
                PartLayer(name="Silkscreen & Text"),
                PartLayer(name="PCB & Body"),
            ]

    def all_pins(self) -> list[PartPin]:
        out: list[PartPin] = []
        # Bottom-to-top or top-to-bottom: preserve deterministic order
        for layer in reversed(self.layers):
            if layer.visible:
                out.extend(layer.pins)
        return out

    def all_pins_including_hidden(self) -> list[PartPin]:
        out: list[PartPin] = []
        for layer in reversed(self.layers):
            out.extend(layer.pins)
        return out

    def compute_bounds_mm(self) -> tuple[float, float, float, float]:
        """Computes tight bounding box (min_x, min_y, width, height) in mm across all visible items."""
        xs: list[float] = []
        ys: list[float] = []
        for layer in self.layers:
            if not layer.visible:
                continue
            for s in layer.shapes:
                if s.kind == "image":
                    continue
                sx, sy, sw, sh = s.bounds_mm()
                pad = max(s.stroke_width_mm * 0.5, 0.2)
                xs.extend([sx - pad, sx + sw + pad])
                ys.extend([sy - pad, sy + sh + pad])
            for p in layer.pins:
                r = 1.1
                xs.extend([p.x_mm - r, p.x_mm + r])
                ys.extend([p.y_mm - r, p.y_mm + r])
        if not xs or not ys:
            return (-5.08, -5.08, 10.16, 10.16)
        min_x, max_x = min(xs), max(xs)
        min_y, max_y = min(ys), max(ys)
        return (min_x, min_y, max(2.54, max_x - min_x), max(2.54, max_y - min_y))

    _BOOLEAN_SCALE = 100.0

    def cutter_union_path_mm(self, offset_x: float = 0.0, offset_y: float = 0.0) -> QPainterPath:
        """Returns the high-resolution boolean union of all visible cutter shapes in mm."""
        up = QTransform.fromScale(self._BOOLEAN_SCALE, self._BOOLEAN_SCALE)
        down = QTransform.fromScale(1.0 / self._BOOLEAN_SCALE, 1.0 / self._BOOLEAN_SCALE)
        union_hi = QPainterPath()
        for layer in self.layers:
            if not layer.visible:
                continue
            for s in layer.shapes:
                if s.is_cutter and s.kind in ("rect", "ellipse", "line"):
                    cp_hi = up.map(s.to_painter_path_mm(offset_x, offset_y))
                    union_hi = cp_hi if union_hi.isEmpty() else union_hi.united(cp_hi)
        return down.map(union_hi) if not union_hi.isEmpty() else union_hi

    @classmethod
    def subtract_paths_high_res(cls, shape_path: QPainterPath, cutter_path: QPainterPath) -> QPainterPath:
        """Performs boolean subtraction at 100x scale so curves retain high resolution."""
        up = QTransform.fromScale(cls._BOOLEAN_SCALE, cls._BOOLEAN_SCALE)
        down = QTransform.fromScale(1.0 / cls._BOOLEAN_SCALE, 1.0 / cls._BOOLEAN_SCALE)
        sub_hi = up.map(shape_path).subtracted(up.map(cutter_path))
        return down.map(sub_hi)

    @staticmethod
    def _painter_path_to_svg_d(path: QPainterPath) -> str:
        parts: list[str] = []
        n = path.elementCount()
        i = 0
        while i < n:
            el = path.elementAt(i)
            if el.type == QPainterPath.ElementType.MoveToElement:
                if parts:
                    parts.append("Z")
                parts.append(f"M {el.x:.4f} {el.y:.4f}")
                i += 1
            elif el.type == QPainterPath.ElementType.LineToElement:
                parts.append(f"L {el.x:.4f} {el.y:.4f}")
                i += 1
            elif el.type == QPainterPath.ElementType.CurveToElement:
                if i + 2 < n:
                    c1 = path.elementAt(i + 1)
                    c2 = path.elementAt(i + 2)
                    parts.append(f"C {el.x:.4f} {el.y:.4f} {c1.x:.4f} {c1.y:.4f} {c2.x:.4f} {c2.y:.4f}")
                    i += 3
                else:
                    i += 1
            else:
                i += 1
        if parts:
            parts.append("Z")
        return " ".join(parts)

    def to_svg_bytes(self) -> bytes:
        """Generates a clean SVG in mm units representing all visible layers."""
        min_x, min_y, width_mm, height_mm = self.compute_bounds_mm()
        cutter_union = self.cutter_union_path_mm(-min_x, -min_y)
        lines = [
            f'<svg xmlns="http://www.w3.org/2000/svg" '
            f'width="{width_mm:.4f}mm" height="{height_mm:.4f}mm" '
            f'viewBox="0 0 {width_mm:.4f} {height_mm:.4f}">'
        ]
        # Render bottom-most layer first (layers[0] is top in Photoshop UI, so iterate reversed)
        for layer in reversed(self.layers):
            if not layer.visible:
                continue
            lines.append(f'  <g id="{html.escape(layer.name)}">')
            for s in layer.shapes:
                if s.kind == "image" or s.is_cutter:
                    continue
                fill = html.escape(s.fill_color) if s.fill_color else "none"
                stroke = html.escape(s.stroke_color) if s.stroke_color and s.stroke_width_mm > 0 else "none"
                sw = max(0.0, s.stroke_width_mm)

                if not cutter_union.isEmpty() and s.kind in ("rect", "ellipse", "line"):
                    sp = s.to_painter_path_mm(-min_x, -min_y)
                    if sp.intersects(cutter_union):
                        sub = self.subtract_paths_high_res(sp, cutter_union)
                        if not sub.isEmpty():
                            d_str = self._painter_path_to_svg_d(sub)
                            if s.kind == "line":
                                l_fill = html.escape(s.stroke_color or s.fill_color or "#ffffff")
                                lines.append(f'    <path d="{d_str}" fill-rule="evenodd" fill="{l_fill}" stroke="none"/>')
                            else:
                                lines.append(f'    <path d="{d_str}" fill-rule="evenodd" fill="{fill}" stroke="{stroke}" stroke-width="{sw:.4f}"/>')
                        continue

                if s.kind == "rect":
                    rx = max(0.0, min(s.corner_radius_mm, s.w / 2.0, s.h / 2.0))
                    x = s.x - min_x
                    y = s.y - min_y
                    lines.append(
                        f'    <rect x="{x:.4f}" y="{y:.4f}" width="{s.w:.4f}" height="{s.h:.4f}" '
                        f'rx="{rx:.4f}" ry="{rx:.4f}" fill="{fill}" stroke="{stroke}" stroke-width="{sw:.4f}"/>'
                    )
                elif s.kind == "ellipse":
                    cx = (s.x + s.w / 2.0) - min_x
                    cy = (s.y + s.h / 2.0) - min_y
                    rx = max(0.05, s.w / 2.0)
                    ry = max(0.05, s.h / 2.0)
                    lines.append(
                        f'    <ellipse cx="{cx:.4f}" cy="{cy:.4f}" rx="{rx:.4f}" ry="{ry:.4f}" '
                        f'fill="{fill}" stroke="{stroke}" stroke-width="{sw:.4f}"/>'
                    )
                elif s.kind == "line":
                    x1 = s.x - min_x
                    y1 = s.y - min_y
                    x2 = s.x2 - min_x
                    y2 = s.y2 - min_y
                    l_stroke = html.escape(s.stroke_color or s.fill_color or "#ffffff")
                    if s.curved:
                        cx = s.cx - min_x
                        cy = s.cy - min_y
                        lines.append(
                            f'    <path d="M {x1:.4f} {y1:.4f} Q {cx:.4f} {cy:.4f} {x2:.4f} {y2:.4f}" '
                            f'fill="none" stroke="{l_stroke}" stroke-width="{max(0.15, sw):.4f}" stroke-linecap="round"/>'
                        )
                    else:
                        lines.append(
                            f'    <line x1="{x1:.4f}" y1="{y1:.4f}" x2="{x2:.4f}" y2="{y2:.4f}" '
                            f'stroke="{l_stroke}" stroke-width="{max(0.15, sw):.4f}" stroke-linecap="round"/>'
                        )
                elif s.kind == "text":
                    tx = s.x - min_x
                    ty = s.y - min_y + s.font_size_mm * 0.85
                    t_fill = html.escape(s.fill_color or "#ffffff")
                    weight = "bold" if s.bold else "normal"
                    lines.append(
                        f'    <text x="{tx:.4f}" y="{ty:.4f}" fill="{t_fill}" '
                        f'font-family="Arial, sans-serif" font-size="{s.font_size_mm:.4f}" '
                        f'font-weight="{weight}">{html.escape(s.text)}</text>'
                    )
            for p in layer.pins:
                px = p.x_mm - min_x
                py = p.y_mm - min_y
                pad_col = "#d7af4b"
                if p.pin_type == "power":
                    pad_col = "#e05353"
                elif p.pin_type == "ground":
                    pad_col = "#5090e0"
                lines.append(
                    f'    <circle cx="{px:.4f}" cy="{py:.4f}" r="0.88" fill="{pad_col}" '
                    f'stroke="#6e561d" stroke-width="0.18"/>'
                )
                lines.append(
                    f'    <circle cx="{px:.4f}" cy="{py:.4f}" r="0.38" fill="#18191c"/>'
                )
            lines.append("  </g>")
        lines.append("</svg>")
        return "\n".join(lines).encode("utf-8")

    def to_dict(self) -> dict[str, Any]:
        return {
            "format": "perfboardmaker_part_v1",
            "name": self.name,
            "default_label": self.default_label,
            "category": self.category,
            "description": self.description,
            "tags": list(self.tags),
            "layers": [l.to_dict() for l in self.layers],
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), indent=2, ensure_ascii=False)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "PartDocument":
        layers = [PartLayer.from_dict(l) for l in d.get("layers", [])]
        doc = cls(
            name=str(d.get("name", "Custom Part")),
            default_label=str(d.get("default_label", "U1")),
            category=str(d.get("category", "Custom Parts")),
            description=str(d.get("description", "")),
            tags=[str(t) for t in d.get("tags", ["custom"])],
            layers=layers,
        )
        return doc

    @classmethod
    def from_json(cls, raw: str) -> "PartDocument":
        return cls.from_dict(json.loads(raw))


def doc_to_component_def(doc: PartDocument):
    """Converts a PartDocument into a PerfBoardMaker FritzingComponentDef."""
    from app.components.fritzing_part import FritzingComponentDef
    from app.models.component_def import OffGridPinDef, PinDef

    min_x, min_y, width_mm, height_mm = doc.compute_bounds_mm()
    svg_bytes = doc.to_svg_bytes()

    all_pins = doc.all_pins_including_hidden()
    grid_pins: list[PinDef] = []
    off_grid_pins: list[OffGridPinDef] = []

    if all_pins:
        anchor_pin = next((p for p in all_pins if p.snap_mode == "grid"), all_pins[0])
        anchor_raw_x, anchor_raw_y = anchor_pin.x_mm, anchor_pin.y_mm
        for p in all_pins:
            dx_mm = p.x_mm - anchor_raw_x
            dy_mm = p.y_mm - anchor_raw_y
            gx_float = dx_mm / MM_PER_HOLE
            gy_float = dy_mm / MM_PER_HOLE
            gx_int = round(gx_float)
            gy_int = round(gy_float)
            if abs(gx_float - gx_int) <= 0.03 and abs(gy_float - gy_int) <= 0.03:
                grid_pins.append(PinDef(
                    name=p.name,
                    grid_x=int(gx_int),
                    grid_y=int(gy_int),
                    description=p.description,
                    pin_type=p.pin_type,
                ))
            else:
                off_grid_pins.append(OffGridPinDef(
                    name=p.name,
                    offset_x=float(gx_float),
                    offset_y=float(gy_float),
                    description=p.description,
                    pin_type=p.pin_type,
                ))
    else:
        anchor_raw_x = min_x + width_mm / 2.0
        anchor_raw_y = min_y + height_mm / 2.0

    slug = re.sub(r"[^a-z0-9]+", "_", doc.name.strip().lower()).strip("_") or "custom_part"
    type_id = f"custom_{slug}_{uuid.uuid4().hex[:6]}"

    return FritzingComponentDef(
        type_id=type_id,
        name=doc.name.strip() or "Custom Part",
        category=doc.category.strip() or "Custom Parts",
        default_label=doc.default_label.strip() or "U1",
        description=doc.description.strip() or "Custom part created with Part Maker.",
        pins=grid_pins,
        svg_bytes=svg_bytes,
        anchor_x_mm=anchor_raw_x - min_x,
        anchor_y_mm=anchor_raw_y - min_y,
        svg_width_mm=width_mm,
        svg_height_mm=height_mm,
        tags=list(doc.tags),
        source_info={"source_name": "Part Maker"},
        is_remote_preview=False,
        off_grid_pins=off_grid_pins,
    )


def import_pmpart_file(filepath: str):
    """Loads a .pmpart file, saves it to downloaded/custom library, registers it, and returns FritzingComponentDef."""
    from app.components.fritzing_part import save_downloaded_part
    from app.components.registry import REGISTRY

    with open(filepath, "r", encoding="utf-8") as f:
        doc = PartDocument.from_json(f.read())
    comp_def = doc_to_component_def(doc)
    save_downloaded_part(comp_def)
    REGISTRY.register(comp_def)
    return comp_def
