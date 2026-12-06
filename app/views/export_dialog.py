"""
Dialog for configuring image export settings (resolution/scale, format, quality, background).
"""
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QFormLayout, QLabel,
    QComboBox, QSpinBox, QCheckBox, QSlider, QPushButton,
    QDialogButtonBox, QGroupBox,
)
from PyQt6.QtCore import Qt


class ExportImageDialog(QDialog):
    """Lets the user configure size, format, quality, and background before exporting."""

    def __init__(self, base_width: float, base_height: float, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Export Board Image")
        self.setMinimumWidth(380)

        self._base_w = max(1, int(round(base_width)))
        self._base_h = max(1, int(round(base_height)))
        self._aspect = self._base_w / max(1, self._base_h)
        self._updating_dims = False

        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        # --- Size / Resolution ---
        size_group = QGroupBox("Size & Resolution")
        size_form = QFormLayout(size_group)

        self.combo_scale = QComboBox()
        self.combo_scale.addItems([
            "1x (Native)",
            "2x (High Res)",
            "3x (Very High)",
            "4x (Ultra)",
            "Custom",
        ])
        self.combo_scale.setCurrentIndex(1)  # Default 2x for crisp exports
        size_form.addRow("Scale:", self.combo_scale)

        dims_row = QHBoxLayout()
        self.spin_width = QSpinBox()
        self.spin_width.setRange(64, 16384)
        self.spin_width.setSuffix(" px")

        self.spin_height = QSpinBox()
        self.spin_height.setRange(64, 16384)
        self.spin_height.setSuffix(" px")

        dims_row.addWidget(self.spin_width)
        dims_row.addWidget(QLabel("×"))
        dims_row.addWidget(self.spin_height)
        size_form.addRow("Dimensions:", dims_row)

        self.chk_aspect = QCheckBox("Lock aspect ratio")
        self.chk_aspect.setChecked(True)
        size_form.addRow("", self.chk_aspect)

        layout.addWidget(size_group)

        # --- Format & Quality ---
        fmt_group = QGroupBox("Format & Quality")
        fmt_form = QFormLayout(fmt_group)

        self.combo_format = QComboBox()
        self.combo_format.addItems(["PNG", "JPEG", "WebP"])
        fmt_form.addRow("Format:", self.combo_format)

        qual_row = QHBoxLayout()
        self.slider_quality = QSlider(Qt.Orientation.Horizontal)
        self.slider_quality.setRange(1, 100)
        self.slider_quality.setValue(95)

        self.spin_quality = QSpinBox()
        self.spin_quality.setRange(1, 100)
        self.spin_quality.setValue(95)
        self.spin_quality.setSuffix("%")

        qual_row.addWidget(self.slider_quality, 1)
        qual_row.addWidget(self.spin_quality)
        fmt_form.addRow("Quality:", qual_row)

        self.lbl_quality_note = QLabel("PNG is lossless.")
        self.lbl_quality_note.setStyleSheet("color: #9aa0a6; font-size: 11px;")
        fmt_form.addRow("", self.lbl_quality_note)

        self.combo_bg = QComboBox()
        self.combo_bg.addItems(["Dark (#18191C)", "White (#FFFFFF)", "Transparent"])
        fmt_form.addRow("Background:", self.combo_bg)

        layout.addWidget(fmt_group)

        # --- Export Settings (Views & Render Options) ---
        view_group = QGroupBox("Export Settings")
        view_layout = QVBoxLayout(view_group)
        view_layout.setSpacing(8)

        # 3-Option Cycling Toggle Switch
        self._view_modes = [
            ("both", "Export Front & Back Views"),
            ("front", "Export Front View"),
            ("back", "Export Back View"),
        ]
        self._view_mode_idx = 0

        self.btn_view_cycle = QPushButton()
        self.btn_view_cycle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_view_cycle.setToolTip("Click to cycle between Front & Back, Front Only, and Back Only")
        self.btn_view_cycle.setStyleSheet("""
            QPushButton {
                background-color: #2b2d31;
                color: #f2f3f5;
                border: 1px solid #5865f2;
                border-radius: 6px;
                padding: 8px 12px;
                font-weight: bold;
                text-align: left;
            }
            QPushButton:hover {
                background-color: #35373c;
                border-color: #7983f5;
            }
        """)
        self.btn_view_cycle.clicked.connect(self._cycle_view_mode)
        view_layout.addWidget(self.btn_view_cycle)

        # Front View & Back View option groups side-by-side
        sides_row = QHBoxLayout()
        sides_row.setSpacing(10)

        self.front_group = QGroupBox("Front View")
        front_layout = QVBoxLayout(self.front_group)
        self.chk_front_board_trans = QCheckBox("Perfboard Transparent")
        self.chk_front_comp_trans = QCheckBox("Components Transparent")
        self.chk_front_blue_solder = QCheckBox("Blue Solder")
        self.chk_front_blue_solder.setToolTip("Renders solder traces in blue ghost style on the front view.")
        front_layout.addWidget(self.chk_front_board_trans)
        front_layout.addWidget(self.chk_front_comp_trans)
        front_layout.addWidget(self.chk_front_blue_solder)
        front_layout.addStretch()

        self.back_group = QGroupBox("Back View")
        back_layout = QVBoxLayout(self.back_group)
        self.chk_back_board_trans = QCheckBox("Perfboard Transparent")
        self.chk_back_comp_trans = QCheckBox("Components Transparent")
        back_layout.addWidget(self.chk_back_board_trans)
        back_layout.addWidget(self.chk_back_comp_trans)
        back_layout.addStretch()

        sides_row.addWidget(self.front_group, 1)
        sides_row.addWidget(self.back_group, 1)
        view_layout.addLayout(sides_row)

        layout.addWidget(view_group)

        # --- Buttons ---
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Export...")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        # Signals
        self.combo_scale.currentIndexChanged.connect(self._on_scale_changed)
        self.spin_width.valueChanged.connect(self._on_width_changed)
        self.spin_height.valueChanged.connect(self._on_height_changed)
        self.combo_format.currentIndexChanged.connect(self._on_format_changed)
        self.slider_quality.valueChanged.connect(self.spin_quality.setValue)
        self.spin_quality.valueChanged.connect(self.slider_quality.setValue)

        self._apply_scale_preset(1)
        self._on_format_changed()
        self._update_view_mode_ui()

    def _cycle_view_mode(self):
        self._view_mode_idx = (self._view_mode_idx + 1) % len(self._view_modes)
        self._update_view_mode_ui()

    def _update_view_mode_ui(self):
        mode_key, label = self._view_modes[self._view_mode_idx]
        dots = "  ".join("●" if i == self._view_mode_idx else "○" for i in range(len(self._view_modes)))
        self.btn_view_cycle.setText(f"[{dots}]   {label}   (Click to switch)")
        self.front_group.setEnabled(mode_key in ("both", "front"))
        self.back_group.setEnabled(mode_key in ("both", "back"))

    def _apply_scale_preset(self, index: int):
        factors = {0: 1, 1: 2, 2: 3, 3: 4}
        if index not in factors:
            return
        factor = factors[index]
        self._updating_dims = True
        try:
            self.spin_width.setValue(min(16384, self._base_w * factor))
            self.spin_height.setValue(min(16384, self._base_h * factor))
        finally:
            self._updating_dims = False

    def _on_scale_changed(self, index: int):
        self._apply_scale_preset(index)

    def _on_width_changed(self, value: int):
        if self._updating_dims:
            return
        self._updating_dims = True
        try:
            if self.chk_aspect.isChecked():
                self.spin_height.setValue(max(64, min(16384, int(round(value / self._aspect)))))
            self.combo_scale.setCurrentIndex(4)  # Custom
        finally:
            self._updating_dims = False

    def _on_height_changed(self, value: int):
        if self._updating_dims:
            return
        self._updating_dims = True
        try:
            if self.chk_aspect.isChecked():
                self.spin_width.setValue(max(64, min(16384, int(round(value * self._aspect)))))
            self.combo_scale.setCurrentIndex(4)  # Custom
        finally:
            self._updating_dims = False

    def _on_format_changed(self):
        fmt = self.combo_format.currentText()
        is_png = (fmt == "PNG")
        self.slider_quality.setEnabled(not is_png)
        self.spin_quality.setEnabled(not is_png)
        if is_png:
            self.lbl_quality_note.setText("PNG is lossless.")
        else:
            self.lbl_quality_note.setText(f"{fmt} compression quality (higher = sharper, larger file).")

        # JPEG does not support alpha transparency
        trans_idx = self.combo_bg.findText("Transparent")
        if trans_idx >= 0:
            model_item = self.combo_bg.model().item(trans_idx)
            if fmt == "JPEG":
                model_item.setEnabled(False)
                if self.combo_bg.currentIndex() == trans_idx:
                    self.combo_bg.setCurrentIndex(0)
            else:
                model_item.setEnabled(True)

    def get_settings(self) -> dict:
        """Returns the chosen export settings dictionary."""
        bg_idx = self.combo_bg.currentIndex()
        bg_mode = ("dark", "white", "transparent")[bg_idx]
        view_mode = self._view_modes[self._view_mode_idx][0]
        return {
            "width": self.spin_width.value(),
            "height": self.spin_height.value(),
            "format": self.combo_format.currentText(),
            "quality": self.spin_quality.value(),
            "background": bg_mode,
            "view_mode": view_mode,
            "front_perfboard_transparent": self.chk_front_board_trans.isChecked(),
            "front_components_transparent": self.chk_front_comp_trans.isChecked(),
            "front_blue_solder": self.chk_front_blue_solder.isChecked(),
            "back_perfboard_transparent": self.chk_back_board_trans.isChecked(),
            "back_components_transparent": self.chk_back_comp_trans.isChecked(),
        }
