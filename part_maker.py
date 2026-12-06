"""
Standalone entry point for PerfBoardMaker Part Maker.
Run with: python part_maker.py
"""
import sys
from PyQt6.QtWidgets import QApplication
from app.part_maker.part_maker_window import PartMakerWindow


def main():
    app = QApplication(sys.argv)
    win = PartMakerWindow()
    win.showMaximized()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
