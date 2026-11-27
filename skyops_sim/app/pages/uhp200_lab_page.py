"""UHP-200 卫星通信全链路实操台（华为 eNSP 风格拓扑画布 + 左侧设备/线缆栏 + 弹端口连线 + 双击进控制台）。"""

from __future__ import annotations

from datetime import datetime
import math
from pathlib import Path
import random

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QAction, QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QSlider,
    QStackedWidget,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from skyops_sim.app.widgets.side_navigation import SideNavigation
from skyops_sim.simulations.uhp200_lab.model import (
    ALL_DEVICES,
    DEVICE_META,
    MODCODS,
    PORTS,
    UhpLabMetrics,
    UhpLabState,
    apply_scenario,
    apply_stage,
    compute_uhp_metrics,
    device_ports,
    validate_port_connection,
)


def _asset_pixmap(name: str) -> QPixmap:
    path = Path(__file__).resolve().parents[2] / "assets" / "uhp_lab" / name
    return QPixmap(str(path)) if path.exists() else QPixmap()


CABLE_COLORS = {
    "pwr": QColor("#dc2626"),    # 红色: 电源线
    "coax": QColor("#16a34a"),   # 绿色: 射频同轴线
    "eth": QColor("#2563eb"),    # 蓝色: 网线 Copper
    "debug": QColor("#7c3aed"),  # 紫色: 调试线 Console
}


class EnspTopologyCanvas(QWidget):
    """华为 eNSP 风格点阵网格拓扑画布：自由拖动设备、选线缆点击弹端口菜单、端点红绿灯、双击进设备控制台。"""

    topology_changed = Signal(str, bool)
    open_device_console = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(460)
        self.setMouseTracking(True)
        self._state = UhpLabState()
        self._metrics = compute_uhp_metrics(self._state)
        self._tool = "select"  # "select" | "delete" | "cable:pwr" | "cable:coax" | "cable:eth" | "cable:debug" | "place:<dev>"
        self._show_labels = True
        self._dragging_dev: str | None = None
        self._drag_offset = QPointF()
        self._pending_port: str | None = None
        self._cursor_pos = QPointF()
        self._dev_rects: dict[str, QRectF] = {}
        self._cable_segments: list[tuple[tuple[str, str], QPointF, QPointF]] = []
        self._pixmaps: dict[str, QPixmap] = {
            k: _asset_pixmap(v[1]) for k, v in DEVICE_META.items() if v[1].endswith(".png")
        }

    def set_tool(self, tool: str) -> None:
        self._tool = tool
        self._pending_port = None
        if tool == "select":
            self.setCursor(Qt.CursorShape.ArrowCursor)
        elif tool == "delete":
            self.setCursor(Qt.CursorShape.ForbiddenCursor)
        else:
            self.setCursor(Qt.CursorShape.CrossCursor)
        self.update()

    def set_show_labels(self, show: bool) -> None:
        self._show_labels = show
        self.update()

    def update_state(self, state: UhpLabState, metrics: UhpLabMetrics) -> None:
        self._state = state
        self._metrics = metrics
        self.update()

    def _dev_center(self, dev: str) -> QPointF:
        nx, ny = self._state.device_positions.get(dev, (0.5, 0.5))
        return QPointF(nx * self.width(), ny * self.height())

    def _dev_size(self, dev: str) -> tuple[float, float]:
        if dev == "power":
            return (136.0, 44.0)
        return (112.0, 96.0)

    def _compute_dev_rects(self) -> None:
        self._dev_rects.clear()
        for dev in ALL_DEVICES:
            if dev not in self._state.placed_devices:
                continue
            c = self._dev_center(dev)
            dw, dh = self._dev_size(dev)
            self._dev_rects[dev] = QRectF(c.x() - dw / 2.0, c.y() - dh / 2.0, dw, dh)

    def _device_at(self, pos: QPointF) -> str | None:
        for dev, rect in reversed(list(self._dev_rects.items())):
            if rect.contains(pos):
                return dev
        return None

    def _cable_at(self, pos: QPointF) -> tuple[str, str] | None:
        for pair, p1, p2 in self._cable_segments:
            dx, dy = p2.x() - p1.x(), p2.y() - p1.y()
            l2 = dx * dx + dy * dy
            if l2 < 1e-3:
                continue
            t = max(0.0, min(1.0, ((pos.x() - p1.x()) * dx + (pos.y() - p1.y()) * dy) / l2))
            proj = QPointF(p1.x() + t * dx, p1.y() + t * dy)
            if math.hypot(pos.x() - proj.x(), pos.y() - proj.y()) <= 9.0:
                return pair
        return None

    def _popup_port_menu(self, dev: str, cable_kind: str, global_pos) -> str | None:
        ports = device_ports(dev, cable_kind)
        if not ports:
            kind_cn = {"pwr": "电源", "coax": "同轴射频", "eth": "以太网", "debug": "调试"}[cable_kind]
            self.topology_changed.emit(f"{DEVICE_META[dev][0]} 没有可用的{kind_cn}接口。", True)
            return None

        used = {pid for pair in self._state.connections for pid in pair}
        menu = QMenu(self)
        chosen: dict[str, str | None] = {"id": None}
        for pdef in ports:
            busy = pdef.port_id in used
            act = QAction(f"{pdef.label}  {'[已占用]' if busy else '[空闲]'}", menu)
            act.setEnabled(not busy)
            act.triggered.connect(lambda _=False, pid=pdef.port_id: chosen.__setitem__("id", pid))
            menu.addAction(act)
        menu.exec(global_pos)
        return chosen["id"]

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._compute_dev_rects()
            dev = self._device_at(event.position())
            if dev and dev != "power":
                self.open_device_console.emit(dev)

    def mousePressEvent(self, event) -> None:
        self._compute_dev_rects()
        pos = event.position()
        self._cursor_pos = pos
        dev = self._device_at(pos)

        # 右键取消当前拉线或弹出 eNSP 设备菜单
        if event.button() == Qt.MouseButton.RightButton:
            if self._pending_port:
                self._pending_port = None
                self.update()
                return
            if dev:
                menu = QMenu(self)
                if dev != "power":
                    a_open = menu.addAction(f"打开 {DEVICE_META[dev][0]} 控制台")
                    a_open.triggered.connect(lambda: self.open_device_console.emit(dev))
                a_del = menu.addAction(f"删除 {DEVICE_META[dev][0]}")
                a_del.triggered.connect(lambda: self._remove_device(dev))
                menu.exec(event.globalPosition().toPoint())
                return
            hit_cable = self._cable_at(pos)
            if hit_cable:
                self._remove_cable(hit_cable)
                return
            return

        if event.button() != Qt.MouseButton.LeftButton:
            return

        # 1. 放置新设备模式
        if self._tool.startswith("place:"):
            target_dev = self._tool.split(":", 1)[1]
            nx = max(0.08, min(0.92, pos.x() / max(1.0, self.width())))
            ny = max(0.08, min(0.92, pos.y() / max(1.0, self.height())))
            self._state.placed_devices.add(target_dev)
            self._state.device_positions[target_dev] = (nx, ny)
            self.topology_changed.emit(f"已放置设备：{DEVICE_META[target_dev][0]}", False)
            self.update()
            return

        # 2. 删除工具模式
        if self._tool == "delete":
            if dev:
                self._remove_device(dev)
                return
            hit_cable = self._cable_at(pos)
            if hit_cable:
                self._remove_cable(hit_cable)
                return
            return

        # 3. 线缆连接模式（eNSP 风格：点设备 → 弹接口菜单 → 拖虚线 → 点另一台设备 → 弹接口菜单）
        if self._tool.startswith("cable:"):
            kind = self._tool.split(":", 1)[1]
            if not dev:
                self._pending_port = None
                self.update()
                return
            picked = self._popup_port_menu(dev, kind, event.globalPosition().toPoint())
            if not picked:
                return
            if self._pending_port is None:
                self._pending_port = picked
                self.topology_changed.emit(f"已选起点 {DEVICE_META[dev][0]}({PORTS[picked].label})，请点击目标设备选择对端接口...", False)
            else:
                ok, msg = validate_port_connection(self._pending_port, picked, self._state.connections)
                if ok:
                    self._state.connections.append((self._pending_port, picked))
                self._pending_port = None
                self.topology_changed.emit(msg, not ok)
            self.update()
            return

        # 4. 选择/移动模式
        if dev:
            self._dragging_dev = dev
            self._drag_offset = pos - self._dev_center(dev)

    def mouseMoveEvent(self, event) -> None:
        self._cursor_pos = event.position()
        if self._dragging_dev:
            new_c = self._cursor_pos - self._drag_offset
            nx = max(0.07, min(0.93, new_c.x() / max(1.0, self.width())))
            ny = max(0.07, min(0.93, new_c.y() / max(1.0, self.height())))
            self._state.device_positions[self._dragging_dev] = (nx, ny)
            self.update()
        elif self._pending_port:
            self.update()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging_dev = None

    def _remove_device(self, dev: str) -> None:
        self._state.placed_devices.discard(dev)
        self._state.connections = [c for c in self._state.connections if PORTS[c[0]].device != dev and PORTS[c[1]].device != dev]
        self.topology_changed.emit(f"已从拓扑中删除：{DEVICE_META[dev][0]}", False)
        self.update()

    def _remove_cable(self, pair: tuple[str, str]) -> None:
        self._state.connections = [c for c in self._state.connections if c != pair]
        a, b = pair
        self.topology_changed.emit(f"已拆除连线：{PORTS[a].label} ↔ {PORTS[b].label}", False)
        self.update()

    def _is_link_up(self, a: str, b: str) -> bool:
        m = self._metrics
        st = self._state
        kind = PORTS[a].kind
        if kind == "pwr":
            return True
        if kind == "coax":
            if st.wires.swapped:
                return False
            if st.wires.splitter_dc_wrong and "spec_iso_out" in (a, b):
                return False
            return m.ant_ok and m.pwr_ok and m.lnb_powered
        if kind == "eth":
            return m.lan_ok
        if kind == "debug":
            return m.ant_debug_ok
        return False

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        w, h = float(self.width()), float(self.height())

        # eNSP classic white grid background
        p.setPen(QPen(QColor("#cbd5e1"), 1))
        p.setBrush(QColor("#ffffff"))
        p.drawRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), 8, 8)

        p.setPen(QColor("#e2e8f0"))
        for gx in range(20, int(w), 24):
            for gy in range(20, int(h), 24):
                p.drawPoint(gx, gy)

        self._compute_dev_rects()
        st = self._state
        m = self._metrics

        # Empty canvas hint
        if not st.placed_devices:
            p.setPen(QColor("#94a3b8"))
            p.setFont(QFont("Microsoft YaHei UI", 11))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "空白拓扑画布：请从左侧设备栏点选设备放到这里，再选线缆点击设备连线")
            return

        # Wireless RF wave between satellite and antenna
        if "satellite" in self._dev_rects and "antenna" in self._dev_rects:
            c1 = self._dev_rects["satellite"].center()
            c2 = self._dev_rects["antenna"].center()
            rf_pen = QPen(QColor("#2563eb") if st.sat_mode != "off" else QColor("#cbd5e1"), 2.0, Qt.PenStyle.DashLine)
            p.setPen(rf_pen)
            p.drawLine(c1, c2)
            mid = QPointF((c1.x() + c2.x()) / 2, (c1.y() + c2.y()) / 2)
            p.setPen(QColor("#1d4ed8") if st.sat_mode != "off" else QColor("#94a3b8"))
            p.setFont(QFont("Microsoft YaHei UI", 8, QFont.Weight.Bold))
            rf_txt = {"off": "RF 未发射", "cw": "RF 单音 CW", "carrier": "RF 调制载波"}[st.sat_mode]
            p.drawText(QRectF(mid.x() - 44, mid.y() - 18, 88, 16), Qt.AlignmentFlag.AlignCenter, rf_txt)

        # Draw wired cables with eNSP endpoint green/red status dots + port labels
        self._cable_segments.clear()
        pair_counts: dict[tuple[str, str], int] = {}
        for a, b in st.connections:
            da, db = PORTS[a].device, PORTS[b].device
            if da not in self._dev_rects or db not in self._dev_rects:
                continue
            key_pair = tuple(sorted((da, db)))
            idx = pair_counts.get(key_pair, 0)
            pair_counts[key_pair] = idx + 1

            c1 = self._dev_rects[da].center()
            c2 = self._dev_rects[db].center()
            dx, dy = c2.x() - c1.x(), c2.y() - c1.y()
            dist = max(1.0, math.hypot(dx, dy))
            # Perpendicular offset if multiple cables connect the same two devices
            nx, ny = -dy / dist, dx / dist
            off = (idx - 0.5) * 18.0 if idx > 0 else 0.0
            p1 = QPointF(c1.x() + nx * off, c1.y() + ny * off)
            p2 = QPointF(c2.x() + nx * off, c2.y() + ny * off)
            self._cable_segments.append(((a, b), p1, p2))

            up = self._is_link_up(a, b)
            col = CABLE_COLORS[PORTS[a].kind] if up else QColor("#ef4444")
            pen = QPen(col, 2.4)
            if not up:
                pen.setStyle(Qt.PenStyle.DashLine)
            p.setPen(pen)
            p.drawLine(p1, p2)

            # eNSP endpoint UP/DOWN green/red LED dots along cable near each device
            ux, uy = dx / dist, dy / dist
            dot_off = min(56.0, dist * 0.28)
            d1 = QPointF(p1.x() + ux * dot_off, p1.y() + uy * dot_off)
            d2 = QPointF(p2.x() - ux * dot_off, p2.y() - uy * dot_off)
            dot_col = QColor("#22c55e") if up else QColor("#ef4444")
            p.setPen(QPen(QColor("#ffffff"), 1.2))
            p.setBrush(dot_col)
            p.drawEllipse(d1, 4.5, 4.5)
            p.drawEllipse(d2, 4.5, 4.5)

            if self._show_labels:
                p.setPen(QColor("#334155"))
                p.setFont(QFont("Consolas", 7.8))
                p.drawText(QRectF(d1.x() - 30, d1.y() - 16, 60, 14), Qt.AlignmentFlag.AlignCenter, PORTS[a].label)
                p.drawText(QRectF(d2.x() - 30, d2.y() - 16, 60, 14), Qt.AlignmentFlag.AlignCenter, PORTS[b].label)

        # Draw live pending cable while choosing target device
        if self._pending_port:
            src_dev = PORTS[self._pending_port].device
            if src_dev in self._dev_rects:
                col = CABLE_COLORS[PORTS[self._pending_port].kind]
                p.setPen(QPen(col, 2.4, Qt.PenStyle.DashLine))
                p.drawLine(self._dev_rects[src_dev].center(), self._cursor_pos)

        # Draw devices on top of cables
        for dev, rect in self._dev_rects.items():
            title = DEVICE_META[dev][0]
            if dev == "power":
                p.setPen(QPen(QColor("#dc2626"), 1.5))
                p.setBrush(QColor("#fff1f2"))
                p.drawRoundedRect(rect, 7, 7)
                p.setPen(QColor("#991b1b"))
                p.setFont(QFont("Microsoft YaHei UI", 8.5, QFont.Weight.Bold))
                p.drawText(rect, Qt.AlignmentFlag.AlignCenter, "机柜电源 (AC/24V)")
                continue

            # Device status indicator
            dev_ok = {
                "satellite": st.sat_mode != "off",
                "antenna": m.ant_ok,
                "spectrum": m.spec_has_signal,
                "uhp200": m.locked,
                "router": m.router_ok,
                "laptop": m.biz_ok,
            }[dev]

            p.setPen(QPen(QColor("#94a3b8") if dev_ok else QColor("#f87171"), 1.2))
            p.setBrush(QColor("#ffffff"))
            p.drawRoundedRect(rect, 8, 8)

            pm = self._pixmaps.get(dev)
            if pm and not pm.isNull():
                img_r = QRectF(rect.left() + 8, rect.top() + 5, rect.width() - 16, rect.height() - 28)
                sc = pm.scaled(int(img_r.width()), int(img_r.height()), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                p.drawPixmap(QPointF(img_r.center().x() - sc.width() / 2.0, img_r.center().y() - sc.height() / 2.0), sc)

            # Tiny power/link dot on top-right corner of icon
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#22c55e") if dev_ok else QColor("#ef4444"))
            p.drawEllipse(QPointF(rect.right() - 10, rect.top() + 10), 4.0, 4.0)

            p.setPen(QColor("#0f172a"))
            p.setFont(QFont("Microsoft YaHei UI", 8.5, QFont.Weight.Bold))
            p.drawText(QRectF(rect.left() + 2, rect.bottom() - 20, rect.width() - 4, 18), Qt.AlignmentFlag.AlignCenter, title)


class UhpFrontPanelWidget(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(104)
        self._leds = {"SYSTEM": "green", "ERROR": "off", "LOCK": "green", "RX1": "green", "RX2": "off", "TX": "green"}

    def update_state(self, m: UhpLabMetrics, state: UhpLabState) -> None:
        self._leds["SYSTEM"] = "green" if m.pwr_ok else "off"
        self._leds["ERROR"] = "off" if not m.pwr_ok else ("red" if (not m.locked or m.tx_status == "FAULT") else ("amber" if m.tx_status == "WARN" else "off"))
        self._leds["LOCK"] = "green" if m.locked else "off"
        self._leds["RX1"] = "green" if (m.pwr_ok and m.rx_wire_ok and m.lnb_powered) else "off"
        self._leds["RX2"] = "off"
        self._leds["TX"] = "green" if (m.pwr_ok and m.tx_status == "OK") else ("amber" if (m.pwr_ok and m.tx_status == "WARN" and state.cfg.tx_on) else "off")
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = self.rect().adjusted(1, 1, -1, -1)
        grad = QLinearGradient(r.topLeft(), r.bottomLeft())
        grad.setColorAt(0.0, QColor("#272c36"))
        grad.setColorAt(1.0, QColor("#15181f"))
        p.setPen(QPen(QColor("#334155"), 1.2))
        p.setBrush(grad)
        p.drawRoundedRect(r, 9, 9)

        p.setPen(QColor("#f8fafc"))
        p.setFont(QFont("Segoe UI", 10, QFont.Weight.DemiBold))
        p.drawText(r.left() + 14, r.top() + 24, "UHP-200 COMPACT (IDU)  ·  前面板状态灯")

        led_box = QRectF(r.left() + 14, r.top() + 36, r.width() - 28, 54)
        p.setPen(QPen(QColor("#334155"), 1))
        p.setBrush(QColor("#0f172a"))
        p.drawRoundedRect(led_box, 7, 7)

        names = ("SYSTEM", "ERROR", "LOCK", "RX1", "RX2", "TX")
        colors = {"green": QColor("#22c55e"), "red": QColor("#ef4444"), "amber": QColor("#f59e0b"), "off": QColor("#374151")}
        step = led_box.width() / len(names)
        for i, name in enumerate(names):
            cx = led_box.left() + step * (i + 0.5)
            cy = led_box.top() + 19
            col = colors[self._leds[name]]
            if self._leds[name] != "off":
                glow = QColor(col)
                glow.setAlpha(90)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(glow)
                p.drawEllipse(QPointF(cx, cy), 9.0, 9.0)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(col)
            p.drawEllipse(QPointF(cx, cy), 4.8, 4.8)
            p.setPen(QColor("#cbd5e1"))
            p.setFont(QFont("Consolas", 8.5))
            p.drawText(QRectF(cx - 28, cy + 12, 56, 18), Qt.AlignmentFlag.AlignCenter, name)


class SpectrumAnalyzerWidget(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(270)
        self._state = UhpLabState()
        self._metrics = compute_uhp_metrics(self._state)

    def update_state(self, state: UhpLabState, metrics: UhpLabMetrics) -> None:
        self._state = state
        self._metrics = metrics
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = float(self.width()), float(self.height())
        p.setPen(QPen(QColor("#334155"), 1.2))
        p.setBrush(QColor("#0a1220"))
        p.drawRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), 8, 8)

        p.setPen(QPen(QColor(148, 163, 184, 42), 1))
        for i in range(1, 6):
            p.drawLine(QPointF(0, h * i / 6.0), QPointF(w, h * i / 6.0))
        for i in range(1, 10):
            p.drawLine(QPointF(w * i / 10.0, 0), QPointF(w * i / 10.0, h))

        m, st = self._metrics, self._state
        noise_y = h * 0.82
        sig_freq = st.cfg.rx_freq_mhz + m.eff_offset_khz / 1000.0
        span = max(1.0, st.spec_span_mhz)
        cx = w * (0.5 + (sig_freq - st.spec_center_mhz) / span)

        path = QPainterPath()
        peak_x, peak_y = cx, noise_y
        for xi in range(0, int(w) + 1, 2):
            x = float(xi)
            y = noise_y + (math.sin(x * 0.31) + math.cos(x * 0.87)) * 1.5
            if m.spec_has_signal:
                if st.sat_mode == "cw":
                    spike_h = min(h * 0.68, max(8.0, m.cw_snr_db * (h * 0.015)))
                    dx = abs(x - cx)
                    y -= spike_h * math.exp(-(dx * dx) / 14.0)
                elif st.sat_mode == "carrier":
                    carrier_h = min(h * 0.60, max(0.0, m.raw_esno_db + 3.0) * (h * 0.032))
                    half_bw = max(12.0, (m.occupied_bw_mhz / span) * w * 0.5)
                    dx = abs(x - cx)
                    if dx < half_bw * 1.25:
                        y -= carrier_h / (1.0 + math.pow(dx / max(1.0, half_bw * 0.82), 10))
            if y < peak_y:
                peak_y, peak_x = y, x
            path.moveTo(x, y) if xi == 0 else path.lineTo(x, y)

        trace_col = QColor("#f87171") if not m.spec_has_signal else (QColor("#38bdf8") if st.sat_mode == "cw" else (QColor("#34d399") if m.locked else QColor("#fbbf24")))
        p.setPen(QPen(trace_col, 2.2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)

        if m.spec_has_signal and 6 < peak_x < w - 6:
            p.setPen(QPen(QColor("#facc15"), 1.5))
            p.setBrush(QColor("#facc15"))
            p.drawEllipse(QPointF(peak_x, peak_y), 4.0, 4.0)
            p.setFont(QFont("Consolas", 9, QFont.Weight.Bold))
            m_txt = f"M1: {sig_freq:.3f} MHz  " + (f"CW +{m.cw_snr_db:.1f} dB" if st.sat_mode == "cw" else f"C/N {m.raw_esno_db:.1f} dB")
            p.drawText(QPointF(min(w - 230, max(12, peak_x + 10)), max(22, peak_y - 6)), m_txt)

        p.setPen(QColor("#94a3b8"))
        p.setFont(QFont("Consolas", 9))
        p.drawText(QPointF(12, 20), f"Center: {st.spec_center_mhz:.2f} MHz   Span: {span:.1f} MHz   RBW: 10 kHz")


class Uhp200LabPage(QWidget):
    """SkyOps V5 华为 eNSP 风格中轨卫星全链路实操台。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._state = UhpLabState()
        self._last_lock = True
        self._last_modcod = "8PSK 3/4"

        self.sections = QStackedWidget()
        self.sections.addWidget(self._build_ensp_section())
        self.sections.addWidget(self._build_antenna_section())
        self.sections.addWidget(self._build_spectrum_section())
        self.sections.addWidget(self._build_web_ui_section())
        self.sections.addWidget(self._build_biz_section())

        panel = QFrame()
        panel.setObjectName("toolPanel")
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(14, 10, 14, 12)
        panel_layout.setSpacing(10)
        panel_layout.addLayout(self._build_top_workflow_bar())
        panel_layout.addWidget(self.sections, 1)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)
        layout.addWidget(SideNavigation((
            ("eNSP 拓扑台", "plug"),
            ("天线调试与链路", "satellite"),
            ("频谱仪检测", "scan-line"),
            ("UHP-200 界面", "sliders-horizontal"),
            ("业务测试与日志", "chart-no-axes-combined"),
        ), self.sections))
        layout.addWidget(panel, 1)

        self._append_log("INFO", "eNSP: 实操台就绪（选线缆点击设备弹出接口连线，双击设备可直达控制台）")
        self._refresh_ui()

    def set_reference_satellite(self, profile) -> None:
        self._sat_badge.setText(f"参考星：{getattr(profile, 'name', 'MEO')}")

    def _build_top_workflow_bar(self) -> QHBoxLayout:
        bar = QHBoxLayout()
        bar.setSpacing(6)
        self._sat_badge = QLabel("参考星：MEO")
        self._sat_badge.setObjectName("gainSummary")
        self._lock_badge = QLabel("LOCK · 8PSK 3/4")
        self._quick_metrics = QLabel("Es/N0: 10.1 dB | 业务: 畅通")
        self._quick_metrics.setStyleSheet("font-family: Consolas, monospace; color: #334155; font-weight: 600;")

        bar.addWidget(self._sat_badge)
        bar.addWidget(self._lock_badge)
        bar.addWidget(self._quick_metrics)
        bar.addStretch(1)

        self._stage_btns: dict[int, QPushButton] = {}
        for stg, title in ((1, "1.eNSP接线"), (2, "2.下发单音"), (3, "3.载波锁定"), (4, "4.业务测试")):
            btn = QPushButton(title)
            btn.setCheckable(True)
            btn.clicked.connect(lambda _=False, s=stg: self._select_stage(s))
            self._stage_btns[stg] = btn
            bar.addWidget(btn)
        return bar

    # ------------------------------------------------------------------
    # Section 0: 华为 eNSP 风格拓扑工作区（左侧设备/线缆栏 + 右侧点阵画布）
    # ------------------------------------------------------------------
    def _build_ensp_section(self) -> QWidget:
        page = QWidget()
        root = QVBoxLayout(page)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)

        # eNSP Top Mini Toolbar
        tbar = QHBoxLayout()
        btn_blank = QPushButton("新建空白画布")
        btn_blank.clicked.connect(lambda: self._apply_scene("blank"))
        btn_clear_w = QPushButton("清空连线")
        btn_clear_w.clicked.connect(lambda: self._apply_scene("empty_wires"))
        btn_std = QPushButton("加载标准拓扑")
        btn_std.setObjectName("primaryButton")
        btn_std.clicked.connect(lambda: self._apply_scene("normal"))
        chk_lbl = QCheckBox("显示接口标签")
        chk_lbl.setChecked(True)
        chk_lbl.toggled.connect(lambda on: self._ensp_canvas.set_show_labels(on))

        tbar.addWidget(btn_blank)
        tbar.addWidget(btn_clear_w)
        tbar.addWidget(btn_std)
        tbar.addWidget(chk_lbl)
        tbar.addStretch(1)
        hint = QLabel("提示：选线缆 → 点设备弹接口菜单连线 | 双击设备进控制台 | 右键删线/设备")
        hint.setObjectName("hintLabel")
        tbar.addWidget(hint)
        root.addLayout(tbar)

        # Main eNSP split: Left Palette + Right Grid Canvas
        body = QHBoxLayout()
        body.setSpacing(10)

        palette = QFrame()
        palette.setFixedWidth(154)
        palette.setStyleSheet("QFrame { background:#f8fafc; border:1px solid #dde4ec; border-radius:8px; }")
        play = QVBoxLayout(palette)
        play.setContentsMargins(8, 8, 8, 8)
        play.setSpacing(5)

        self._tool_group = QButtonGroup(self)
        self._tool_group.setExclusive(True)

        def add_tool_btn(tool_id: str, text: str, checked: bool = False) -> QPushButton:
            b = QPushButton(text)
            b.setCheckable(True)
            b.setChecked(checked)
            b.setMinimumHeight(28)
            b.clicked.connect(lambda _=False, t=tool_id: self._ensp_canvas.set_tool(t))
            self._tool_group.addButton(b)
            play.addWidget(b)
            return b

        l1 = QLabel("操作工具")
        l1.setStyleSheet("border:none; background:transparent; font-size:12px; font-weight:700; color:#475569;")
        play.addWidget(l1)
        add_tool_btn("select", "选择 / 拖动", True)
        add_tool_btn("delete", "删除设备/连线")

        l2 = QLabel("线缆连线 (eNSP)")
        l2.setStyleSheet("border:none; background:transparent; font-size:12px; font-weight:700; color:#475569; margin-top:4px;")
        play.addWidget(l2)
        add_tool_btn("cable:pwr", "电源线 (红)")
        add_tool_btn("cable:coax", "射频同轴 (绿)")
        add_tool_btn("cable:eth", "网线 Copper (蓝)")
        add_tool_btn("cable:debug", "调试线 (紫)")

        l3 = QLabel("添加设备到画布")
        l3.setStyleSheet("border:none; background:transparent; font-size:12px; font-weight:700; color:#475569; margin-top:4px;")
        play.addWidget(l3)
        for dev in ALL_DEVICES:
            add_tool_btn(f"place:{dev}", f"+ {DEVICE_META[dev][0]}")
        play.addStretch(1)

        self._ensp_canvas = EnspTopologyCanvas()
        self._ensp_canvas.topology_changed.connect(self._on_topology_changed)
        self._ensp_canvas.open_device_console.connect(self._open_device_console)

        body.addWidget(palette)
        body.addWidget(self._ensp_canvas, 1)
        root.addLayout(body, 1)

        self._diag_label = QLabel()
        self._diag_label.setObjectName("linkSummary")
        self._diag_label.setWordWrap(True)
        root.addWidget(self._diag_label)
        return page

    def _open_device_console(self, dev: str) -> None:
        mapping = {"satellite": 1, "antenna": 1, "spectrum": 2, "uhp200": 3, "router": 4, "laptop": 4}
        if dev in mapping:
            self.sections.setCurrentIndex(mapping[dev])

    # ------------------------------------------------------------------
    # Sections 1~4 (Antenna/Link, Spectrum, UHP-200 UI, Business/Log)
    # ------------------------------------------------------------------
    def _build_antenna_section(self) -> QWidget:
        page = QWidget()
        root = QVBoxLayout(page)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)

        sat_box = QGroupBox("卫星发信模式与典型故障注入")
        sat_lay = QHBoxLayout(sat_box)
        self._cb_sat_mode = QComboBox()
        self._cb_sat_mode.addItem("关闭 (仅底噪 · 阶段1)", "off")
        self._cb_sat_mode.addItem("纯单音 CW (频谱找星 · 阶段2)", "cw")
        self._cb_sat_mode.addItem("DVB-S2 调制载波 (建链 · 阶段3/4)", "carrier")
        self._cb_sat_mode.setCurrentIndex(2)
        self._cb_sat_mode.currentIndexChanged.connect(self._on_sat_mode_changed)
        sat_lay.addWidget(QLabel("卫星下发:"))
        sat_lay.addWidget(self._cb_sat_mode)
        for key, label in (("rain", "暴雨"), ("lnb_off", "LNB掉电"), ("no_10m", "缺10MHz"), ("router_off", "拆路由电源")):
            b = QPushButton(label)
            b.clicked.connect(lambda _=False, k=key: self._apply_scene(k))
            sat_lay.addWidget(b)
        root.addWidget(sat_box)

        env_box = QGroupBox("天线对星微调 & 链路预算参数")
        grid = QGridLayout(env_box)
        grid.setSpacing(10)
        self._sl_point, self._lbl_point = self._make_slider(0, 30, 0, "0.0°", self._on_env_changed)
        self._sl_eirp, self._lbl_eirp = self._make_slider(400, 580, 480, "48.0 dBW", self._on_env_changed)
        self._sl_rain, self._lbl_rain = self._make_slider(0, 140, 20, "2.0 dB", self._on_env_changed)
        self._sl_gt, self._lbl_gt = self._make_slider(60, 240, 120, "12.0 dB/K", self._on_env_changed)
        self._sl_dop, self._lbl_dop = self._make_slider(-40, 40, 8, "+8.0 kHz", self._on_env_changed)
        grid.addWidget(self._wrap_slider("天线指向偏差 (归零时单音尖峰最高)", self._sl_point, self._lbl_point), 0, 0, 1, 2)
        grid.addWidget(self._wrap_slider("卫星 EIRP (嗓门)", self._sl_eirp, self._lbl_eirp), 1, 0)
        grid.addWidget(self._wrap_slider("天气雨衰 Rain Fade", self._sl_rain, self._lbl_rain), 1, 1)
        grid.addWidget(self._wrap_slider("接收天线 G/T (灵敏度)", self._sl_gt, self._lbl_gt), 2, 0)
        grid.addWidget(self._wrap_slider("中轨多普勒频偏", self._sl_dop, self._lbl_dop), 2, 1)
        root.addWidget(env_box)

        budget_box = QGroupBox("链路预算能量账单与 DVB-S2 调制门限")
        blay = QVBoxLayout(budget_box)
        self._formula_lbl = QLabel()
        self._formula_lbl.setObjectName("linkSummary")
        self._formula_lbl.setStyleSheet("font-family: Consolas, monospace; font-size: 12px;")
        blay.addWidget(self._formula_lbl)

        self._modcod_table = QTableWidget(len(MODCODS), 4)
        self._modcod_table.setHorizontalHeaderLabels(["MODCOD 档位", "门限 (Es/N0)", "频谱效率", "当前状态"])
        self._modcod_table.verticalHeader().setVisible(False)
        self._modcod_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        for col in range(4):
            self._modcod_table.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeMode.Stretch)
        for row, spec in enumerate(MODCODS):
            self._modcod_table.setItem(row, 0, QTableWidgetItem(spec.name))
            self._modcod_table.setItem(row, 1, QTableWidgetItem(f"{spec.thresh_db:.1f} dB"))
            self._modcod_table.setItem(row, 2, QTableWidgetItem(f"{spec.spectral_eff:.2f}"))
            self._modcod_table.setItem(row, 3, QTableWidgetItem("--"))
        blay.addWidget(self._modcod_table, 1)
        root.addWidget(budget_box, 1)
        return page

    def _build_spectrum_section(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)

        ctrl = QGroupBox("台式频谱仪控制面板")
        crow = QHBoxLayout(ctrl)
        self._sp_spec_cf = QDoubleSpinBox()
        self._sp_spec_cf.setRange(950.0, 2150.0)
        self._sp_spec_cf.setValue(1250.0)
        self._sp_spec_cf.setSuffix(" MHz")
        self._sp_spec_cf.valueChanged.connect(self._on_spec_changed)

        self._cb_spec_span = QComboBox()
        for sp in (2.0, 10.0, 30.0, 60.0):
            self._cb_spec_span.addItem(f"{sp:.0f} MHz", sp)
        self._cb_spec_span.setCurrentIndex(2)
        self._cb_spec_span.currentIndexChanged.connect(self._on_spec_changed)

        btn_cw = QPushButton("切卫星单音 (CW)")
        btn_cw.clicked.connect(lambda: self._select_stage(2))
        btn_car = QPushButton("切调制载波")
        btn_car.clicked.connect(lambda: self._select_stage(3))

        crow.addWidget(QLabel("Center Freq:"))
        crow.addWidget(self._sp_spec_cf)
        crow.addWidget(QLabel("Span:"))
        crow.addWidget(self._cb_spec_span)
        crow.addStretch(1)
        crow.addWidget(btn_cw)
        crow.addWidget(btn_car)
        lay.addWidget(ctrl)

        self._spec_caption = QLabel()
        self._spec_caption.setObjectName("linkSummary")
        self._spec_caption.setStyleSheet("font-family: Consolas, monospace; font-size: 12px;")
        lay.addWidget(self._spec_caption)

        self._spectrum = SpectrumAnalyzerWidget()
        lay.addWidget(self._spectrum, 1)
        return page

    def _build_web_ui_section(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)

        self._front_panel = UhpFrontPanelWidget()
        lay.addWidget(self._front_panel)

        bar = QHBoxLayout()
        addr = QLabel("http://192.168.222.222/   ·   UHP-200 HTTP Interface (UHP-RTOS v3.5)")
        addr.setStyleSheet("font-family: Consolas, monospace; font-weight: 600; color: #1e3a5f;")
        self._unsaved_label = QLabel("有未保存修改")
        self._unsaved_label.setStyleSheet("color: #b45309; font-weight: 600;")
        self._unsaved_label.setVisible(False)
        btn_save = QPushButton("Save config")
        btn_save.setObjectName("primaryButton")
        btn_save.clicked.connect(self._save_config)
        bar.addWidget(addr)
        bar.addStretch(1)
        bar.addWidget(self._unsaved_label)
        bar.addWidget(btn_save)
        lay.addLayout(bar)

        self._offline_banner = QLabel("无法连接 http://192.168.222.222/：请到“eNSP 拓扑台”接通基带电源以及电脑到基带/路由器的网线。")
        self._offline_banner.setStyleSheet(
            "background:#fee2e2; color:#991b1b; border:1px solid #fca5a5; border-radius:6px; padding:7px 10px; font-weight:600;"
        )
        self._offline_banner.setVisible(False)
        lay.addWidget(self._offline_banner)

        self._tabs = QTabWidget()
        self._tabs.addTab(self._build_summary_tab(), "Status (Summary)")
        self._tabs.addTab(self._build_demod_tab(), "Demodulator (Rx)")
        self._tabs.addTab(self._build_mod_tab(), "Modulator (Tx)")
        self._tabs.addTab(self._build_rf_tab(), "RF / ODU")
        lay.addWidget(self._tabs, 1)
        return page

    def _build_biz_section(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)

        biz_box = QGroupBox("阶段 4 · 端到端业务通信测试（PC ↔ 路由器 ↔ UHP-200 ↔ MEO 卫星）")
        blay = QVBoxLayout(biz_box)
        top = QHBoxLayout()
        self._biz_status_lbl = QLabel()
        btn_ping = QPushButton("运行 Ping 对端站 (4 包)")
        btn_ping.setObjectName("primaryButton")
        btn_ping.clicked.connect(self._run_ping_test)
        btn_iperf = QPushButton("运行 iPerf3 吞吐量测速")
        btn_iperf.clicked.connect(self._run_iperf_test)
        btn_clr = QPushButton("清屏")
        btn_clr.clicked.connect(lambda: self._term_view.clear())
        top.addWidget(self._biz_status_lbl, 1)
        top.addWidget(btn_ping)
        top.addWidget(btn_iperf)
        top.addWidget(btn_clr)
        blay.addLayout(top)

        self._term_view = QPlainTextEdit()
        self._term_view.setReadOnly(True)
        self._term_view.setStyleSheet("background:#0b1220; color:#86efac; font-family:Consolas,monospace; font-size:12px;")
        self._term_view.setPlainText("C:\\SkyOps-PC> 准备就绪：点击上方按钮执行 Ping 或 iPerf3 测速。")
        blay.addWidget(self._term_view, 1)
        lay.addWidget(biz_box, 5)

        log_box = QGroupBox("System Event & Fault Log")
        llay = QVBoxLayout(log_box)
        self._log_view = QPlainTextEdit()
        self._log_view.setReadOnly(True)
        self._log_view.setStyleSheet("background:#0f172a; color:#e2e8f0; font-family:Consolas,monospace; font-size:12px;")
        llay.addWidget(self._log_view, 1)
        lay.addWidget(log_box, 5)
        return page

    def _build_summary_tab(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(10, 10, 10, 10)
        self._summary_table = QTableWidget(4, 3)
        self._summary_table.setHorizontalHeaderLabels(["Interface", "Status", "Live Info / Telemetry"])
        self._summary_table.verticalHeader().setVisible(False)
        self._summary_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._summary_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self._summary_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self._summary_table.setColumnWidth(1, 90)
        self._summary_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        for row, name in enumerate(("Ethernet (GE0/0/1)", "Demodulator 1 (Rx)", "Modulator (Tx)", "ODU Power / 10MHz")):
            self._summary_table.setItem(row, 0, QTableWidgetItem(name))
            self._summary_table.setItem(row, 1, QTableWidgetItem("OK"))
            self._summary_table.setItem(row, 2, QTableWidgetItem(""))
        lay.addWidget(self._summary_table, 1)
        return page

    def _build_demod_tab(self) -> QWidget:
        page = QWidget()
        row = QHBoxLayout(page)
        row.setContentsMargins(10, 10, 10, 10)
        row.setSpacing(12)

        cfg_box = QGroupBox("接收解调配置")
        form = QFormLayout(cfg_box)
        self._sp_rx_freq = QDoubleSpinBox()
        self._sp_rx_freq.setRange(950.0, 2150.0)
        self._sp_rx_freq.setValue(1250.0)
        self._sp_rx_freq.setSuffix(" MHz")
        self._sp_rx_freq.valueChanged.connect(self._on_cfg_changed)

        self._sp_sr = QDoubleSpinBox()
        self._sp_sr.setRange(0.5, 65.0)
        self._sp_sr.setValue(10.0)
        self._sp_sr.setSuffix(" Msps")
        self._sp_sr.valueChanged.connect(self._on_cfg_changed)

        self._cb_ro = QComboBox()
        self._cb_ro.addItem("20% (标准)", 0.20)
        self._cb_ro.addItem("5% (省带宽)", 0.05)
        self._cb_ro.currentIndexChanged.connect(self._on_cfg_changed)

        self._cb_acm = QComboBox()
        self._cb_acm.addItem("ON (自适应升降档)", True)
        self._cb_acm.addItem("OFF (固定档位)", False)
        self._cb_acm.currentIndexChanged.connect(self._on_cfg_changed)

        self._cb_manual_mod = QComboBox()
        for spec in MODCODS:
            self._cb_manual_mod.addItem(f"{spec.name} ({spec.thresh_db:.1f} dB)", spec.name)
        self._cb_manual_mod.setCurrentIndex(2)
        self._cb_manual_mod.setEnabled(False)
        self._cb_manual_mod.currentIndexChanged.connect(self._on_cfg_changed)

        form.addRow("Rx IF 频率:", self._sp_rx_freq)
        form.addRow("Symbol Rate:", self._sp_sr)
        form.addRow("Roll-off:", self._cb_ro)
        form.addRow("ACM:", self._cb_acm)
        form.addRow("固定 MODCOD:", self._cb_manual_mod)
        row.addWidget(cfg_box, 1)

        tel_box = QGroupBox("实时遥测")
        tel_form = QFormLayout(tel_box)
        self._dm_labels: dict[str, QLabel] = {}
        for key, title in (("lock", "锁定:"), ("esno", "Es/N0:"), ("cn0", "C/N0:"), ("modcod", "MODCOD:"), ("margin", "余量:"), ("offset", "频偏:"), ("bw", "带宽:"), ("rate", "净速率:")):
            lbl = QLabel("--")
            lbl.setStyleSheet("font-family: Consolas, monospace; font-weight: 600;")
            self._dm_labels[key] = lbl
            tel_form.addRow(title, lbl)
        row.addWidget(tel_box, 1)
        return page

    def _build_mod_tab(self) -> QWidget:
        page = QWidget()
        row = QHBoxLayout(page)
        row.setContentsMargins(10, 10, 10, 10)
        cfg_box = QGroupBox("发射调制配置")
        form = QFormLayout(cfg_box)
        self._chk_tx_on = QCheckBox("开启发射机 (Tx Enable)")
        self._chk_tx_on.setChecked(True)
        self._chk_tx_on.toggled.connect(self._on_cfg_changed)
        self._chk_cw = QCheckBox("Pure Carrier (CW 单载波)")
        self._chk_cw.toggled.connect(self._on_cfg_changed)
        self._sp_tx_freq = QDoubleSpinBox()
        self._sp_tx_freq.setRange(950.0, 1750.0)
        self._sp_tx_freq.setValue(1450.0)
        self._sp_tx_freq.setSuffix(" MHz")
        self._sp_tx_freq.valueChanged.connect(self._on_cfg_changed)
        self._sp_tx_lvl = QDoubleSpinBox()
        self._sp_tx_lvl.setRange(-45.0, -5.0)
        self._sp_tx_lvl.setValue(-15.0)
        self._sp_tx_lvl.setSuffix(" dBm")
        self._sp_tx_lvl.valueChanged.connect(self._on_cfg_changed)
        form.addRow(self._chk_tx_on)
        form.addRow(self._chk_cw)
        form.addRow("Tx IF 频率:", self._sp_tx_freq)
        form.addRow("Tx IF 电平:", self._sp_tx_lvl)
        row.addWidget(cfg_box, 1)

        info_box = QGroupBox("发信检查")
        ilay = QVBoxLayout(info_box)
        self._mod_advice = QLabel()
        self._mod_advice.setWordWrap(True)
        ilay.addWidget(self._mod_advice)
        ilay.addStretch(1)
        row.addWidget(info_box, 1)
        return page

    def _build_rf_tab(self) -> QWidget:
        page = QWidget()
        row = QHBoxLayout(page)
        row.setContentsMargins(10, 10, 10, 10)
        cfg_box = QGroupBox("ODU 馈电与 10 MHz 参考")
        form = QFormLayout(cfg_box)
        self._chk_lnb_dc = QCheckBox("LNB DC 馈电 (13.5V / 18V)")
        self._chk_lnb_dc.setChecked(True)
        self._chk_lnb_dc.toggled.connect(self._on_cfg_changed)
        self._chk_lnb_10m = QCheckBox("Rx 10 MHz 参考时钟")
        self._chk_lnb_10m.setChecked(True)
        self._chk_lnb_10m.toggled.connect(self._on_cfg_changed)
        self._chk_buc_pwr = QCheckBox("BUC 24V 供电与 10 MHz")
        self._chk_buc_pwr.setChecked(True)
        self._chk_buc_pwr.toggled.connect(self._on_cfg_changed)
        self._cb_band = QComboBox()
        self._cb_band.addItem("Ka 频段 (20 GHz)", "ka")
        self._cb_band.addItem("Ku 频段 (12 GHz)", "ku")
        self._cb_band.currentIndexChanged.connect(self._on_cfg_changed)
        form.addRow(self._chk_lnb_dc)
        form.addRow(self._chk_lnb_10m)
        form.addRow(self._chk_buc_pwr)
        form.addRow("工作频段:", self._cb_band)
        row.addWidget(cfg_box, 1)
        return page

    def _make_slider(self, lo: int, hi: int, val: int, init_text: str, slot):
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(lo, hi)
        slider.setValue(val)
        slider.valueChanged.connect(slot)
        return slider, QLabel(init_text)

    def _wrap_slider(self, title: str, slider: QSlider, val_label: QLabel) -> QFrame:
        box = QFrame()
        box.setStyleSheet("QFrame { background:#f7f9fc; border:1px solid #e2e8f0; border-radius:8px; }")
        lay = QVBoxLayout(box)
        lay.setContentsMargins(10, 6, 10, 6)
        top = QHBoxLayout()
        t = QLabel(title)
        t.setStyleSheet("border:none; background:transparent; font-size:12px; color:#334155;")
        val_label.setStyleSheet("border:none; background:transparent; font-family:Consolas,monospace; font-weight:600; font-size:12px;")
        top.addWidget(t)
        top.addStretch(1)
        top.addWidget(val_label)
        lay.addLayout(top)
        lay.addWidget(slider)
        return box

    def _append_log(self, level: str, msg: str) -> None:
        self._log_view.appendPlainText(f"[{datetime.now().strftime('%H:%M:%S')}] [{level}] {msg}")

    def _on_topology_changed(self, msg: str, is_err: bool) -> None:
        self._append_log("FAULT" if is_err else "INFO", f"eNSP: {msg}")
        self._refresh_ui()
        if is_err:
            self._diag_label.setText(f"提示：{msg}")

    def _select_stage(self, stage: int) -> None:
        self._append_log("INFO", apply_stage(self._state, stage))
        self._sync_controls()
        self.sections.setCurrentIndex({1: 0, 2: 2, 3: 3, 4: 4}[stage])
        self._refresh_ui()

    def _on_sat_mode_changed(self) -> None:
        self._state.sat_mode = str(self._cb_sat_mode.currentData())
        self._refresh_ui()

    def _on_env_changed(self) -> None:
        self._state.pointing_err_deg = self._sl_point.value() / 10.0
        self._state.eirp_dbw = self._sl_eirp.value() / 10.0
        self._state.rain_fade_db = self._sl_rain.value() / 10.0
        self._state.gt_dbk = self._sl_gt.value() / 10.0
        self._state.doppler_khz = float(self._sl_dop.value())
        self._refresh_ui()

    def _on_spec_changed(self) -> None:
        self._state.spec_center_mhz = self._sp_spec_cf.value()
        self._state.spec_span_mhz = float(self._cb_spec_span.currentData())
        self._refresh_ui()

    def _on_cfg_changed(self) -> None:
        cfg = self._state.cfg
        cfg.rx_freq_mhz = self._sp_rx_freq.value()
        cfg.symbol_rate_msps = self._sp_sr.value()
        cfg.rolloff = float(self._cb_ro.currentData())
        cfg.acm = bool(self._cb_acm.currentData())
        cfg.manual_modcod = str(self._cb_manual_mod.currentData())
        self._cb_manual_mod.setEnabled(not cfg.acm)
        cfg.tx_on = self._chk_tx_on.isChecked()
        cfg.cw_mode = self._chk_cw.isChecked()
        cfg.tx_freq_mhz = self._sp_tx_freq.value()
        cfg.tx_level_dbm = self._sp_tx_lvl.value()
        cfg.lnb_dc = self._chk_lnb_dc.isChecked()
        cfg.lnb_10m = self._chk_lnb_10m.isChecked()
        cfg.buc_pwr = self._chk_buc_pwr.isChecked()
        self._state.band = str(self._cb_band.currentData())
        self._unsaved_label.setVisible(True)
        self._refresh_ui()

    def _save_config(self) -> None:
        self._unsaved_label.setVisible(False)
        self._append_log("INFO", "SYSTEM: Configuration saved to Flash")

    def _apply_scene(self, scene: str) -> None:
        self._append_log("INFO" if scene == "normal" else "WARN", apply_scenario(self._state, scene))
        self._sync_controls()
        self._refresh_ui()

    def _sync_controls(self) -> None:
        st = self._state
        widgets = (self._sl_point, self._sl_eirp, self._sl_rain, self._sl_gt, self._sl_dop, self._sp_sr, self._sp_tx_lvl, self._chk_lnb_dc, self._chk_lnb_10m, self._chk_buc_pwr, self._chk_tx_on, self._cb_acm, self._cb_sat_mode)
        for w in widgets:
            w.blockSignals(True)
        self._sl_point.setValue(int(round(st.pointing_err_deg * 10)))
        self._sl_eirp.setValue(int(round(st.eirp_dbw * 10)))
        self._sl_rain.setValue(int(round(st.rain_fade_db * 10)))
        self._sl_gt.setValue(int(round(st.gt_dbk * 10)))
        self._sl_dop.setValue(int(round(st.doppler_khz)))
        self._sp_sr.setValue(st.cfg.symbol_rate_msps)
        self._sp_tx_lvl.setValue(st.cfg.tx_level_dbm)
        self._chk_lnb_dc.setChecked(st.cfg.lnb_dc)
        self._chk_lnb_10m.setChecked(st.cfg.lnb_10m)
        self._chk_buc_pwr.setChecked(st.cfg.buc_pwr)
        self._chk_tx_on.setChecked(st.cfg.tx_on)
        self._cb_acm.setCurrentIndex(0 if st.cfg.acm else 1)
        self._cb_manual_mod.setEnabled(not st.cfg.acm)
        self._cb_sat_mode.setCurrentIndex({"off": 0, "cw": 1, "carrier": 2}[st.sat_mode])
        for w in widgets:
            w.blockSignals(False)

    def _run_ping_test(self) -> None:
        m = compute_uhp_metrics(self._state)
        lines = ["\nC:\\SkyOps-PC> ping 10.20.0.1 -n 4"]
        if m.biz_ok:
            rtts = [m.rtt_ms + random.uniform(-2.0, 2.5) for _ in range(4)]
            for r in rtts:
                lines.append(f"来自 10.20.0.1 的回复: 字节=32 时间={r:.1f}ms TTL=62")
            lines.append(f"统计: 已发送=4, 已接收=4, 丢失=0 (0%), 平均往返={sum(rtts)/4:.1f}ms")
        else:
            lines.extend(["请求超时。Request timed out."] * 4)
            lines.append(f"诊断: {m.biz_reason}")
        self._term_view.appendPlainText("\n".join(lines))

    def _run_iperf_test(self) -> None:
        m = compute_uhp_metrics(self._state)
        lines = ["\nC:\\SkyOps-PC> iperf3 -c 10.20.0.1 -t 5"]
        if m.biz_ok and m.active_modcod:
            bw = m.iperf_mbps
            lines.append(f"[  5] 0.00-5.00 sec   {bw*5/8:.1f} MBytes   {bw:.1f} Mbits/sec   {m.active_modcod.name}")
        else:
            lines.append(f"iperf3: error ({m.biz_reason})")
        self._term_view.appendPlainText("\n".join(lines))

    def _set_status_cell(self, row: int, text: str, kind: str) -> None:
        item = self._summary_table.item(row, 1)
        item.setText(text)
        item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        item.setBackground(QColor("#22c55e" if kind == "OK" else ("#f59e0b" if kind == "WARN" else "#ef4444")))
        item.setForeground(QColor("#ffffff"))

    def _refresh_ui(self) -> None:
        st = self._state
        m = compute_uhp_metrics(st)
        for stg, btn in self._stage_btns.items():
            btn.setChecked(st.stage == stg)

        self._lbl_point.setText(f"{st.pointing_err_deg:.1f}° (-{m.pointing_loss_db:.1f} dB)")
        self._lbl_eirp.setText(f"{st.eirp_dbw:.1f} dBW")
        self._lbl_rain.setText(f"{st.rain_fade_db:.1f} dB")
        self._lbl_gt.setText(f"{st.gt_dbk:.1f} dB/K")
        self._lbl_dop.setText(f"{st.doppler_khz:+.1f} kHz")

        if m.locked and m.active_modcod:
            self._lock_badge.setText(f"LOCK · {m.active_modcod.name}")
            self._lock_badge.setStyleSheet("background:#dcfce7; color:#166534; border:1px solid #86efac; border-radius:6px; padding:4px 8px; font-weight:600;")
            self._quick_metrics.setText(f"Es/N0: {m.esno_db:.1f} dB | 业务: {'畅通' if m.biz_ok else '中断'}")
        elif st.sat_mode == "cw" and m.spec_has_signal:
            self._lock_badge.setText("CW 单音")
            self._lock_badge.setStyleSheet("background:#e0f2fe; color:#075985; border:1px solid #7dd3fc; border-radius:6px; padding:4px 8px; font-weight:600;")
            self._quick_metrics.setText(f"单音峰值: +{m.cw_snr_db:.1f} dB")
        else:
            self._lock_badge.setText("UNLOCK 失锁")
            self._lock_badge.setStyleSheet("background:#fee2e2; color:#991b1b; border:1px solid #fca5a5; border-radius:6px; padding:4px 8px; font-weight:600;")
            self._quick_metrics.setText("Es/N0: -- | 业务: 中断")

        self._ensp_canvas.update_state(st, m)
        self._front_panel.update_state(m, st)
        self._spectrum.update_state(st, m)

        self._diag_label.setText(
            f"画布设备 {len(st.placed_devices)}/7 台  |  已连线 {len(st.connections)} 条  |  "
            + (f"全链路畅通（{m.active_modcod.name}, ~{m.iperf_mbps:.1f} Mbps）" if (m.biz_ok and m.active_modcod) else f"诊断：{m.biz_reason}")
        )
        self._formula_lbl.setText(
            f"链路预算: EIRP {st.eirp_dbw:.1f} - 路损 {m.fspl_db:.1f} - 雨衰 {st.rain_fade_db:.1f} - 指向 {m.pointing_loss_db:.1f} + G/T {st.gt_dbk:.1f} - SR {m.sr_dbhz:.1f} + 226.1 = {m.raw_esno_db:.1f} dB"
        )
        for row, spec in enumerate(MODCODS):
            is_cur = bool(m.locked and m.active_modcod and m.active_modcod.name == spec.name)
            ok = (st.sat_mode == "carrier") and (not m.rx_fault) and (m.raw_esno_db >= spec.thresh_db)
            self._modcod_table.item(row, 3).setText("当前锁定" if is_cur else ("可支持" if ok else "低于门限"))
            for col in range(4):
                it = self._modcod_table.item(row, col)
                it.setBackground(QColor("#dbeafe") if is_cur else QColor("#ffffff"))
                it.setForeground(QColor("#1e40af") if is_cur else (QColor("#166534") if ok else QColor("#94a3b8")))

        self._spec_caption.setText(
            f"频谱状态：{'单音 CW (+' + f'{m.cw_snr_db:.1f}' + ' dB)' if st.sat_mode == 'cw' else f'调制载波 C/N {m.raw_esno_db:.1f} dB · BW {m.occupied_bw_mhz:.1f} MHz'}"
            if m.spec_has_signal else "频谱状态：无信号（仅底噪，请检查射频同轴与供电）"
        )

        self._offline_banner.setVisible(not m.lan_ok)
        self._tabs.setEnabled(m.lan_ok)
        self._set_status_cell(0, "OK" if m.lan_ok else "Fault", "OK" if m.lan_ok else "FAULT")
        self._set_status_cell(1, "OK" if m.locked else "Fault", "OK" if m.locked else "FAULT")
        self._set_status_cell(2, m.tx_status if m.tx_status != "FAULT" else "Fault", m.tx_status)
        odu_ok = m.lnb_clock_ok and st.cfg.buc_pwr and not st.wires.swapped and not st.wires.splitter_dc_wrong
        self._set_status_cell(3, "OK" if odu_ok else "Fault", "OK" if odu_ok else "FAULT")

        self._summary_table.item(0, 2).setText("1000 Mbps · 网口连通" if m.lan_ok else "网口未连通")
        self._summary_table.item(1, 2).setText(f"LOCK · {m.esno_db:.1f} dB · {m.active_modcod.name}" if (m.locked and m.active_modcod) else f"UNLOCK · {m.rx_fault}")
        self._summary_table.item(2, 2).setText(f"TX ON · {st.cfg.tx_level_dbm:.1f} dBm" if st.cfg.tx_on else "TX OFF")
        self._summary_table.item(3, 2).setText(f"LNB: {'18V' if st.cfg.lnb_dc else 'OFF'} · 功分DC: {'正常' if not st.wires.splitter_dc_wrong else '错口'} · BUC: {'ON' if st.cfg.buc_pwr else 'OFF'}")

        self._dm_labels["lock"].setText("LOCKED" if m.locked else "UNLOCKED")
        self._dm_labels["esno"].setText("NO SIGNAL" if m.esno_db < -50 else f"{m.esno_db:.1f} dB")
        self._dm_labels["cn0"].setText(f"{m.cn0_dbhz:.1f} dBHz")
        self._dm_labels["modcod"].setText(m.active_modcod.name if (m.locked and m.active_modcod) else "UNLOCK")
        self._dm_labels["margin"].setText(f"+{m.margin_db:.1f} dB" if m.locked else "--")
        self._dm_labels["offset"].setText(f"{m.eff_offset_khz:+.1f} kHz")
        self._dm_labels["bw"].setText(f"{m.occupied_bw_mhz:.1f} MHz")
        self._dm_labels["rate"].setText(f"{m.rate_mbps:.1f} Mbps")

        self._mod_advice.setText(f"异常提醒：{m.tx_warn}。" if m.tx_warn else f"发信电平 {st.cfg.tx_level_dbm:.1f} dBm 正常。")
        self._biz_status_lbl.setText(f"状态：{'端到端业务畅通' if m.biz_ok else '业务中断 — ' + m.biz_reason}")
        self._biz_status_lbl.setStyleSheet(f"font-weight:600; color:{'#166534' if m.biz_ok else '#991b1b'};")

        if m.locked != self._last_lock:
            self._append_log("INFO" if m.locked else "FAULT", f"DEMOD1: {'LOCKED' if m.locked else 'UNLOCKED — ' + str(m.rx_fault)}")
            self._last_lock = m.locked
        elif m.locked and m.active_modcod and m.active_modcod.name != self._last_modcod:
            self._append_log("WARN", f"DEMOD1: ACM switched {self._last_modcod} -> {m.active_modcod.name}")
            self._last_modcod = m.active_modcod.name
