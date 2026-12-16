"""GUI entry point.

Builds the shared service objects, makes monet share PycroFlow's
Micro-Manager Core (so the embedded monet tab and PycroFlow imaging use one
connection in one process), and runs the Qt event loop.
"""

import sys

import PycroFlow


def _require_pyqt6():
    """Import PyQt6, or exit with an actionable message."""
    try:
        from PyQt6.QtWidgets import QApplication  # noqa: F401
    except ImportError:
        sys.stderr.write(
            "PyQt6 is required for the PycroFlow GUI but is not installed.\n"
            'Install it with:  pip install -e ".[gui]"\n'
        )
        raise SystemExit(2)


def _app_icon():
    """The PycroFlow window/taskbar icon (bundled as package data)."""
    from pathlib import Path

    from PyQt6.QtGui import QIcon

    return QIcon(str(Path(__file__).resolve().parent / "pycroflow.ico"))


def _make_splash():
    """A branded splash shown while the (slow) main window is built.

    Building the main window instantiates every tab and synchronously loads
    the default microscope setup, which can take several seconds on a real rig
    — long enough that an operator double-clicking the icon isn't sure the
    launch worked. The splash paints immediately (before that work starts) so
    there is instant feedback. Best-effort: any failure returns ``None`` and
    startup proceeds without it.
    """
    try:
        from PyQt6.QtCore import Qt
        from PyQt6.QtGui import QColor, QFont, QPainter, QPixmap
        from PyQt6.QtWidgets import QSplashScreen

        width, height = 480, 280
        pm = QPixmap(width, height)
        pm.fill(QColor("#17181c"))  # V0.8 charcoal base (matches the theme)
        painter = QPainter(pm)
        try:
            # Droplet logo, centred near the top.
            painter.drawPixmap(
                (width - 96) // 2, 44, _app_icon().pixmap(96, 96)
            )
            painter.setPen(QColor("#f9e2af"))  # gold accent
            title = QFont()
            title.setPointSize(26)
            title.setBold(True)
            painter.setFont(title)
            painter.drawText(
                0, 150, width, 40, Qt.AlignmentFlag.AlignHCenter, "PycroFlow"
            )
            painter.setPen(QColor("#9aa0ac"))
            sub = QFont()
            sub.setPointSize(10)
            painter.setFont(sub)
            version = getattr(PycroFlow, "__version__", "")
            painter.drawText(
                0,
                194,
                width,
                24,
                Qt.AlignmentFlag.AlignHCenter,
                "v{}".format(version) if version else "",
            )
        finally:
            painter.end()

        splash = QSplashScreen(pm)
        splash.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        return splash
    except Exception:  # pragma: no cover - splash is purely cosmetic
        return None


def build_main_window():
    """Construct services + the main window (no event loop). Separated from
    :func:`main` so tests can build the window headless."""
    from PycroFlow.services import ExperimentService, SystemService, mm_core
    from PycroFlow.gui.main_window import PycroFlowMainWindow

    # Share PycroFlow's MM Core with the embedded monet GUI so both use one
    # connection in this single process (ADR 006). No-op if monet absent.
    mm_core.share_with_monet()

    experiment_service = ExperimentService()
    system_service = SystemService()
    window = PycroFlowMainWindow(experiment_service, system_service)
    return window


def main(argv=None):
    _require_pyqt6()
    from PyQt6.QtWidgets import QApplication

    PycroFlow.setup_logging(clean_old=True)
    # Per-machine secrets/paths (.env, from the tracked .env.template):
    # registry URL/token, monet paths, spill port. override=False — exported
    # shell variables win; missing dotenv/.env is a no-op.
    from PycroFlow.envfile import load_env_file

    load_env_file()

    # Pin the setups dir to the resolved per-user location BEFORE anything can
    # import PycroFlow.tests.emulators (SystemService does, for the shipped
    # Emulator setups) — that import runs the test package's __init__, which
    # would otherwise point setup discovery at the bundled read-only fixtures.
    # setdefault: an operator's .env `PYCROFLOW_SETUPS_DIR` (loaded just above)
    # or an exported shell value always wins; otherwise we use the per-user dir
    # (`<PYCROFLOW_HOME>/setups` when frozen, `%LOCALAPPDATA%\PycroFlow\setups`
    # / XDG otherwise).
    import os

    from PycroFlow import configs

    os.environ.setdefault(
        "PYCROFLOW_SETUPS_DIR", str(configs.user_setups_dir())
    )

    app = QApplication(argv if argv is not None else sys.argv)
    # The droplet logo for the title bar / taskbar (QApplication default, so
    # every window inherits it). The frozen exe also embeds it (see the
    # PyInstaller spec) for Explorer and Start-menu shortcuts.
    app.setWindowIcon(_app_icon())
    # V0.8 look & feel across the whole acquisition GUI (Fusion + dark/gold QSS),
    # so the Quality tab and every other tab match the live operator frontend.
    from PycroFlow.gui.live.theme import apply_live_theme

    apply_live_theme(app)

    # Bridge the (slow) main-window construction with instant visual feedback.
    splash = _make_splash()
    if splash is not None:
        from PyQt6.QtCore import Qt
        from PyQt6.QtGui import QColor

        splash.show()
        splash.showMessage(
            "Loading…",
            int(Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignHCenter),
            QColor("#d6d8de"),
        )
        app.processEvents()  # force an immediate paint before the heavy work

    window = build_main_window()
    if splash is not None:
        splash.finish(window)
    window.show()
    # PyQt6 renamed QApplication.exec_() to exec() (exec_ is gone).
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
