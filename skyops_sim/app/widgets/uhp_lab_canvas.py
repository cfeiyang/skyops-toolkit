"""双站实操台的交互拓扑和频谱视图。"""

from dataclasses import dataclass
import math
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPainterPathStroker, QPen, QPixmap
from PySide6.QtWidgets import QWidget

from skyops_sim.simulations.uhp200_lab.model import DualSiteMetrics, UhpLabState


@dataclass(frozen=True)
class Cable:
    label: str
    layer: str
    ports: str


CABLES = {
    "ant_pwr": Cable("天线电源", "power", "电源 → 天线或室外单元电源输入"),
    "uhp_pwr": Cable("基带电源", "power", "电源 → UHP-200 DC 输入"),
    "rtr_pwr": Cable("路由器电源", "power", "电源 → 路由器电源输入"),
    "rx_coax": Cable("RX 同轴", "rf", "天线接收中频输出 → UHP-200 RX"),
    "tx_coax": Cable("TX 同轴", "rf", "UHP-200 TX → 天线发射中频输入"),
    "spec_tap": Cable("频谱监测", "rf", "接收监测支路 → 频谱仪输入"),
    "ant_debug": Cable("天线调试", "rf", "天线控制器 → 站内调试网络"),
    "uhp_to_rtr": Cable("基带网线", "lan", "UHP-200 LAN → 路由器上联口"),
    "rtr_to_pc": Cable("电脑网线", "lan", "路由器 LAN → 测试电脑网口"),
}

_ASSETS = Path(__file__).resolve().parents[2] / "assets" / "uhp_lab"


class DualSiteTopologyWidget(QWidget):
    wire_toggled = Signal(str, str)
    device_clicked = Signal(str, str)

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(346)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._state: UhpLabState | None = None
        self._metrics: DualSiteMetrics | None = None
        self._layer = "main"
        self._selected: tuple[str, str] | None = None
        self._devices: dict[tuple[str, str], QRectF] = {}
        self._wires: dict[tuple[str, str], QPainterPath] = {}
        self._pixmaps = {
            key: QPixmap(str(_ASSETS / file))
            for key, file in {
                "satellite": "satellite.png", "array": "phased_array.png",
                "dish": "antenna.png", "uhp200": "uhp200.png", "router": "router.png",
                "laptop": "laptop.png", "spectrum": "spectrum_analyzer.png",
            }.items()
        }

    def update_state(self, state: UhpLabState, metrics: DualSiteMetrics) -> None:
        self._state, self._metrics = state, metrics
        self.update()

    def select(self, key: tuple[str, str]) -> None:
        self._selected = key
        self.update()

    def set_layer(self, layer: str) -> None:
        self._layer = layer
        self.update()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            point = event.position()
            for key, bounds in self._devices.items():
                if bounds.contains(point):
                    self.device_clicked.emit(*key)
                    return
            for key, area in self._wires.items():
                if area.contains(point):
                    self.wire_toggled.emit(*key)
                    return
        super().mousePressEvent(event)

    def paintEvent(self, _event) -> None:
        self._devices.clear()
        self._wires.clear()
        state, metrics = self._state, self._metrics
        if state is None or metrics is None:
            return
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        w, h = float(self.width()), float(self.height())
        p.fillRect(self.rect(), QColor("#f6f9fd"))
        satellite = QRectF(w / 2 - 67, 8, 134, 53)
        zone_y = max(106.0, h * 0.22)
        zone_w = w / 2 - 15
        for index, (site_key, site, site_metrics) in enumerate((
            ("A", state.site_a, metrics.a), ("B", state.site_b, metrics.b),
        )):
            outer = QRectF(8 + index * w / 2, zone_y, zone_w, h - zone_y - 8)
            self._station(p, satellite, outer, site_key, site, site_metrics)
        mode_text = {"off": "发信关闭", "cw": "CW 单音", "carrier": "双向载波"}[state.sat_mode]
        self._draw_device(p, ("S", "satellite"), satellite, "satellite", "卫星转发", mode_text, state.sat_mode != "off")

    def _station(self, p, satellite, zone, key, site, metrics) -> None:
        p.setPen(QPen(QColor("#d3def0")))
        p.setBrush(QColor("#ffffff"))
        p.drawRoundedRect(zone, 9, 9)

        box_w = min(142.0, zone.width() * 0.58)
        row_gap = (zone.height() - 36) / 4
        box_h = min(52.0, row_gap - 11)
        center_x = zone.left() + zone.width() * (0.40 if key == "A" else 0.52)
        antenna, modem, router, computer = [
            QRectF(center_x - box_w / 2, zone.top() + 28 + row * row_gap, box_w, box_h)
            for row in range(4)
        ]
        spectrum = QRectF(zone.right() - min(100.0, zone.width() * 0.31) - 6, antenna.top(),
                          min(100.0, zone.width() * 0.31), box_h)
        p.setPen(QPen(QColor("#158070" if metrics.signal_detected else "#96a7bd"), 2, Qt.PenStyle.DashLine))
        entry = QPointF(center_x, zone.top() - 8)
        p.drawLine(QPointF(satellite.center().x(), satellite.bottom()), entry)
        p.drawLine(entry, QPointF(center_x, antenna.top()))
        self._text(p, zone.adjusted(12, 4, -6, 0), f"{key} 站  ·  {site.antenna_type}", "#344d6b", True, Qt.AlignmentFlag.AlignTop)
        if self._layer == "power":
            rail = zone.left() + 10 if key == "A" else zone.right() - 10
            p.setPen(QPen(QColor("#b27828"), 2))
            p.drawLine(QPointF(rail, antenna.center().y()), QPointF(rail, router.center().y()))
            for name, rect in (("ant_pwr", antenna), ("uhp_pwr", modem), ("rtr_pwr", router)):
                end_x = rect.left() if key == "A" else rect.right()
                self._draw_wire(p, (key, name), [QPointF(rail, rect.center().y()), QPointF(end_x, rect.center().y())], getattr(site.wires, name))
        if self._layer in ("main", "rf"):
            for name, offset in (("rx_coax", -20), ("tx_coax", 20)):
                x = center_x + offset
                self._draw_wire(p, (key, name), [QPointF(x, antenna.bottom()), QPointF(x, modem.top())],
                                getattr(site.wires, name) and not site.wires.swapped, "RX" if offset < 0 else "TX")
            if key == "A":
                self._draw_wire(p, (key, "spec_tap"), [QPointF(antenna.right(), antenna.center().y()),
                                QPointF(spectrum.left(), spectrum.center().y())], site.wires.spec_tap)
        if self._layer == "rf":
            channel_x = zone.left() + 10
            self._draw_wire(p, (key, "ant_debug"), [antenna.center(), QPointF(channel_x, antenna.center().y()),
                            QPointF(channel_x, router.center().y()), router.center()], site.wires.ant_debug)
        if self._layer in ("main", "lan"):
            for name, first, second in (("uhp_to_rtr", modem, router), ("rtr_to_pc", router, computer)):
                self._draw_wire(p, (key, name), [QPointF(center_x, first.bottom()), QPointF(center_x, second.top())],
                                getattr(site.wires, name))

        self._draw_device(p, (key, "antenna"), antenna, "array" if key == "A" else "dish",
                          "天线", "已供电" if metrics.ant_ok else "待供电", metrics.ant_ok)
        self._draw_device(p, (key, "uhp200"), modem, "uhp200", "UHP-200",
                          "载波锁定" if metrics.locked else ("未锁定" if metrics.uhp_pwr_ok else "待供电"), metrics.locked)
        self._draw_device(p, (key, "router"), router, "router", "路由器",
                          "已供电" if metrics.rtr_ok else "待供电", metrics.rtr_ok)
        self._draw_device(p, (key, "laptop"), computer, "laptop", "测试电脑",
                          "本地网通" if metrics.lan_ok else "LAN 未通", metrics.lan_ok)
        if key == "A":
            detected = self._metrics.spec_has_signal
            self._draw_device(p, ("A", "spectrum"), spectrum, "spectrum", "频谱仪",
                              "检测到信号" if detected else "底噪", detected)

    def _draw_wire(self, p, key, points, connected, label="") -> None:
        active = key == self._selected
        color = {"power": "#b27828", "rf": "#197b70", "lan": "#386ce0"}[CABLES[key[1]].layer]
        color = "#b94937" if not connected and active else color if connected else "#9aaabe"
        path = QPainterPath(points[0])
        for point in points[1:]:
            path.lineTo(point)
        stroke = QPainterPathStroker()
        stroke.setWidth(18)
        self._wires[key] = stroke.createStroke(path)
        p.setPen(QPen(QColor(color), 3.3 if active else 2.0,
                      Qt.PenStyle.SolidLine if connected else Qt.PenStyle.DashLine))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)
        if label:
            center = (points[0] + points[-1]) / 2
            tag = QRectF(center.x() - 13, center.y() - 7, 26, 14)
            p.fillRect(tag, QColor("#ffffff"))
            self._text(p, tag, label, color, True, Qt.AlignmentFlag.AlignCenter, 10)

    def _draw_device(self, p, key, rect, image_key, title, status, ready) -> None:
        self._devices[key] = rect
        active = self._selected == key
        p.setPen(QPen(QColor("#386ce0" if active else "#ccd7e5"), 2 if active else 1))
        p.setBrush(QColor("#eef4ff" if active else "#ffffff"))
        p.drawRoundedRect(rect, 7, 7)
        icon = self._pixmaps[image_key]
        icon_w = 34 if rect.width() >= 94 else 23
        icon = icon.scaled(icon_w, max(12, int(rect.height() - 10)), Qt.AspectRatioMode.KeepAspectRatio,
                           Qt.TransformationMode.SmoothTransformation)
        p.drawPixmap(QPointF(rect.left() + 4, rect.center().y() - icon.height() / 2), icon)
        text = rect.adjusted(icon_w + 7, 0, -3, 0)
        self._text(p, text.adjusted(0, 3, 0, -text.height() / 2), title, "#192e4d", True, size=11)
        self._text(p, text.adjusted(0, text.height() / 2 - 1, 0, -2), status, "#147568" if ready else "#63758c", size=10)

    @staticmethod
    def _text(p, rect, text, color, bold=False, align=Qt.AlignmentFlag.AlignVCenter, size=12):
        font = QFont(p.font())
        font.setPixelSize(size)
        font.setBold(bold)
        p.setFont(font)
        p.setPen(QColor(color))
        p.drawText(rect, int(align), text)


class SpectrumAnalyzerWidget(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumHeight(170)
        self._state: UhpLabState | None = None
        self._metrics: DualSiteMetrics | None = None

    def update_state(self, state: UhpLabState, metrics: DualSiteMetrics) -> None:
        self._state, self._metrics = state, metrics
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor("#111f33"))
        state, metrics = self._state, self._metrics
        if state is None or metrics is None:
            return
        w, h = self.width(), self.height() - 23
        p.setPen(QPen(QColor("#32445d")))
        for i in range(1, 5):
            p.drawLine(QPointF(w * i / 5, 0), QPointF(w * i / 5, h))
            p.drawLine(QPointF(0, h * i / 5), QPointF(w, h * i / 5))
        center = state.spec_center_mhz
        span = state.spec_span_mhz
        a = metrics.a
        peak_x = w * (0.5 + (a.signal_freq_mhz - center) / span)
        baseline = h * 0.80
        peak = baseline
        path = QPainterPath()
        for x in range(w):
            y = baseline + math.sin(x * 0.31) + math.cos(x * 0.87)
            if metrics.spec_has_signal:
                dx = abs(x - peak_x)
                if state.sat_mode == "cw":
                    y -= min(h * 0.66, max(0.0, a.cw_snr_db) * h * 0.015) * math.exp(-dx * dx / 14)
                else:
                    width = max(3.0, a.occupied_bw_mhz * w / (2 * span))
                    y -= min(h * 0.60, max(0.0, a.raw_esno_db + 3.0) * h * 0.032) / (1 + (dx / width) ** 8)
            if abs(x - peak_x) < 1:
                peak = min(peak, y)
            path.lineTo(x, y) if x else path.moveTo(x, y)
        p.setPen(QPen(QColor("#57d6bb"), 1.7))
        p.drawPath(path)
        if metrics.spec_has_signal and 0 <= peak_x < w:
            p.setPen(QPen(QColor("#ffcf71"), 2))
            p.drawEllipse(QPointF(peak_x, peak), 3, 3)
        p.setPen(QColor("#bac8dd"))
        p.drawText(QRectF(7, h, w - 14, 21), Qt.AlignmentFlag.AlignVCenter,
                   f"{center - span / 2:.1f} – {center + span / 2:.1f} MHz")
