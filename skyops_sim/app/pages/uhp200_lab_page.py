"""UHP-200 两地对称全链路实操台（左 A 站相控阵 ↔ 顶部 MEO 卫星 ↔ 右 B 站抛物面 · 横平竖直零交叉走线）。"""

from __future__ import annotations

from datetime import datetime
import math
from pathlib import Path
import random

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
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
    MODCODS,
    DualSiteMetrics,
    SiteConfig,
    SiteMetrics,
    UhpLabState,
    apply_scenario,
    apply_stage,
    compute_dual_metrics,
)


def _asset_pixmap(name: str) -> QPixmap:
    path = Path(__file__).resolve().parents[2] / "assets" / "uhp_lab" / name
    return QPixmap(str(path)) if path.exists() else QPixmap()


def _draw_plug(p: QPainter, pos: QPointF, angle_deg: float, kind: str, ok: bool) -> None:
    """在正交连线端点绘制精致小巧的物理接头（电源头 / 金色SMA同轴头 / RJ-45水晶头 / 调试头）。"""
    p.save()
    p.translate(pos)
    p.rotate(angle_deg)
    if kind == "pwr":
        p.setPen(QPen(QColor("#7f1d1d"), 0.9))
        p.setBrush(QColor("#dc2626") if ok else QColor("#94a3b8"))
        p.drawRoundedRect(QRectF(-7, -3.5, 7, 7), 1.5, 1.5)
    elif kind == "coax":
        p.setPen(QPen(QColor("#92400e"), 0.9))
        p.setBrush(QColor("#f59e0b") if ok else QColor("#94a3b8"))
        p.drawRoundedRect(QRectF(-7, -3.5, 7, 7), 1.2, 1.2)
    elif kind == "eth":
        p.setPen(QPen(QColor("#1d4ed8"), 0.9))
        p.setBrush(QColor("#60a5fa") if ok else QColor("#94a3b8"))
        p.drawRoundedRect(QRectF(-7, -3.5, 7, 7), 1.2, 1.2)
    else:
        p.setPen(QPen(QColor("#5b21b6"), 0.9))
        p.setBrush(QColor("#a78bfa") if ok else QColor("#94a3b8"))
        p.drawRoundedRect(QRectF(-7, -3.5, 7, 7), 1.2, 1.2)
    p.restore()


class DualSiteTopologyWidget(QWidget):
    """两地对称全链路拓扑画布：顶部中轨卫星 + 左 A 站(相控阵) + 右 B 站(抛物面)，全部 90° 正交零交叉走线。"""

    wire_toggled = Signal(str, str)       # (site_key "A"|"B", wire_attr)
    device_clicked = Signal(str, str)     # (site_key, device_type)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(460)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._state = UhpLabState()
        self._metrics = compute_dual_metrics(self._state)
        self._wire_hits: list[tuple[str, str, QRectF]] = []
        self._dev_hits: list[tuple[str, str, QRectF]] = []
        self._pixmaps = {
            "satellite": _asset_pixmap("satellite.png"),
            "phased_array": _asset_pixmap("phased_array.png"),
            "parabolic": _asset_pixmap("antenna.png"),
            "spectrum": _asset_pixmap("spectrum_analyzer.png"),
            "uhp200": _asset_pixmap("uhp200.png"),
            "router": _asset_pixmap("router.png"),
            "laptop": _asset_pixmap("laptop.png"),
        }

    def update_state(self, state: UhpLabState, metrics: DualSiteMetrics) -> None:
        self._state = state
        self._metrics = metrics
        self.update()

    def mousePressEvent(self, event) -> None:
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        pos = event.position()
        for site_key, dev_type, rect in self._dev_hits:
            if rect.contains(pos):
                self.device_clicked.emit(site_key, dev_type)
                return

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        w, h = float(self.width()), float(self.height())

        # Clean crisp background
        p.setPen(QPen(QColor("#dde4ec"), 1))
        p.setBrush(QColor("#ffffff"))
        p.drawRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), 10, 10)

        st = self._state
        dm = self._metrics
        self._wire_hits.clear()
        self._dev_hits.clear()

        # ------------------------------------------------------------------
        # 1. Site A (Left) & Site B (Right) Geographic Zone Frames
        # ------------------------------------------------------------------
        zone_top = h * 0.255
        zone_h = h * 0.72
        zone_a = QRectF(w * 0.015, zone_top, w * 0.47, zone_h)
        zone_b = QRectF(w * 0.515, zone_top, w * 0.47, zone_h)

        p.setPen(QPen(QColor("#bfdbfe"), 1.3, Qt.PenStyle.DashLine))
        p.setBrush(QColor("#f8fbff"))
        p.drawRoundedRect(zone_a, 10, 10)
        p.setPen(QColor("#1e40af"))
        p.setFont(QFont("Microsoft YaHei UI", 9, QFont.Weight.Bold))
        p.drawText(zone_a.adjusted(12, 6, -8, 0), Qt.AlignmentFlag.AlignTop, "A 站 · 远端 / 船载测试站（相控阵）")

        p.setPen(QPen(QColor("#bbf7d0"), 1.3, Qt.PenStyle.DashLine))
        p.setBrush(QColor("#f7fdf9"))
        p.drawRoundedRect(zone_b, 10, 10)
        p.setPen(QColor("#166534"))
        p.drawText(zone_b.adjusted(12, 6, -8, 0), Qt.AlignmentFlag.AlignTop, "B 站 · 地面信关站（抛物面）")

        # ------------------------------------------------------------------
        # 2. Top Center: MEO Satellite
        # ------------------------------------------------------------------
        sat_w, sat_h = min(148.0, w * 0.14), h * 0.195
        r_sat = QRectF(w * 0.5 - sat_w / 2, h * 0.02, sat_w, sat_h)
        self._draw_device(p, r_sat, "satellite", "MEO 中轨卫星", {"off": "未发信号", "cw": "单音 CW", "carrier": "双向载波"}[st.sat_mode], st.sat_mode != "off")
        self._dev_hits.append(("S", "satellite", r_sat))

        # ------------------------------------------------------------------
        # 3. Device Geometry (Strict Symmetrical Grid, Zero Crossings)
        # ------------------------------------------------------------------
        card_w = min(116.0, w * 0.112)
        card_h = min(84.0, h * 0.175)
        y1 = zone_top + zone_h * 0.18
        y2 = zone_top + zone_h * 0.51
        y3 = zone_top + zone_h * 0.83

        def mk_rect(cx: float, cy: float) -> QRectF:
            return QRectF(cx - card_w / 2, cy - card_h / 2, card_w, card_h)

        # Site A nodes
        ax_pwr = zone_a.left() + 26.0
        ax_main = zone_a.left() + zone_a.width() * 0.40
        ax_side = zone_a.left() + zone_a.width() * 0.80
        r_a_ant = mk_rect(ax_main, y1)
        r_a_uhp = mk_rect(ax_main, y2)
        r_a_rtr = mk_rect(ax_main, y3)
        r_a_spec = mk_rect(ax_side, y1)
        r_a_pc = mk_rect(ax_side, y3)

        # Site B nodes (mirror)
        bx_pwr = zone_b.right() - 26.0
        bx_main = zone_b.right() - zone_b.width() * 0.40
        bx_side = zone_b.right() - zone_b.width() * 0.80
        r_b_ant = mk_rect(bx_main, y1)
        r_b_uhp = mk_rect(bx_main, y2)
        r_b_rtr = mk_rect(bx_main, y3)
        r_b_pc = mk_rect(bx_side, y3)

        # ------------------------------------------------------------------
        # 4. RF Beams: Satellite <-> Site A Antenna & Site B Antenna
        # ------------------------------------------------------------------
        rf_active = st.sat_mode != "off"
        rf_col = QColor("#2563eb") if rf_active else QColor("#cbd5e1")
        for target_r, lbl in ((r_a_ant, f"A↔星 ({st.sat_mode.upper()})"), (r_b_ant, f"星↔B ({st.sat_mode.upper()})")):
            p1 = QPointF(r_sat.left() + 18 if target_r == r_a_ant else r_sat.right() - 18, r_sat.bottom())
            p2 = QPointF(target_r.center().x(), target_r.top())
            p.setPen(QPen(rf_col, 2.2, Qt.PenStyle.DashLine))
            p.drawLine(p1, p2)
            mid = QPointF(p1.x() + (p2.x() - p1.x()) * 0.44, p1.y() + (p2.y() - p1.y()) * 0.36)
            pill = QRectF(mid.x() - 44, mid.y() - 9, 88, 18)
            p.setPen(QPen(QColor("#93c5fd"), 0.9))
            p.setBrush(QColor("#eff6ff"))
            p.drawRoundedRect(pill, 9, 9)
            p.setPen(QColor("#1d4ed8") if rf_active else QColor("#64748b"))
            p.setFont(QFont("Consolas", 7.8, QFont.Weight.Bold))
            p.drawText(pill, Qt.AlignmentFlag.AlignCenter, lbl)

        # ------------------------------------------------------------------
        # 5. Helper to draw clickable 90° orthogonal cables with plugs
        # ------------------------------------------------------------------
        def draw_ortho(
            site_key: str,
            wire_attr: str,
            pts: list[QPointF],
            kind: str,
            on: bool,
            label: str,
            label_pt: QPointF,
        ) -> None:
            base_cols = {
                "pwr": QColor("#dc2626"),
                "coax": QColor("#15803d"),
                "eth": QColor("#2563eb"),
                "debug": QColor("#7c3aed"),
            }
            col = base_cols[kind] if on else QColor("#ef4444")
            pen = QPen(col, 2.6 if kind in ("coax", "pwr") else 2.2)
            if not on:
                pen.setStyle(Qt.PenStyle.DashLine)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            path = QPainterPath(pts[0])
            for pt in pts[1:]:
                path.lineTo(pt)
            p.drawPath(path)

            # Plugs at both ends
            if len(pts) >= 2:
                a0 = math.degrees(math.atan2(pts[0].y() - pts[1].y(), pts[0].x() - pts[1].x()))
                a1 = math.degrees(math.atan2(pts[-1].y() - pts[-2].y(), pts[-1].x() - pts[-2].x()))
                _draw_plug(p, pts[0], a0, kind, on)
                _draw_plug(p, pts[-1], a1, kind, on)

            tw = max(44.0, len(label) * 7.8 + 12.0)
            lr = QRectF(label_pt.x() - tw / 2, label_pt.y() - 9, tw, 18)
            self._wire_hits.append((site_key, wire_attr, lr.adjusted(-6, -4, 6, 4)))
            p.setPen(QPen(col, 1.0))
            p.setBrush(QColor("#ffffff") if on else QColor("#fef2f2"))
            p.drawRoundedRect(lr, 8, 8)
            p.setPen(col)
            p.setFont(QFont("Microsoft YaHei UI", 7.4, QFont.Weight.Bold))
            p.drawText(lr, Qt.AlignmentFlag.AlignCenter, label if on else f"{label}×")

        # ------------------------------------------------------------------
        # 6. Draw Local Power Rails (Left edge of A, Right edge of B)
        # ------------------------------------------------------------------
        for px, top_y, bot_y, txt in ((ax_pwr, y1, y3, "A供电"), (bx_pwr, y1, y3, "B供电")):
            p.setPen(QPen(QColor("#dc2626"), 3.2))
            p.drawLine(QPointF(px, top_y), QPointF(px, bot_y))
            pr = QRectF(px - 20, top_y - 24, 40, 18)
            p.setPen(QPen(QColor("#fca5a5"), 1))
            p.setBrush(QColor("#fff1f2"))
            p.drawRoundedRect(pr, 5, 5)
            p.setPen(QColor("#991b1b"))
            p.setFont(QFont("Microsoft YaHei UI", 7.5, QFont.Weight.Bold))
            p.drawText(pr, Qt.AlignmentFlag.AlignCenter, txt)

        # ------------------------------------------------------------------
        # 7. Site A Orthogonal Wires (Zero Crossings!)
        # ------------------------------------------------------------------
        wa = st.site_a.wires
        # Power stubs (left -> main col)
        draw_ortho("A", "ant_pwr", [QPointF(ax_pwr, y1), QPointF(r_a_ant.left(), y1)], "pwr", wa.ant_pwr, "电源", QPointF((ax_pwr + r_a_ant.left()) / 2, y1))
        draw_ortho("A", "uhp_pwr", [QPointF(ax_pwr, y2), QPointF(r_a_uhp.left(), y2)], "pwr", wa.uhp_pwr, "24V", QPointF((ax_pwr + r_a_uhp.left()) / 2, y2))
        draw_ortho("A", "rtr_pwr", [QPointF(ax_pwr, y3), QPointF(r_a_rtr.left(), y3)], "pwr", wa.rtr_pwr, "电源", QPointF((ax_pwr + r_a_rtr.left()) / 2, y3))

        def draw_port_tag(pt: QPointF, text: str, col: QColor) -> None:
            tw = max(46.0, len(text) * 8.2 + 10.0)
            tr = QRectF(pt.x() - tw / 2, pt.y() - 8, tw, 16)
            p.setPen(QPen(col, 0.9))
            p.setBrush(QColor("#ffffff"))
            p.drawRoundedRect(tr, 6, 6)
            p.setPen(col)
            p.setFont(QFont("Microsoft YaHei UI", 7.0, QFont.Weight.Bold))
            p.drawText(tr, Qt.AlignmentFlag.AlignCenter, text)

        # Rx & Tx Coax (parallel vertical between Ant and UHP, labeled at both ends)
        rx_x_a = ax_main - 28.0
        tx_x_a = ax_main + 28.0
        mid_y12 = (r_a_ant.bottom() + r_a_uhp.top()) / 2
        draw_ortho("A", "rx_coax", [QPointF(rx_x_a, r_a_ant.bottom()), QPointF(rx_x_a, r_a_uhp.top())], "coax", wa.rx_coax and not wa.swapped, "↓", QPointF(rx_x_a, mid_y12))
        draw_ortho("A", "tx_coax", [QPointF(tx_x_a, r_a_uhp.top()), QPointF(tx_x_a, r_a_ant.bottom())], "coax", wa.tx_coax and not wa.swapped, "↑", QPointF(tx_x_a, mid_y12))
        draw_port_tag(QPointF(rx_x_a - 24, r_a_ant.bottom() + 10), "天线收 Rx", QColor("#15803d"))
        draw_port_tag(QPointF(rx_x_a - 24, r_a_uhp.top() - 10), "基带收 Rx", QColor("#15803d"))
        draw_port_tag(QPointF(tx_x_a + 24, r_a_ant.bottom() + 10), "天线发 Tx", QColor("#b45309"))
        draw_port_tag(QPointF(tx_x_a + 24, r_a_uhp.top() - 10), "基带发 Tx", QColor("#b45309"))

        # Spectrum tap (horizontal right from Ant -> Spectrum)
        draw_ortho("A", "spec_tap", [QPointF(r_a_ant.right(), y1), QPointF(r_a_spec.left(), y1)], "coax", wa.spec_tap, "功分监测", QPointF((r_a_ant.right() + r_a_spec.left()) / 2, y1))

        # Antenna Debug wire (clean orthogonal channel at x = mid between main & side, clear of Spectrum & PC)
        dbg_x_a = (r_a_uhp.right() + r_a_pc.left()) / 2 + 4.0
        draw_ortho(
            "A",
            "ant_debug",
            [
                QPointF(r_a_ant.right(), y1 + 22),
                QPointF(dbg_x_a, y1 + 22),
                QPointF(dbg_x_a, y3 - 20),
                QPointF(r_a_rtr.right(), y3 - 20),
            ],
            "debug",
            wa.ant_debug,
            "调试线",
            QPointF(dbg_x_a, y2),
        )

        # UHP -> Router & Router -> PC (Ethernet)
        mid_y23 = (r_a_uhp.bottom() + r_a_rtr.top()) / 2
        draw_ortho("A", "uhp_to_rtr", [QPointF(ax_main, r_a_uhp.bottom()), QPointF(ax_main, r_a_rtr.top())], "eth", wa.uhp_to_rtr, "网线", QPointF(ax_main, mid_y23))
        draw_ortho("A", "rtr_to_pc", [QPointF(r_a_rtr.right(), y3 + 6), QPointF(r_a_pc.left(), y3 + 6)], "eth", wa.rtr_to_pc, "网线", QPointF((r_a_rtr.right() + r_a_pc.left()) / 2, y3 + 6))

        # ------------------------------------------------------------------
        # 8. Site B Orthogonal Wires (Perfect Mirror, Zero Crossings!)
        # ------------------------------------------------------------------
        wb = st.site_b.wires
        draw_ortho("B", "ant_pwr", [QPointF(bx_pwr, y1), QPointF(r_b_ant.right(), y1)], "pwr", wb.ant_pwr, "电源", QPointF((bx_pwr + r_b_ant.right()) / 2, y1))
        draw_ortho("B", "uhp_pwr", [QPointF(bx_pwr, y2), QPointF(r_b_uhp.right(), y2)], "pwr", wb.uhp_pwr, "24V", QPointF((bx_pwr + r_b_uhp.right()) / 2, y2))
        draw_ortho("B", "rtr_pwr", [QPointF(bx_pwr, y3), QPointF(r_b_rtr.right(), y3)], "pwr", wb.rtr_pwr, "电源", QPointF((bx_pwr + r_b_rtr.right()) / 2, y3))

        rx_x_b = bx_main - 28.0
        tx_x_b = bx_main + 28.0
        draw_ortho("B", "rx_coax", [QPointF(rx_x_b, r_b_ant.bottom()), QPointF(rx_x_b, r_b_uhp.top())], "coax", wb.rx_coax and not wb.swapped, "↓", QPointF(rx_x_b, mid_y12))
        draw_ortho("B", "tx_coax", [QPointF(tx_x_b, r_b_uhp.top()), QPointF(tx_x_b, r_b_ant.bottom())], "coax", wb.tx_coax and not wb.swapped, "↑", QPointF(tx_x_b, mid_y12))
        draw_port_tag(QPointF(rx_x_b - 24, r_b_ant.bottom() + 10), "天线收 Rx", QColor("#15803d"))
        draw_port_tag(QPointF(rx_x_b - 24, r_b_uhp.top() - 10), "基带收 Rx", QColor("#15803d"))
        draw_port_tag(QPointF(tx_x_b + 24, r_b_ant.bottom() + 10), "天线发 Tx", QColor("#b45309"))
        draw_port_tag(QPointF(tx_x_b + 24, r_b_uhp.top() - 10), "基带发 Tx", QColor("#b45309"))

        dbg_x_b = (r_b_pc.right() + r_b_uhp.left()) / 2 - 4.0
        draw_ortho(
            "B",
            "ant_debug",
            [
                QPointF(r_b_ant.left(), y1 + 22),
                QPointF(dbg_x_b, y1 + 22),
                QPointF(dbg_x_b, y3 - 20),
                QPointF(r_b_rtr.left(), y3 - 20),
            ],
            "debug",
            wb.ant_debug,
            "ACU调试",
            QPointF(dbg_x_b, y2),
        )

        draw_ortho("B", "uhp_to_rtr", [QPointF(bx_main, r_b_uhp.bottom()), QPointF(bx_main, r_b_rtr.top())], "eth", wb.uhp_to_rtr, "网线", QPointF(bx_main, mid_y23))
        draw_ortho("B", "rtr_to_pc", [QPointF(r_b_rtr.left(), y3 + 6), QPointF(r_b_pc.right(), y3 + 6)], "eth", wb.rtr_to_pc, "网线", QPointF((r_b_rtr.left() + r_b_pc.right()) / 2, y3 + 6))

        # ------------------------------------------------------------------
        # 9. Draw All Device Cards on Top
        # ------------------------------------------------------------------
        ma, mb = dm.a, dm.b
        self._draw_device(p, r_a_ant, "phased_array", "相控阵天线 (A)", f"偏差 {st.site_a.pointing_err_deg:.1f}°", ma.ant_ok)
        self._draw_device(p, r_a_uhp, "uhp200", "UHP-200 (A)", f"LOCK {ma.esno_db:.1f}dB" if ma.locked else "UNLOCK", ma.locked and ma.tx_status == "OK")
        self._draw_device(p, r_a_rtr, "router", "路由器 (A)", "转发正常" if ma.lan_ok else "断电/断网", ma.lan_ok)
        self._draw_device(p, r_a_spec, "spectrum", "台式频谱仪", "有信号" if dm.spec_has_signal else "底噪", dm.spec_has_signal)
        self._draw_device(p, r_a_pc, "laptop", "测试电脑 A", f"{dm.iperf_ba_mbps:.1f} Mbps" if dm.biz_ok else "未通业务", dm.biz_ok)

        self._draw_device(p, r_b_ant, "parabolic", "抛物面天线 (B)", f"偏差 {st.site_b.pointing_err_deg:.1f}°", mb.ant_ok)
        self._draw_device(p, r_b_uhp, "uhp200", "UHP-200 (B)", f"LOCK {mb.esno_db:.1f}dB" if mb.locked else "UNLOCK", mb.locked and mb.tx_status == "OK")
        self._draw_device(p, r_b_rtr, "router", "路由器 (B)", "转发正常" if mb.lan_ok else "断电/断网", mb.lan_ok)
        self._draw_device(p, r_b_pc, "laptop", "测试电脑 B", f"{dm.iperf_ab_mbps:.1f} Mbps" if dm.biz_ok else "未通业务", dm.biz_ok)

        for site_key, dev_t, rr in (
            ("A", "antenna", r_a_ant), ("A", "uhp200", r_a_uhp), ("A", "router", r_a_rtr), ("A", "spectrum", r_a_spec), ("A", "laptop", r_a_pc),
            ("B", "antenna", r_b_ant), ("B", "uhp200", r_b_uhp), ("B", "router", r_b_rtr), ("B", "laptop", r_b_pc),
        ):
            self._dev_hits.append((site_key, dev_t, rr))

    def _draw_device(self, p: QPainter, rect: QRectF, img_key: str, title: str, sub: str, ok: bool) -> None:
        p.setPen(QPen(QColor("#94a3b8") if ok else QColor("#ef4444"), 1.3 if not ok else 1.1))
        p.setBrush(QColor("#ffffff"))
        p.drawRoundedRect(rect, 8, 8)

        pm = self._pixmaps.get(img_key)
        img_h = rect.height() * 0.56
        if pm and not pm.isNull():
            ir = QRectF(rect.left() + 6, rect.top() + 4, rect.width() - 12, img_h)
            sc = pm.scaled(int(ir.width()), int(ir.height()), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            p.drawPixmap(QPointF(ir.center().x() - sc.width() / 2, ir.center().y() - sc.height() / 2), sc)

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#22c55e") if ok else QColor("#ef4444"))
        p.drawEllipse(QPointF(rect.right() - 8, rect.top() + 8), 3.6, 3.6)

        ty = rect.top() + img_h + 5
        p.setPen(QColor("#0f172a"))
        p.setFont(QFont("Microsoft YaHei UI", 8.2, QFont.Weight.Bold))
        p.drawText(QRectF(rect.left() + 2, ty, rect.width() - 4, 15), Qt.AlignmentFlag.AlignCenter, title)
        p.setPen(QColor("#059669") if ok else QColor("#dc2626"))
        p.setFont(QFont("Consolas", 7.4))
        p.drawText(QRectF(rect.left() + 2, ty + 14, rect.width() - 4, 14), Qt.AlignmentFlag.AlignCenter, sub)


class UhpFrontPanelWidget(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(102)
        self._title = "UHP-200 (A站 · 相控阵端)"
        self._leds = {"SYSTEM": "green", "ERROR": "off", "LOCK": "green", "RX1": "green", "RX2": "off", "TX": "green"}

    def update_state(self, m: SiteMetrics, site: SiteConfig) -> None:
        self._title = f"UHP-200 COMPACT  ·  {site.name}"
        self._leds["SYSTEM"] = "green" if m.uhp_pwr_ok else "off"
        self._leds["ERROR"] = "off" if not m.uhp_pwr_ok else ("red" if (not m.locked or m.tx_status == "FAULT") else ("amber" if m.tx_status == "WARN" else "off"))
        self._leds["LOCK"] = "green" if m.locked else "off"
        self._leds["RX1"] = "green" if (m.uhp_pwr_ok and m.rx_wire_ok and m.lnb_powered) else "off"
        self._leds["RX2"] = "off"
        self._leds["TX"] = "green" if (m.uhp_pwr_ok and m.tx_status == "OK") else ("amber" if (m.uhp_pwr_ok and m.tx_status == "WARN" and site.tx_on) else "off")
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
        p.setFont(QFont("Microsoft YaHei UI", 9.5, QFont.Weight.DemiBold))
        p.drawText(r.left() + 14, r.top() + 24, self._title)

        led_box = QRectF(r.left() + 14, r.top() + 36, r.width() - 28, 52)
        p.setPen(QPen(QColor("#334155"), 1))
        p.setBrush(QColor("#0f172a"))
        p.drawRoundedRect(led_box, 7, 7)

        names = ("SYSTEM", "ERROR", "LOCK", "RX1", "RX2", "TX")
        colors = {"green": QColor("#22c55e"), "red": QColor("#ef4444"), "amber": QColor("#f59e0b"), "off": QColor("#374151")}
        step = led_box.width() / len(names)
        for i, name in enumerate(names):
            cx = led_box.left() + step * (i + 0.5)
            cy = led_box.top() + 18
            col = colors[self._leds[name]]
            if self._leds[name] != "off":
                glow = QColor(col)
                glow.setAlpha(90)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(glow)
                p.drawEllipse(QPointF(cx, cy), 8.5, 8.5)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(col)
            p.drawEllipse(QPointF(cx, cy), 4.6, 4.6)
            p.setPen(QColor("#cbd5e1"))
            p.setFont(QFont("Consolas", 8.2))
            p.drawText(QRectF(cx - 28, cy + 11, 56, 18), Qt.AlignmentFlag.AlignCenter, name)


class SpectrumAnalyzerWidget(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(270)
        self._state = UhpLabState()
        self._metrics = compute_dual_metrics(self._state)

    def update_state(self, state: UhpLabState, metrics: DualSiteMetrics) -> None:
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

        dm, st = self._metrics, self._state
        ma = dm.a
        noise_y = h * 0.82
        sig_freq = st.site_a.rx_freq_mhz + ma.eff_offset_khz / 1000.0
        span = max(1.0, st.spec_span_mhz)
        cx = w * (0.5 + (sig_freq - st.spec_center_mhz) / span)

        path = QPainterPath()
        peak_x, peak_y = cx, noise_y
        for xi in range(0, int(w) + 1, 2):
            x = float(xi)
            y = noise_y + (math.sin(x * 0.31) + math.cos(x * 0.87)) * 1.5
            if dm.spec_has_signal:
                if st.sat_mode == "cw":
                    spike_h = min(h * 0.68, max(8.0, ma.cw_snr_db * (h * 0.015)))
                    dx = abs(x - cx)
                    y -= spike_h * math.exp(-(dx * dx) / 14.0)
                elif st.sat_mode == "carrier":
                    carrier_h = min(h * 0.60, max(0.0, ma.raw_esno_db + 3.0) * (h * 0.032))
                    half_bw = max(12.0, (ma.occupied_bw_mhz / span) * w * 0.5)
                    dx = abs(x - cx)
                    if dx < half_bw * 1.25:
                        y -= carrier_h / (1.0 + math.pow(dx / max(1.0, half_bw * 0.82), 10))
            if y < peak_y:
                peak_y, peak_x = y, x
            path.moveTo(x, y) if xi == 0 else path.lineTo(x, y)

        trace_col = QColor("#f87171") if not dm.spec_has_signal else (QColor("#38bdf8") if st.sat_mode == "cw" else (QColor("#34d399") if ma.locked else QColor("#fbbf24")))
        p.setPen(QPen(trace_col, 2.2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)

        if dm.spec_has_signal and 6 < peak_x < w - 6:
            p.setPen(QPen(QColor("#facc15"), 1.5))
            p.setBrush(QColor("#facc15"))
            p.drawEllipse(QPointF(peak_x, peak_y), 4.0, 4.0)
            p.setFont(QFont("Consolas", 9, QFont.Weight.Bold))
            m_txt = f"M1: {sig_freq:.3f} MHz  " + (f"CW +{ma.cw_snr_db:.1f} dB" if st.sat_mode == "cw" else f"C/N {ma.raw_esno_db:.1f} dB")
            p.drawText(QPointF(min(w - 230, max(12, peak_x + 10)), max(22, peak_y - 6)), m_txt)

        p.setPen(QColor("#94a3b8"))
        p.setFont(QFont("Consolas", 9))
        p.drawText(QPointF(12, 20), f"A站频谱监测  Center: {st.spec_center_mhz:.2f} MHz   Span: {span:.1f} MHz   RBW: 10 kHz")


class Uhp200LabPage(QWidget):
    """SkyOps V7 两地对称双站实操台（左 A 站相控阵 ↔ 顶部 MEO 卫星 ↔ 右 B 站抛物面）。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._state = UhpLabState()
        self._last_a_lock = True
        self._last_b_lock = True

        self.sections = QStackedWidget()
        self.sections.addWidget(self._build_topology_section())
        self.sections.addWidget(self._build_link_section())
        self.sections.addWidget(self._build_spectrum_section())
        self.sections.addWidget(self._build_uhp_section())
        self.sections.addWidget(self._build_biz_section())

        panel = QFrame()
        panel.setObjectName("toolPanel")
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(14, 10, 14, 12)
        panel_layout.setSpacing(10)
        panel_layout.addLayout(self._build_top_bar())
        panel_layout.addWidget(self.sections, 1)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)
        layout.addWidget(SideNavigation((
            ("双站拓扑图", "plug"),
            ("双站链路调试", "satellite"),
            ("频谱仪检测", "scan-line"),
            ("UHP-200 界面", "sliders-horizontal"),
            ("双端业务测试", "chart-no-axes-combined"),
        ), self.sections))
        layout.addWidget(panel, 1)

        self._append_log("INFO", "SYSTEM: A/B 两地对称实操台就绪（双击任意设备直达控制台）")
        self._refresh_ui()

    def set_reference_satellite(self, profile) -> None:
        self._sat_badge.setText(f"卫星：{getattr(profile, 'name', 'MEO')}")

    def _build_top_bar(self) -> QHBoxLayout:
        bar = QHBoxLayout()
        bar.setSpacing(6)
        self._sat_badge = QLabel("卫星：MEO")
        self._sat_badge.setObjectName("gainSummary")
        self._badge_a = QLabel("A站: LOCK")
        self._badge_b = QLabel("B站: LOCK")
        self._badge_biz = QLabel("双端业务: 畅通")
        bar.addWidget(self._sat_badge)
        bar.addWidget(self._badge_a)
        bar.addWidget(self._badge_b)
        bar.addWidget(self._badge_biz)
        bar.addStretch(1)

        self._stage_btns: dict[int, QPushButton] = {}
        for stg, title in ((1, "1.上电自检"), (2, "2.下发单音"), (3, "3.双向载波"), (4, "4.双端业务")):
            btn = QPushButton(title)
            btn.setCheckable(True)
            btn.clicked.connect(lambda _=False, s=stg: self._select_stage(s))
            self._stage_btns[stg] = btn
            bar.addWidget(btn)
        return bar

    # ------------------------------------------------------------------
    # Section 0: 双站对称拓扑图（零交叉正交连线 + 一键场景）
    # ------------------------------------------------------------------
    def _build_topology_section(self) -> QWidget:
        page = QWidget()
        root = QVBoxLayout(page)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)

        tbar = QHBoxLayout()
        for key, label in (("normal", "恢复双站正常"), ("a_rain", "A站暴雨衰减"), ("a_lnb_off", "A站LNB掉电")):
            b = QPushButton(label)
            if key == "normal":
                b.setObjectName("primaryButton")
            b.clicked.connect(lambda _=False, k=key: self._apply_scene(k))
            tbar.addWidget(b)
        tbar.addStretch(1)
        hint = QLabel("双击任意设备直达其控制台（基带、频谱仪、链路调试、双端业务）")
        hint.setObjectName("hintLabel")
        tbar.addWidget(hint)
        root.addLayout(tbar)

        self._topology = DualSiteTopologyWidget()
        self._topology.wire_toggled.connect(self._on_wire_toggled)
        self._topology.device_clicked.connect(self._on_device_clicked)
        root.addWidget(self._topology, 1)

        self._diag_label = QLabel()
        self._diag_label.setObjectName("linkSummary")
        self._diag_label.setWordWrap(True)
        root.addWidget(self._diag_label)
        return page

    # ------------------------------------------------------------------
    # Section 1: 双站链路与天线对星调试
    # ------------------------------------------------------------------
    def _build_link_section(self) -> QWidget:
        page = QWidget()
        root = QVBoxLayout(page)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)

        sat_box = QGroupBox("中轨卫星全局参数")
        slay = QHBoxLayout(sat_box)
        self._cb_sat_mode = QComboBox()
        self._cb_sat_mode.addItem("关闭 (仅底噪 · 阶段1)", "off")
        self._cb_sat_mode.addItem("纯单音 CW (找星 · 阶段2)", "cw")
        self._cb_sat_mode.addItem("双向 DVB-S2 载波 (阶段3/4)", "carrier")
        self._cb_sat_mode.setCurrentIndex(2)
        self._cb_sat_mode.currentIndexChanged.connect(self._on_env_changed)

        self._sl_eirp, self._lbl_eirp = self._make_slider(400, 580, 480, "48.0 dBW", self._on_env_changed)
        self._sl_dop, self._lbl_dop = self._make_slider(-40, 40, 8, "+8.0 kHz", self._on_env_changed)
        slay.addWidget(QLabel("卫星下发:"))
        slay.addWidget(self._cb_sat_mode)
        slay.addWidget(self._wrap_slider("卫星 EIRP", self._sl_eirp, self._lbl_eirp), 1)
        slay.addWidget(self._wrap_slider("多普勒频偏", self._sl_dop, self._lbl_dop), 1)
        root.addWidget(sat_box)

        cols = QHBoxLayout()
        cols.setSpacing(12)

        box_a = QGroupBox("A 站 · 远端相控阵站（独立天气与指向）")
        la = QVBoxLayout(box_a)
        self._sl_a_pt, self._lbl_a_pt = self._make_slider(0, 30, 0, "0.0°", self._on_env_changed)
        self._sl_a_rain, self._lbl_a_rain = self._make_slider(0, 140, 20, "2.0 dB", self._on_env_changed)
        self._sl_a_gt, self._lbl_a_gt = self._make_slider(60, 220, 115, "11.5 dB/K", self._on_env_changed)
        la.addWidget(self._wrap_slider("相控阵指向偏差 (归零峰值最高)", self._sl_a_pt, self._lbl_a_pt))
        la.addWidget(self._wrap_slider("A站 天气雨衰", self._sl_a_rain, self._lbl_a_rain))
        la.addWidget(self._wrap_slider("A站 天线 G/T", self._sl_a_gt, self._lbl_a_gt))
        self._sum_a_lbl = QLabel()
        self._sum_a_lbl.setObjectName("linkSummary")
        self._sum_a_lbl.setStyleSheet("font-family: Consolas, monospace; font-size: 12px;")
        la.addWidget(self._sum_a_lbl)
        cols.addWidget(box_a, 1)

        box_b = QGroupBox("B 站 · 地面抛物面信关站（独立天气与指向）")
        lb = QVBoxLayout(box_b)
        self._sl_b_pt, self._lbl_b_pt = self._make_slider(0, 30, 0, "0.0°", self._on_env_changed)
        self._sl_b_rain, self._lbl_b_rain = self._make_slider(0, 140, 15, "1.5 dB", self._on_env_changed)
        self._sl_b_gt, self._lbl_b_gt = self._make_slider(80, 260, 150, "15.0 dB/K", self._on_env_changed)
        lb.addWidget(self._wrap_slider("抛物面指向偏差", self._sl_b_pt, self._lbl_b_pt))
        lb.addWidget(self._wrap_slider("B站 天气雨衰", self._sl_b_rain, self._lbl_b_rain))
        lb.addWidget(self._wrap_slider("B站 天线 G/T", self._sl_b_gt, self._lbl_b_gt))
        self._sum_b_lbl = QLabel()
        self._sum_b_lbl.setObjectName("linkSummary")
        self._sum_b_lbl.setStyleSheet("font-family: Consolas, monospace; font-size: 12px;")
        lb.addWidget(self._sum_b_lbl)
        cols.addWidget(box_b, 1)

        root.addLayout(cols)
        root.addStretch(1)
        return page

    # ------------------------------------------------------------------
    # Section 2: 频谱仪检测
    # ------------------------------------------------------------------
    def _build_spectrum_section(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)

        ctrl = QGroupBox("台式频谱仪控制面板（接在 A 站 Rx 功分监测口）")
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
        btn_car = QPushButton("切双向载波")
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

    # ------------------------------------------------------------------
    # Section 3: UHP-200 界面（支持在 A站 / B站 两台 UHP-200 之间切换！）
    # ------------------------------------------------------------------
    def _build_uhp_section(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)

        sel_bar = QHBoxLayout()
        self._btn_sel_a = QPushButton("查看 A 站 UHP-200 (192.168.10.222)")
        self._btn_sel_b = QPushButton("查看 B 站 UHP-200 (192.168.20.222)")
        self._btn_sel_a.setCheckable(True)
        self._btn_sel_b.setCheckable(True)
        self._btn_sel_a.setChecked(True)
        self._btn_sel_a.clicked.connect(lambda: self._switch_uhp_site("A"))
        self._btn_sel_b.clicked.connect(lambda: self._switch_uhp_site("B"))
        self._btn_save = QPushButton("Save config")
        self._btn_save.setObjectName("primaryButton")
        self._btn_save.clicked.connect(self._save_config)
        sel_bar.addWidget(self._btn_sel_a)
        sel_bar.addWidget(self._btn_sel_b)
        sel_bar.addStretch(1)
        sel_bar.addWidget(self._btn_save)
        lay.addLayout(sel_bar)

        self._front_panel = UhpFrontPanelWidget()
        lay.addWidget(self._front_panel)

        self._offline_banner = QLabel("无法打开该站 UHP-200 Web 界面：请检查该站基带电源、路由器电源与网线。")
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

    # ------------------------------------------------------------------
    # Section 4: 双端业务测试（电脑 A <-> 电脑 B）与日志
    # ------------------------------------------------------------------
    def _build_biz_section(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)

        biz_box = QGroupBox("阶段 4 · 电脑 A ↔ MEO 卫星 ↔ 电脑 B 双向端到端业务测试")
        blay = QVBoxLayout(biz_box)
        top = QHBoxLayout()
        self._biz_status_lbl = QLabel()
        btn_ping = QPushButton("电脑 A Ping 电脑 B (4 包)")
        btn_ping.setObjectName("primaryButton")
        btn_ping.clicked.connect(self._run_ping_test)
        btn_iperf = QPushButton("双端 iPerf3 双向测速")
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
        self._term_view.setPlainText("C:\\SiteA-PC> 准备就绪：点击上方按钮测试 电脑 A (192.168.10.10) 到 电脑 B (192.168.20.10) 的跨星业务。")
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

    # ------------------------------------------------------------------
    # UHP-200 Sub-tabs
    # ------------------------------------------------------------------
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
        for row, name in enumerate(("Ethernet (LAN1)", "Demodulator 1 (Rx)", "Modulator (Tx)", "ODU Power / 10MHz")):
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
        self._sp_rx_freq.setSuffix(" MHz")
        self._sp_rx_freq.valueChanged.connect(self._on_cfg_changed)

        self._sp_sr = QDoubleSpinBox()
        self._sp_sr.setRange(0.5, 65.0)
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
        cfg_box = QGroupBox("发射调制配置（改动发射电平会直接影响对端站接收 Es/N0！）")
        form = QFormLayout(cfg_box)
        self._chk_tx_on = QCheckBox("开启发射机 (Tx Enable)")
        self._chk_tx_on.toggled.connect(self._on_cfg_changed)
        self._sp_tx_freq = QDoubleSpinBox()
        self._sp_tx_freq.setRange(950.0, 1750.0)
        self._sp_tx_freq.setSuffix(" MHz")
        self._sp_tx_freq.valueChanged.connect(self._on_cfg_changed)
        self._sp_tx_lvl = QDoubleSpinBox()
        self._sp_tx_lvl.setRange(-45.0, -5.0)
        self._sp_tx_lvl.setSuffix(" dBm")
        self._sp_tx_lvl.valueChanged.connect(self._on_cfg_changed)
        form.addRow(self._chk_tx_on)
        form.addRow("Tx IF 频率:", self._sp_tx_freq)
        form.addRow("Tx IF 电平:", self._sp_tx_lvl)
        row.addWidget(cfg_box, 1)

        info_box = QGroupBox("发信与对端联动说明")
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
        self._chk_lnb_dc.toggled.connect(self._on_cfg_changed)
        self._chk_lnb_10m = QCheckBox("Rx 10 MHz 参考时钟")
        self._chk_lnb_10m.toggled.connect(self._on_cfg_changed)
        self._chk_buc_pwr = QCheckBox("BUC 24V 供电与 10 MHz")
        self._chk_buc_pwr.toggled.connect(self._on_cfg_changed)
        form.addRow(self._chk_lnb_dc)
        form.addRow(self._chk_lnb_10m)
        form.addRow(self._chk_buc_pwr)
        row.addWidget(cfg_box, 1)
        return page

    # ------------------------------------------------------------------
    # Helpers & Event Handlers
    # ------------------------------------------------------------------
    def _current_site(self) -> SiteConfig:
        return self._state.site_a if self._state.active_uhp_site == "A" else self._state.site_b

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

    def _switch_uhp_site(self, site_key: str) -> None:
        self._state.active_uhp_site = site_key
        self._btn_sel_a.setChecked(site_key == "A")
        self._btn_sel_b.setChecked(site_key == "B")
        self._sync_uhp_form_from_site()
        self._refresh_ui()

    def _on_wire_toggled(self, site_key: str, attr: str) -> None:
        site = self._state.site_a if site_key == "A" else self._state.site_b
        cur = getattr(site.wires, attr)
        setattr(site.wires, attr, not cur)
        self._append_log("INFO" if not cur else "FAULT", f"{site_key}站连线: {attr} 已{'接通' if not cur else '拔除'}")
        self._refresh_ui()

    def _on_device_clicked(self, site_key: str, dev_type: str) -> None:
        if dev_type == "uhp200":
            self._switch_uhp_site(site_key)
            self.sections.setCurrentIndex(3)
        elif dev_type == "spectrum":
            self.sections.setCurrentIndex(2)
        elif dev_type in ("satellite", "antenna"):
            self.sections.setCurrentIndex(1)
        elif dev_type in ("router", "laptop"):
            self.sections.setCurrentIndex(4)

    def _select_stage(self, stage: int) -> None:
        self._append_log("INFO", apply_stage(self._state, stage))
        self._sync_all_controls()
        self.sections.setCurrentIndex({1: 0, 2: 2, 3: 3, 4: 4}[stage])
        self._refresh_ui()

    def _apply_scene(self, scene: str) -> None:
        self._append_log("INFO" if scene == "normal" else "WARN", apply_scenario(self._state, scene))
        self._sync_all_controls()
        self._refresh_ui()

    def _on_env_changed(self) -> None:
        st = self._state
        st.sat_mode = str(self._cb_sat_mode.currentData())
        st.sat_eirp_dbw = self._sl_eirp.value() / 10.0
        st.doppler_khz = float(self._sl_dop.value())
        st.site_a.pointing_err_deg = self._sl_a_pt.value() / 10.0
        st.site_a.rain_fade_db = self._sl_a_rain.value() / 10.0
        st.site_a.gt_dbk = self._sl_a_gt.value() / 10.0
        st.site_b.pointing_err_deg = self._sl_b_pt.value() / 10.0
        st.site_b.rain_fade_db = self._sl_b_rain.value() / 10.0
        st.site_b.gt_dbk = self._sl_b_gt.value() / 10.0
        self._refresh_ui()

    def _on_spec_changed(self) -> None:
        self._state.spec_center_mhz = self._sp_spec_cf.value()
        self._state.spec_span_mhz = float(self._cb_spec_span.currentData())
        self._refresh_ui()

    def _on_cfg_changed(self) -> None:
        s = self._current_site()
        s.rx_freq_mhz = self._sp_rx_freq.value()
        s.symbol_rate_msps = self._sp_sr.value()
        s.rolloff = float(self._cb_ro.currentData())
        s.acm = bool(self._cb_acm.currentData())
        s.manual_modcod = str(self._cb_manual_mod.currentData())
        self._cb_manual_mod.setEnabled(not s.acm)
        s.tx_on = self._chk_tx_on.isChecked()
        s.tx_freq_mhz = self._sp_tx_freq.value()
        s.tx_level_dbm = self._sp_tx_lvl.value()
        s.lnb_dc = self._chk_lnb_dc.isChecked()
        s.lnb_10m = self._chk_lnb_10m.isChecked()
        s.buc_pwr = self._chk_buc_pwr.isChecked()
        self._refresh_ui()

    def _save_config(self) -> None:
        self._append_log("INFO", f"{self._state.active_uhp_site}站 UHP-200: Configuration saved to Flash")

    def _sync_uhp_form_from_site(self) -> None:
        s = self._current_site()
        ws = (self._sp_rx_freq, self._sp_sr, self._cb_ro, self._cb_acm, self._cb_manual_mod, self._chk_tx_on, self._sp_tx_freq, self._sp_tx_lvl, self._chk_lnb_dc, self._chk_lnb_10m, self._chk_buc_pwr)
        for w in ws:
            w.blockSignals(True)
        self._sp_rx_freq.setValue(s.rx_freq_mhz)
        self._sp_sr.setValue(s.symbol_rate_msps)
        self._cb_ro.setCurrentIndex(0 if s.rolloff > 0.1 else 1)
        self._cb_acm.setCurrentIndex(0 if s.acm else 1)
        idx = next((i for i, m in enumerate(MODCODS) if m.name == s.manual_modcod), 2)
        self._cb_manual_mod.setCurrentIndex(idx)
        self._cb_manual_mod.setEnabled(not s.acm)
        self._chk_tx_on.setChecked(s.tx_on)
        self._sp_tx_freq.setValue(s.tx_freq_mhz)
        self._sp_tx_lvl.setValue(s.tx_level_dbm)
        self._chk_lnb_dc.setChecked(s.lnb_dc)
        self._chk_lnb_10m.setChecked(s.lnb_10m)
        self._chk_buc_pwr.setChecked(s.buc_pwr)
        for w in ws:
            w.blockSignals(False)

    def _sync_all_controls(self) -> None:
        st = self._state
        ws = (self._cb_sat_mode, self._sl_eirp, self._sl_dop, self._sl_a_pt, self._sl_a_rain, self._sl_a_gt, self._sl_b_pt, self._sl_b_rain, self._sl_b_gt)
        for w in ws:
            w.blockSignals(True)
        self._cb_sat_mode.setCurrentIndex({"off": 0, "cw": 1, "carrier": 2}[st.sat_mode])
        self._sl_eirp.setValue(int(round(st.sat_eirp_dbw * 10)))
        self._sl_dop.setValue(int(round(st.doppler_khz)))
        self._sl_a_pt.setValue(int(round(st.site_a.pointing_err_deg * 10)))
        self._sl_a_rain.setValue(int(round(st.site_a.rain_fade_db * 10)))
        self._sl_a_gt.setValue(int(round(st.site_a.gt_dbk * 10)))
        self._sl_b_pt.setValue(int(round(st.site_b.pointing_err_deg * 10)))
        self._sl_b_rain.setValue(int(round(st.site_b.rain_fade_db * 10)))
        self._sl_b_gt.setValue(int(round(st.site_b.gt_dbk * 10)))
        for w in ws:
            w.blockSignals(False)
        self._sync_uhp_form_from_site()

    def _run_ping_test(self) -> None:
        dm = compute_dual_metrics(self._state)
        lines = ["\nC:\\SiteA-PC> ping 192.168.20.10 -n 4  (电脑 A → 卫星 → 电脑 B)"]
        if dm.biz_ok:
            rtts = [dm.rtt_ms + random.uniform(-2.0, 2.5) for _ in range(4)]
            for r in rtts:
                lines.append(f"来自 192.168.20.10 的回复: 字节=32 时间={r:.1f}ms TTL=61")
            lines.append(f"统计: 已发送=4, 已接收=4, 丢失=0 (0%), 平均往返={sum(rtts)/4:.1f}ms")
        else:
            lines.extend(["请求超时。Request timed out."] * 4)
            lines.append(f"诊断: {dm.biz_reason}")
        self._term_view.appendPlainText("\n".join(lines))

    def _run_iperf_test(self) -> None:
        dm = compute_dual_metrics(self._state)
        lines = ["\nC:\\SiteA-PC> iperf3 -c 192.168.20.10 --bidir -t 5"]
        if dm.biz_ok and dm.a.active_modcod and dm.b.active_modcod:
            lines.append(f"[A→B 上行] 实测 {dm.iperf_ab_mbps:.1f} Mbps (B站锁定 {dm.b.active_modcod.name}, Es/N0 {dm.b.esno_db:.1f} dB)")
            lines.append(f"[B→A 下行] 实测 {dm.iperf_ba_mbps:.1f} Mbps (A站锁定 {dm.a.active_modcod.name}, Es/N0 {dm.a.esno_db:.1f} dB)")
        else:
            lines.append(f"iperf3: error ({dm.biz_reason})")
        self._term_view.appendPlainText("\n".join(lines))

    def _set_status_cell(self, row: int, text: str, kind: str) -> None:
        item = self._summary_table.item(row, 1)
        item.setText(text)
        item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        item.setBackground(QColor("#22c55e" if kind == "OK" else ("#f59e0b" if kind == "WARN" else "#ef4444")))
        item.setForeground(QColor("#ffffff"))

    def _style_pill(self, lbl: QLabel, text: str, ok: bool, info: bool = False) -> None:
        lbl.setText(text)
        if info:
            lbl.setStyleSheet("background:#e0f2fe; color:#075985; border:1px solid #7dd3fc; border-radius:6px; padding:3px 8px; font-weight:600;")
        elif ok:
            lbl.setStyleSheet("background:#dcfce7; color:#166534; border:1px solid #86efac; border-radius:6px; padding:3px 8px; font-weight:600;")
        else:
            lbl.setStyleSheet("background:#fee2e2; color:#991b1b; border:1px solid #fca5a5; border-radius:6px; padding:3px 8px; font-weight:600;")

    def _refresh_ui(self) -> None:
        st = self._state
        dm = compute_dual_metrics(st)
        ma, mb = dm.a, dm.b

        for stg, btn in self._stage_btns.items():
            btn.setChecked(st.stage == stg)

        self._style_pill(self._badge_a, f"A站: {'LOCK ' + ma.active_modcod.name if (ma.locked and ma.active_modcod) else ('CW单音' if st.sat_mode == 'cw' else 'UNLOCK')}", ma.locked, info=(st.sat_mode == "cw"))
        self._style_pill(self._badge_b, f"B站: {'LOCK ' + mb.active_modcod.name if (mb.locked and mb.active_modcod) else ('CW单音' if st.sat_mode == 'cw' else 'UNLOCK')}", mb.locked, info=(st.sat_mode == "cw"))
        self._style_pill(self._badge_biz, "双端业务: 畅通" if dm.biz_ok else "双端业务: 中断", dm.biz_ok)

        self._lbl_eirp.setText(f"{st.sat_eirp_dbw:.1f} dBW")
        self._lbl_dop.setText(f"{st.doppler_khz:+.1f} kHz")
        self._lbl_a_pt.setText(f"{st.site_a.pointing_err_deg:.1f}° (-{ma.pointing_loss_db:.1f} dB)")
        self._lbl_a_rain.setText(f"{st.site_a.rain_fade_db:.1f} dB")
        self._lbl_a_gt.setText(f"{st.site_a.gt_dbk:.1f} dB/K")
        self._lbl_b_pt.setText(f"{st.site_b.pointing_err_deg:.1f}° (-{mb.pointing_loss_db:.1f} dB)")
        self._lbl_b_rain.setText(f"{st.site_b.rain_fade_db:.1f} dB")
        self._lbl_b_gt.setText(f"{st.site_b.gt_dbk:.1f} dB/K")

        self._sum_a_lbl.setText(f"A站接收: Es/N0 {ma.raw_esno_db:.1f} dB | {'LOCK ' + ma.active_modcod.name if (ma.locked and ma.active_modcod) else 'UNLOCK'}")
        self._sum_b_lbl.setText(f"B站接收: Es/N0 {mb.raw_esno_db:.1f} dB | {'LOCK ' + mb.active_modcod.name if (mb.locked and mb.active_modcod) else 'UNLOCK'}")

        self._topology.update_state(st, dm)
        self._spectrum.update_state(st, dm)

        self._diag_label.setText(
            f"双站诊断：{dm.biz_reason}" + (f"（A→B {dm.iperf_ab_mbps:.1f} Mbps / B→A {dm.iperf_ba_mbps:.1f} Mbps）" if dm.biz_ok else "")
        )
        self._spec_caption.setText(
            f"A站频谱状态：{'单音 CW 细针 (+' + f'{ma.cw_snr_db:.1f}' + ' dB)' if st.sat_mode == 'cw' else f'调制载波平顶山包 · C/N {ma.raw_esno_db:.1f} dB · BW {ma.occupied_bw_mhz:.1f} MHz'}"
            if dm.spec_has_signal else "A站频谱状态：无信号（仅底噪，请检查功分监测线、卫星发信模式或 B 站发射）"
        )

        # Update active UHP-200 panel (Site A or Site B)
        cur_site = self._current_site()
        cur_m = ma if st.active_uhp_site == "A" else mb
        self._front_panel.update_state(cur_m, cur_site)
        self._offline_banner.setVisible(not cur_m.lan_ok)
        self._tabs.setEnabled(cur_m.lan_ok)

        self._set_status_cell(0, "OK" if cur_m.lan_ok else "Fault", "OK" if cur_m.lan_ok else "FAULT")
        self._set_status_cell(1, "OK" if cur_m.locked else "Fault", "OK" if cur_m.locked else "FAULT")
        self._set_status_cell(2, cur_m.tx_status if cur_m.tx_status != "FAULT" else "Fault", cur_m.tx_status)
        odu_ok = cur_m.lnb_clock_ok and cur_site.buc_pwr and not cur_site.wires.swapped
        self._set_status_cell(3, "OK" if odu_ok else "Fault", "OK" if odu_ok else "FAULT")

        self._summary_table.item(0, 2).setText("1000 Mbps · 经路由器连电脑正常" if cur_m.lan_ok else "网口未连通")
        self._summary_table.item(1, 2).setText(f"LOCK · {cur_m.esno_db:.1f} dB · {cur_m.active_modcod.name}" if (cur_m.locked and cur_m.active_modcod) else f"UNLOCK · {cur_m.rx_fault}")
        self._summary_table.item(2, 2).setText(f"TX ON · {cur_site.tx_freq_mhz:.1f} MHz · {cur_site.tx_level_dbm:.1f} dBm" if cur_site.tx_on else "TX OFF")
        self._summary_table.item(3, 2).setText(f"LNB: {'18V' if cur_site.lnb_dc else 'OFF'} / 10M {'ON' if cur_site.lnb_10m else 'OFF'} · BUC: {'ON' if cur_site.buc_pwr else 'OFF'}")

        self._dm_labels["lock"].setText("LOCKED" if cur_m.locked else "UNLOCKED")
        self._dm_labels["esno"].setText("NO SIGNAL" if cur_m.esno_db < -50 else f"{cur_m.esno_db:.1f} dB")
        self._dm_labels["cn0"].setText(f"{cur_m.cn0_dbhz:.1f} dBHz")
        self._dm_labels["modcod"].setText(cur_m.active_modcod.name if (cur_m.locked and cur_m.active_modcod) else "UNLOCK")
        self._dm_labels["margin"].setText(f"+{cur_m.margin_db:.1f} dB" if cur_m.locked else "--")
        self._dm_labels["offset"].setText(f"{cur_m.eff_offset_khz:+.1f} kHz")
        self._dm_labels["bw"].setText(f"{cur_m.occupied_bw_mhz:.1f} MHz")
        self._dm_labels["rate"].setText(f"{cur_m.rate_mbps:.1f} Mbps")

        self._mod_advice.setText(
            f"异常提醒：{cur_m.tx_warn}。" if cur_m.tx_warn
            else f"{cur_site.name} 发射电平 {cur_site.tx_level_dbm:.1f} dBm 正常，正在向对端站发送上行载波。"
        )
        self._biz_status_lbl.setText(f"状态：{'双端业务畅通' if dm.biz_ok else '业务中断 — ' + dm.biz_reason}")
        self._biz_status_lbl.setStyleSheet(f"font-weight:600; color:{'#166534' if dm.biz_ok else '#991b1b'};")

        if ma.locked != self._last_a_lock:
            self._append_log("INFO" if ma.locked else "FAULT", f"A站 UHP-200: {'LOCKED' if ma.locked else 'UNLOCKED — ' + str(ma.rx_fault)}")
            self._last_a_lock = ma.locked
        if mb.locked != self._last_b_lock:
            self._append_log("INFO" if mb.locked else "FAULT", f"B站 UHP-200: {'LOCKED' if mb.locked else 'UNLOCKED — ' + str(mb.rx_fault)}")
            self._last_b_lock = mb.locked
