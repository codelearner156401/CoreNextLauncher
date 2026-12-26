"""Qt/PySide6 packaging allowlist for CoreNextLauncher 2.1.14.

The application imports only QtCore, QtGui, QtWidgets and QtSvg.  PyInstaller's
PySide6 hook otherwise collects optional modules/plugins (Qml/Quick, Network,
Pdf, OpenGL, VirtualKeyboard, every translation, ...), inflating the onedir
distribution and startup working set for code the launcher never uses.

Keep the allowlist in sync with real imports; if a new Qt module is imported in
launcher/ or main.py, add it here after verifying the packaged build.
"""

from __future__ import annotations

ALLOWED_QT_MODULES = ("QtCore", "QtGui", "QtWidgets", "QtSvg")

# Every PySide6 Qt* extension module shipped by PySide6 6.12 except the four
# allowed ones above.  PyInstaller excludes names as Python modules, so native
# DLL dependencies still get pulled automatically if an allowed module needs
# them (never force-remove a needed runtime DLL blindly).
_ALL_QT_MODULES = (
    "Qt3DAnimation", "Qt3DCore", "Qt3DExtras", "Qt3DInput", "Qt3DLogic", "Qt3DRender",
    "QtAxContainer", "QtBluetooth", "QtCanvasPainter", "QtCharts", "QtConcurrent",
    "QtCore", "QtDBus", "QtDataVisualization", "QtDesigner", "QtGraphs", "QtGraphsWidgets",
    "QtGui", "QtHelp", "QtHttpServer", "QtLabsStyleKit", "QtLocation", "QtMultimedia",
    "QtMultimediaWidgets", "QtNetwork", "QtNetworkAuth", "QtNfc", "QtOpenGL",
    "QtOpenGLWidgets", "QtPdf", "QtPdfWidgets", "QtPositioning", "QtPrintSupport",
    "QtQml", "QtQmlFeatures", "QtQuick", "QtQuick3D", "QtQuickControls2", "QtQuickTest",
    "QtQuickWidgets", "QtRemoteObjects", "QtScxml", "QtSensors", "QtSerialBus",
    "QtSerialPort", "QtSpatialAudio", "QtSql", "QtStateMachine", "QtSvg", "QtSvgWidgets",
    "QtTest", "QtTextToSpeech", "QtUiTools", "QtWebChannel", "QtWebEngineCore",
    "QtWebEngineQuick", "QtWebEngineWidgets", "QtWebSockets", "QtWebView", "QtWidgets",
    "QtXml",
)

EXCLUDED_MODULES = tuple(
    f"PySide6.{name}" for name in _ALL_QT_MODULES if name not in ALLOWED_QT_MODULES
)

# Translation files kept in the onedir build (the UI itself is Chinese; these
# also localise Qt's stock dialog buttons).
_KEEP_TRANSLATIONS = {"qt_zh_cn.qm", "qtbase_zh_cn.qm"}
_REMOVED_PLUGIN_DIRS = {
    "generic",
    "networkinformation",
    "platforminputcontexts",
    "tls",
    "qmltooling",
    "assetimporters",
    "designer",
    "geometryloaders",
    "geoservices",
    "multimedia",
    "position",
    "renderplugins",
    "sceneparsers",
    "sensors",
    "sqldrivers",
    "texttospeech",
    "webview",
}

# Native Qt6 runtime DLLs that the allowlisted bindings actually need.  The
# PySide6 hook still copies Qml/Quick/Pdf/OpenGL/Network/VirtualKeyboard and
# the 20 MB software-OpenGL fallback; the launcher uses none of them.  QtGui
# is checked by the packaged offscreen + normal launch smoke test.
_ALLOWED_QT6_BINARIES = {"qt6core.dll", "qt6gui.dll", "qt6widgets.dll", "qt6svg.dll"}
_REMOVED_QTSOFTWARE_OPENGL = "opengl32sw.dll"
_REMOVED_PLUGIN_FILES = {"qpdf.dll", "qdirect2d.dll", "qminimal.dll"}


def prune_toc(toc: list[tuple]) -> list[tuple]:
    """Drop unused translations and plugin families from a PyInstaller TOC.

    Entries are ``(dest, src, typecode)`` (PyInstaller 6).  Matching is done on
    the destination path in the bundle, case-insensitively.
    """
    kept: list[tuple] = []
    for entry in toc:
        dest = "\\" + str(entry[0]).replace("/", "\\").lower().lstrip("\\")
        name = dest.rsplit("\\", 1)[-1]
        if name.startswith("qt6") and name.endswith(".dll") and name not in _ALLOWED_QT6_BINARIES:
            continue
        if name == _REMOVED_QTSOFTWARE_OPENGL:
            continue
        if "\\pyside6\\plugins\\" in dest and name in _REMOVED_PLUGIN_FILES:
            continue
        if "\\pyside6\\translations\\" in dest:
            if name not in _KEEP_TRANSLATIONS:
                continue
        if "\\pyside6\\plugins\\" in dest:
            relative = dest.split("\\pyside6\\plugins\\", 1)[1]
            if relative.split("\\", 1)[0] in _REMOVED_PLUGIN_DIRS:
                continue
        kept.append(entry)
    return kept
