"""UHP-200 双站接线、建链与故障排查工作台。"""

from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QIODevice, QSaveFile, Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QFrame,
    QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea,
    QSizePolicy, QStackedWidget, QTabWidget, QVBoxLayout, QWidget,
)

from skyops_sim.app.widgets.uhp_lab_canvas import CABLES, DualSiteTopologyWidget, SpectrumAnalyzerWidget
from skyops_sim.simulations.uhp200_lab.model import (
    MODCODS, REQUIRED_WIRES, UhpLabState, compute_dual_metrics, new_exercise,
)
from skyops_sim.simulations.uhp200_lab.scene import BOUNDS, decode_scene, encode_scene


DEVICE_NAMES = {
    ("S", "wiring"): "接线与上电",
    ("S", "satellite"): "卫星转发设置",
    ("A", "spectrum"): "A 站频谱仪",
    ("A", "antenna"): "A 站相控阵天线",
    ("B", "antenna"): "B 站抛物面天线",
    ("A", "uhp200"): "A 站 UHP-200",
    ("B", "uhp200"): "B 站 UHP-200",
    ("A", "router"): "A 站路由器",
    ("B", "router"): "B 站路由器",
    ("A", "laptop"): "A 站测试电脑",
    ("B", "laptop"): "B 站测试电脑",
    ("S", "business"): "双向业务验证",
}

NUMBER_FIELDS = {
    "rx_freq_mhz": ("RX 中频", " MHz", 3), "tx_freq_mhz": ("TX 中频", " MHz", 3),
    "symbol_rate_msps": ("RX 符号率", " Msps", 3), "tx_symbol_rate_msps": ("TX 符号率", " Msps", 3),
    "tx_level_dbm": ("TX 电平", " dBm", 1), "pointing_err_deg": ("指向偏差", "°", 2),
    "rain_fade_db": ("雨衰", " dB", 1), "gt_dbk": ("天线 G/T", " dB/K", 1),
    "sat_eirp_dbw": ("场景 EIRP", " dBW", 1), "doppler_khz": ("多普勒偏移", " kHz", 1),
    "ab_if_shift_mhz": ("A→B 中频映射", " MHz", 3), "ba_if_shift_mhz": ("B→A 中频映射", " MHz", 3),
    "beacon_freq_mhz": ("CW 信标中频", " MHz", 3),
    "spec_center_mhz": ("中心频率", " MHz", 3), "spec_span_mhz": ("跨度", " MHz", 1),
}
CHOICE_FIELDS = {
    "sat_mode": ("发信模式", (("关闭", "off"), ("CW 单音", "cw"), ("双向调制载波", "carrier"))),
    "rolloff": ("滚降系数", (("20%", 0.20), ("5%", 0.05))),
    "manual_modcod": ("固定 MODCOD", tuple((spec.name, spec.name) for spec in MODCODS)),
}
CHECK_FIELDS = {
    "acm": "启用自适应编码调制 (ACM)", "tx_on": "启用发射 (TX)",
    "lnb_dc": "LNB 直流馈电", "lnb_10m": "RX 10 MHz 参考时钟", "buc_pwr": "BUC 供电与参考",
}

STEPS = ("接线与上电", "检查 CW 频谱", "配置并锁定载波", "验证 IP 业务")

_STYLE = """
QFrame#labPanel { background: #ffffff; border: 1px solid #d9e3ef; border-radius: 10px; }
QWidget#labScrollBody, QWidget#labViewport { background: #ffffff; }
QLabel#labTitle { color: #122847; font-size: 17px; font-weight: 700; }
QLabel#labHeading { color: #243e5f; font-weight: 700; }
QLabel#labHint { color: #52667f; }
QPushButton[labStep="true"] { text-align: left; padding: 7px 9px; }
QPushButton[labStep="true"]:checked { background: #e7efff; border-color: #98b4ea; color: #18458a; }
"""


def _label(text="", role="labHint") -> QLabel:
    value = QLabel(text)
    value.setObjectName(role)
    value.setTextFormat(Qt.TextFormat.PlainText)
    value.setWordWrap(True)
    return value


def _button(text, action, primary=False) -> QPushButton:
    button = QPushButton(text)
    if primary:
        button.setObjectName("primaryButton")
    button.clicked.connect(action)
    return button


def _panel() -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame()
    frame.setObjectName("labPanel")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(10, 10, 10, 10)
    layout.setSpacing(8)
    return frame, layout


def _content() -> tuple[QWidget, QVBoxLayout]:
    view = QWidget()
    view.setObjectName("labScrollBody")
    layout = QVBoxLayout(view)
    layout.setContentsMargins(0, 1, 0, 1)
    layout.setSpacing(8)
    return view, layout


def _form(layout) -> QFormLayout:
    form = QFormLayout()
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    form.setHorizontalSpacing(8)
    form.setVerticalSpacing(7)
    layout.addLayout(form)
    return form


class Settings(QWidget):
    """设备面板中的草稿表单。只有应用后才写入当前仿真状态。"""

    def __init__(self, groups, apply):
        super().__init__()
        self.inputs = {}
        self.notes = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        if len(groups) > 1:
            tabs = QTabWidget()
            layout.addWidget(tabs)
            for title, names in groups:
                page, content = _content()
                self._build_fields(content, names)
                if not names:
                    note = _label()
                    content.addWidget(note)
                    self.notes[title] = note
                content.addStretch()
                tabs.addTab(page, title)
        else:
            self._build_fields(layout, groups[0][1])
        self.feedback = _label()
        layout.addWidget(self.feedback)
        self.apply_button = _button("应用参数", lambda: apply(self.values()), primary=True)
        layout.addWidget(self.apply_button)
        if "acm" in self.inputs:
            self.inputs["acm"].toggled.connect(lambda checked: self.inputs["manual_modcod"].setDisabled(checked))

    def _build_fields(self, layout, names):
        form = _form(layout)
        for name in names:
            if name in NUMBER_FIELDS:
                title, suffix, precision = NUMBER_FIELDS[name]
                widget = QDoubleSpinBox()
                widget.setDecimals(precision)
                widget.setRange(*BOUNDS[name])
                widget.setSingleStep(0.1 if precision < 3 else 0.01)
                widget.setSuffix(suffix)
                form.addRow(title, widget)
                widget.valueChanged.connect(self._mark_draft)
            elif name in CHOICE_FIELDS:
                title, choices = CHOICE_FIELDS[name]
                widget = QComboBox()
                for label, value in choices:
                    widget.addItem(label, value)
                form.addRow(title, widget)
                widget.currentIndexChanged.connect(self._mark_draft)
            else:
                title = CHECK_FIELDS[name]
                widget = QCheckBox(title)
                form.addRow(widget)
                widget.toggled.connect(self._mark_draft)
            widget.setAccessibleName(title)
            self.inputs[name] = widget

    def _mark_draft(self, _value) -> None:
        self.feedback.setText("参数有改动，等待应用。")

    def read_applied(self, source) -> None:
        for name, widget in self.inputs.items():
            value = getattr(source, name)
            widget.blockSignals(True)
            if isinstance(widget, QDoubleSpinBox):
                widget.setValue(value)
            elif isinstance(widget, QComboBox):
                widget.setCurrentIndex(widget.findData(value))
            else:
                widget.setChecked(value)
            widget.blockSignals(False)
        if "acm" in self.inputs:
            self.inputs["manual_modcod"].setDisabled(source.acm)
        self.feedback.clear()

    def values(self) -> dict:
        values = {}
        for name, widget in self.inputs.items():
            if isinstance(widget, QDoubleSpinBox):
                values[name] = widget.value()
            elif isinstance(widget, QComboBox):
                values[name] = widget.currentData()
            else:
                values[name] = widget.isChecked()
        return values


class Uhp200LabPage(QWidget):
    def __init__(self):
        super().__init__()
        self.setStyleSheet(_STYLE)
        self._state = new_exercise()
        self._scenario_name = "双站建链训练"
        self._scene_path: Path | None = None
        self._satellite_name = ""
        self._metrics = compute_dual_metrics(self._state)
        self._tested = False
        self._selected = ("S", "wiring")
        self._fault_target: tuple[str, str] | None = None
        self._settings: dict[tuple[str, str], Settings] = {}
        self._telemetry: dict[tuple[str, str], QLabel] = {}
        self._detail_pages: dict[tuple[str, str], QScrollArea] = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(self._build_header())
        workspace = QHBoxLayout()
        workspace.setSpacing(8)
        workspace.addWidget(self._build_steps())
        workspace.addWidget(self._build_topology(), 1)
        workspace.addWidget(self._build_inspector())
        layout.addLayout(workspace, 1)
        layout.addWidget(self._build_footer())
        self._log("开始双站建链训练")
        self._select_target(("S", "wiring"))
        self._refresh()

    def set_reference_satellite(self, profile) -> None:
        self._satellite_name = profile.name
        self._update_title()

    def _update_title(self):
        suffix = f" · {self._satellite_name}" if self._satellite_name else ""
        self._title.setText(self._scenario_name + suffix)
        self._title.setToolTip(self._title.text())

    def _build_header(self):
        panel, box = _panel()
        row = QHBoxLayout()
        self._title = _label("", "labTitle")
        self._title.setWordWrap(False)
        self._title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        row.addWidget(self._title, 1)
        self._station_status = {key: _label() for key in ("A", "B")}
        self._business_status = _label()
        for label in (*self._station_status.values(), self._business_status):
            label.setWordWrap(False)
            row.addWidget(label)
        row.addSpacing(6)
        row.addWidget(_button("新建实操", lambda: self._replace_scene(new_exercise(), "双站建链训练")))
        row.addWidget(_button("正常预置", lambda: self._replace_scene(UhpLabState(cw_observed=True), "正常双站链路")))
        row.addWidget(_button("打开", self._open_scene))
        save = _button("保存", self._save_scene)
        save.setToolTip("保存已应用的参数、连线和 CW 观察记录")
        row.addWidget(save)
        box.addLayout(row)
        return panel

    def _build_steps(self):
        panel, layout = _panel()
        panel.setFixedWidth(158)
        layout.addWidget(_label("实操任务", "labHeading"))
        self._step_buttons = []
        for index, title in enumerate(STEPS):
            button = _button(title, lambda _checked=False, step=index: self._focus_step(step))
            button.setProperty("labStep", True)
            button.setCheckable(True)
            button.setMinimumHeight(50)
            layout.addWidget(button)
            self._step_buttons.append(button)
        layout.addStretch()
        return panel

    def _build_topology(self):
        panel, layout = _panel()
        toolbar = QHBoxLayout()
        toolbar.addWidget(_label("双站链路", "labHeading"), 1)
        self._layer = QComboBox()
        self._layer.setAccessibleName("拓扑视图")
        for title, value in (("主链路", "main"), ("供电", "power"), ("射频", "rf"), ("网线", "lan")):
            self._layer.addItem(title, value)
        toolbar.addWidget(self._layer)
        layout.addLayout(toolbar)
        self._topology = DualSiteTopologyWidget()
        self._topology.device_clicked.connect(lambda side, device: self._select_target((side, device)))
        self._topology.wire_toggled.connect(self._toggle_wire)
        self._layer.currentIndexChanged.connect(lambda: self._topology.set_layer(self._layer.currentData()))
        layout.addWidget(self._topology, 1)
        layout.addWidget(_label("点击设备打开控制面板，点击连线接通或断开。虚线表示当前链路中断。"))
        return panel

    def _build_inspector(self):
        panel, layout = _panel()
        panel.setFixedWidth(340)
        self._device_list = QComboBox()
        self._device_list.setAccessibleName("当前操作对象")
        self._device_keys = tuple(DEVICE_NAMES)
        self._device_list.addItems(tuple(DEVICE_NAMES.values()))
        self._device_list.addItem("连线详情")
        self._device_list.model().item(self._device_list.count() - 1).setEnabled(False)
        self._device_list.currentIndexChanged.connect(self._select_from_list)
        self._inspector = QStackedWidget()
        layout.addWidget(self._device_list)
        layout.addWidget(self._inspector, 1)
        self._add_detail(("S", "wiring"), self._build_wiring())
        self._add_detail(("S", "satellite"), self._build_settings(("S", "satellite"), (("", (
            "sat_mode", "beacon_freq_mhz", "sat_eirp_dbw", "doppler_khz", "ab_if_shift_mhz", "ba_if_shift_mhz",
        )),), "接收预期中频 = 对端发射中频 + 对应方向的场景映射。"))
        self._add_detail(("A", "spectrum"), self._build_spectrum())
        for side in ("A", "B"):
            key = (side, "antenna")
            self._add_detail(key, self._build_settings(key, (("", ("pointing_err_deg", "rain_fade_db", "gt_dbk")),)))
            key = (side, "uhp200")
            self._add_detail(key, self._build_settings(key, (
                ("接收", ("rx_freq_mhz", "symbol_rate_msps", "rolloff", "acm", "manual_modcod")),
                ("发射", ("tx_on", "tx_freq_mhz", "tx_symbol_rate_msps", "tx_level_dbm")),
                ("供电", ("lnb_dc", "lnb_10m", "buc_pwr")),
                ("网络", ()),
            )))
            for device, name in (("router", "路由器"), ("laptop", "测试电脑")):
                view, body = _content()
                label = _label()
                self._telemetry[side, device] = label
                body.addWidget(_label(f"{side} 站{name}", "labHeading"))
                body.addWidget(label)
                body.addWidget(_button("打开业务验证", lambda: self._select_target(("S", "business"))))
                body.addStretch()
                self._add_detail((side, device), view)
        self._add_detail(("S", "business"), self._build_business())
        self._add_detail(("S", "wire"), self._build_wire())
        return panel

    def _add_detail(self, key, view):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.viewport().setObjectName("labViewport")
        scroll.setWidget(view)
        self._detail_pages[key] = scroll
        self._inspector.addWidget(scroll)

    def _build_wiring(self):
        view, layout = _content()
        self._wiring_site = QComboBox()
        self._wiring_site.addItems(("A 站", "B 站"))
        self._wiring_site.currentIndexChanged.connect(self._refresh_wires)
        layout.addWidget(self._wiring_site)
        self._wire_checks = {}
        for name in (*REQUIRED_WIRES, "spec_tap"):
            cable = CABLES[name]
            check = QCheckBox(cable.label)
            check.setToolTip(cable.ports)
            check.toggled.connect(lambda _, wire=name: self._toggle_wire(self._wiring_site.currentText()[0], wire, select=False))
            layout.addWidget(check)
            self._wire_checks[name] = check
        self._wiring_note = _label()
        layout.addWidget(self._wiring_note)
        layout.addStretch()
        return view

    def _build_wire(self):
        view, layout = _content()
        self._wire_title, self._wire_ports = _label("", "labHeading"), _label()
        self._wire_action = _button("", lambda: self._toggle_wire(*self._selected), primary=True)
        layout.addWidget(self._wire_title)
        layout.addWidget(self._wire_ports)
        layout.addWidget(self._wire_action)
        layout.addStretch()
        return view

    def _build_settings(self, key, groups, hint=""):
        view, layout = _content()
        self._telemetry[key] = _label()
        layout.addWidget(self._telemetry[key])
        if hint:
            layout.addWidget(_label(hint))
        settings = Settings(groups, lambda values: self._apply(key, values))
        self._settings[key] = settings
        settings.read_applied(self._settings_source(key))
        layout.addWidget(settings)
        if key[1] in ("uhp200", "antenna"):
            ports = (("uhp_pwr", "DC"), ("rx_coax", "RX"), ("tx_coax", "TX"), ("uhp_to_rtr", "LAN")) if key[1] == "uhp200" else (
                ("ant_pwr", "电源"), ("rx_coax", "RX"), ("tx_coax", "TX"),
            )
            layout.addWidget(_label("关联连线", "labHeading"))
            port_row = QHBoxLayout()
            for name, caption in ports:
                port = _button(caption, lambda _checked=False, wire=name: self._select_target((key[0], wire)))
                port.setToolTip(CABLES[name].ports)
                port_row.addWidget(port)
            layout.addLayout(port_row)
        layout.addStretch()
        return view

    def _build_spectrum(self):
        view, layout = _content()
        self._spectrum = SpectrumAnalyzerWidget()
        self._marker = _label()
        layout.addWidget(self._spectrum)
        layout.addWidget(self._marker)
        settings = Settings((("", ("spec_center_mhz", "spec_span_mhz")),), lambda values: self._apply(("A", "spectrum"), values))
        self._settings["A", "spectrum"] = settings
        settings.read_applied(self._state)
        layout.addWidget(settings)
        self._confirm_cw = _button("记录 CW 峰值", self._record_cw, primary=True)
        layout.addWidget(self._confirm_cw)
        layout.addStretch()
        return view

    def _build_business(self):
        view, layout = _content()
        layout.addWidget(_label("双向 IP 业务", "labHeading"))
        self._directions = {key: _label() for key in ("AB", "BA")}
        for label in self._directions.values():
            layout.addWidget(label)
        layout.addWidget(_button("运行模拟 Ping / iPerf3", self._run_business, primary=True))
        self._business_result = _label()
        layout.addWidget(self._business_result)
        layout.addStretch()
        return view

    def _build_footer(self):
        panel, layout = _panel()
        row = QHBoxLayout()
        self._hint = _label()
        row.addWidget(self._hint, 1)
        self._locate = _button("定位", self._locate_fault)
        row.addWidget(self._locate)
        event_button = _button("事件记录", lambda expanded: self._events.setVisible(expanded))
        event_button.setCheckable(True)
        row.addWidget(event_button)
        layout.addLayout(row)
        self._events = QPlainTextEdit()
        self._events.setReadOnly(True)
        self._events.setMaximumBlockCount(200)
        self._events.setFixedHeight(103)
        self._events.hide()
        layout.addWidget(self._events)
        return panel

    def _site(self, key):
        return self._state.site_a if key == "A" else self._state.site_b

    def _settings_source(self, key):
        return self._site(key[0]) if key[1] in ("uhp200", "antenna") else self._state

    def _log(self, message):
        self._events.appendPlainText(f"{datetime.now():%H:%M:%S}  {message}")

    def _select_from_list(self):
        index = self._device_list.currentIndex()
        if 0 <= index < len(self._device_keys):
            self._select_target(self._device_keys[index])

    def _select_target(self, key):
        self._selected = key
        side, name = key
        cable = CABLES.get(name)
        detail = ("S", "wire") if cable else key
        self._device_list.blockSignals(True)
        if cable:
            self._device_list.setItemText(self._device_list.count() - 1, f"{side} 站 · {cable.label}")
            self._device_list.setCurrentIndex(self._device_list.count() - 1)
            if self._layer.currentData() != cable.layer and (
                self._layer.currentData() != "main" or cable.layer == "power" or name == "ant_debug"
            ):
                self._layer.setCurrentIndex(self._layer.findData(cable.layer))
        else:
            self._device_list.setCurrentIndex(self._device_keys.index(key))
        self._device_list.blockSignals(False)
        self._inspector.setCurrentWidget(self._detail_pages[detail])
        self._topology.select(key)
        self._refresh_selected_wire()

    def _toggle_wire(self, side, name, select=True):
        wires = self._site(side).wires
        connected = not self._wire_ready(side, name)
        corrected = wires.swapped and name in ("rx_coax", "tx_coax")
        if corrected:
            wires.swapped = False
        setattr(wires, name, connected)
        if select:
            self._select_target((side, name))
        action = "校正" if corrected else ("接通" if connected else "断开")
        self._changed(f"{side} 站 {CABLES[name].label}已{action}")

    def _apply(self, key, values):
        source = self._settings_source(key)
        changed = any(getattr(source, name) != value for name, value in values.items())
        for name, value in values.items():
            setattr(source, name, value)
        self._settings[key].feedback.setText("参数已应用。")
        if changed and key[1] != "spectrum":
            self._changed(f"{DEVICE_NAMES[key]}参数已应用")
        else:
            self._refresh()

    def _record_cw(self):
        if self._can_record_cw():
            self._state.cw_observed = True
            self._log(f"已记录 A 站 CW 峰值 · {self._metrics.a.signal_freq_mhz:.3f} MHz")
            self._refresh()

    def _marker_visible(self):
        return self._metrics.spec_has_signal and abs(
            self._metrics.a.signal_freq_mhz - self._state.spec_center_mhz
        ) <= self._state.spec_span_mhz / 2

    def _can_record_cw(self):
        return self._state.sat_mode == "cw" and self._metrics.a.lnb_clock_ok and self._marker_visible()

    def _run_business(self):
        metrics = self._metrics
        self._tested = metrics.biz_ok
        ping = f"模拟 Ping 通过 · 往返 {metrics.rtt_ms:.1f} ms" if metrics.biz_ok else f"模拟 Ping 未通过 · {metrics.biz_reason}"
        rates = [
            f"{rate:.1f} Mbps" if direction.available else "中断"
            for direction, rate in ((metrics.ab, metrics.iperf_ab_mbps), (metrics.ba, metrics.iperf_ba_mbps))
        ]
        result = f"{ping}\n模拟 iPerf3 · A→B {rates[0]} / B→A {rates[1]}"
        self._business_result.setText(result)
        self._log(result.replace("\n", " · "))
        self._refresh()

    def _changed(self, message):
        before = self._metrics
        self._tested = False
        self._business_result.setText("链路状态已更新，等待复测。")
        self._log(message)
        self._refresh()
        for key, old, current in (("A", before.a, self._metrics.a), ("B", before.b, self._metrics.b)):
            if old.locked != current.locked:
                self._log(f"{key} 站已锁定" if current.locked else f"{key} 站失锁 · {current.rx_fault}")

    def _replace_scene(self, state, name, path=None):
        self._state, self._scenario_name, self._scene_path = state, name, path
        self._tested = False
        self._business_result.setText("等待运行模拟业务测试。")
        for key, panel in self._settings.items():
            panel.read_applied(self._settings_source(key))
        self._update_title()
        self._select_target(("S", "wiring"))
        self._log(f"已载入 {name}")
        self._refresh()

    def _save_scene(self):
        suggested = str(self._scene_path or Path(f"{self._scenario_name}.json"))
        name, _ = QFileDialog.getSaveFileName(self, "保存已应用的场景", suggested, "实操场景 (*.json)")
        if not name:
            return
        path = Path(name)
        if not path.suffix:
            path = path.with_suffix(".json")
        file = QSaveFile(str(path))
        data = encode_scene(self._state)
        if not file.open(QIODevice.OpenModeFlag.WriteOnly) or file.write(data) != len(data) or not file.commit():
            QMessageBox.warning(self, "场景保存失败", file.errorString())
            return
        self._scene_path, self._scenario_name = path, path.stem
        self._update_title()
        self._log(f"已保存场景 · {path.name}")

    def _open_scene(self):
        name, _ = QFileDialog.getOpenFileName(self, "打开实操场景", "", "实操场景 (*.json)")
        if not name:
            return
        path = Path(name)
        try:
            state = decode_scene(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "场景打开失败", str(error))
            return
        self._replace_scene(state, path.stem, path)

    def _missing_wire(self):
        return next(((key, name) for key in ("A", "B") for name in REQUIRED_WIRES
                     if not self._wire_ready(key, name)), None)

    def _wire_ready(self, side, name):
        wires = self._site(side).wires
        return getattr(wires, name) and not (wires.swapped and name in ("rx_coax", "tx_coax"))

    def _focus_step(self, step):
        if step == 0:
            missing = self._missing_wire()
            if missing:
                self._wiring_site.setCurrentIndex(0 if missing[0] == "A" else 1)
                self._layer.setCurrentIndex(self._layer.findData(CABLES[missing[1]].layer))
            self._select_target(("S", "wiring"))
        elif step == 1:
            self._select_target(("A", "spectrum") if self._state.sat_mode == "cw" else ("S", "satellite"))
        elif step == 2:
            if self._state.sat_mode != "carrier":
                self._select_target(("S", "satellite"))
            else:
                self._select_target(("B" if self._metrics.a.locked else "A", "uhp200"))
        else:
            self._select_target(("S", "business"))
        self._refresh()

    def _locate_fault(self):
        if self._fault_target:
            self._select_target(self._fault_target)

    def _refresh_wires(self):
        side = self._wiring_site.currentText()[0]
        for name, check in self._wire_checks.items():
            check.blockSignals(True)
            check.setChecked(self._wire_ready(side, name))
            check.setVisible(side == "A" or name != "spec_tap")
            check.blockSignals(False)
        missing = sum(not self._wire_ready(side, name) for name in REQUIRED_WIRES)
        self._wiring_note.setText(f"{side} 站还有 {missing} 条必需连线待接。" if missing else f"{side} 站必需连线已接通。")

    def _refresh_selected_wire(self):
        side, name = self._selected
        if name in CABLES:
            cable = CABLES[name]
            connected = self._wire_ready(side, name)
            swapped = self._site(side).wires.swapped and name in ("rx_coax", "tx_coax")
            status = "同轴接反" if swapped else ("已接通" if connected else "已断开")
            self._wire_title.setText(f"{side} 站 · {cable.label} · {status}")
            self._wire_ports.setText(cable.ports)
            self._wire_action.setText("校正同轴连接" if swapped else ("断开连线" if connected else "接通连线"))

    def _refresh(self):
        state = self._state
        metrics = self._metrics = compute_dual_metrics(state)
        self._update_title()
        self._topology.update_state(state, metrics)
        self._spectrum.update_state(state, metrics)
        self._refresh_wires()
        self._refresh_selected_wire()
        for key, site in (("A", metrics.a), ("B", metrics.b)):
            label = self._station_status[key]
            label.setText(f"{key} 站  {'供电' if site.uhp_pwr_ok else '断电'} · {'锁定' if site.locked else '未锁'}")
            self._tone(label, site.locked)
            lock = f"载波锁定 · {site.active_modcod.name} · Es/N0 {site.esno_db:.1f} dB" if site.locked else site.rx_fault
            signal = f"信号 {site.signal_freq_mhz:.3f} MHz · 频偏 {site.eff_offset_khz:+.1f} kHz" if site.signal_detected else "未检测到信号"
            lan = "LAN 已通" if site.lan_ok else "LAN 未通"
            self._telemetry[key, "uhp200"].setText(f"{signal}\n{lock}\n{lan}")
            modem = self._settings[key, "uhp200"]
            modem.notes["网络"].setText(f"{lan}\n基带 LAN → 路由器 → 测试电脑")
            modem.apply_button.setEnabled(site.lan_ok)
            modem.apply_button.setToolTip("" if site.lan_ok else "接通基带电源和站内 LAN 后可应用参数。")
            self._telemetry[key, "antenna"].setText(f"指向损失 {site.pointing_loss_db:.1f} dB · {'已供电' if site.ant_ok else '断电'}")
            self._telemetry[key, "router"].setText(f"{'已供电' if site.rtr_ok else '断电'} · {lan}")
            self._telemetry[key, "laptop"].setText(lan)
        carrier_label = {"off": "发信关闭", "cw": "发送 CW 单音", "carrier": "转发调制载波"}[state.sat_mode]
        self._telemetry["S", "satellite"].setText(f"当前发信 · {carrier_label}")
        carrier_fault = state.sat_mode == "carrier" and not metrics.biz_ok
        self._business_status.setText("双向 IP 可用" if metrics.biz_ok else ("业务中断" if carrier_fault else "业务待通"))
        self._tone(self._business_status, metrics.biz_ok, carrier_fault)
        marker = self._marker_visible()
        if marker:
            peak = f" · CW 高于底噪 {metrics.a.cw_snr_db:.1f} dB" if state.sat_mode == "cw" else ""
            self._marker.setText(f"M1 · {metrics.a.signal_freq_mhz:.3f} MHz{peak}")
        else:
            self._marker.setText("信号在显示跨度之外。" if metrics.spec_has_signal else "频谱仪当前只读到底噪。")
        self._confirm_cw.setEnabled(self._can_record_cw())
        for key, title, direction, rate in (
            ("AB", "A → B", metrics.ab, metrics.iperf_ab_mbps), ("BA", "B → A", metrics.ba, metrics.iperf_ba_mbps),
        ):
            label = self._directions[key]
            label.setText(f"{title} · 可用 · 预计 {rate:.1f} Mbps" if direction.available else f"{title} · 中断\n{direction.reason}")
            self._tone(label, direction.available)

        missing = self._missing_wire()
        complete = (missing is None, state.cw_observed, metrics.a.locked and metrics.b.locked, self._tested and metrics.biz_ok)
        current = next((index for index, done in enumerate(complete) if not done), len(complete))
        for i, button in enumerate(self._step_buttons):
            stage = "已完成" if complete[i] else ("当前任务" if i == current else "待完成")
            button.setText(f"{i+1}. {STEPS[i]}\n{stage}")
            button.setChecked(i == current)
        self._update_hint(missing)

    def _update_hint(self, missing):
        state, metrics = self._state, self._metrics
        if state.sat_mode == "carrier" and not metrics.biz_ok:
            issue = metrics.ba if metrics.ab.available else metrics.ab
            text, target = issue.reason, issue.target
        elif missing:
            text, target = f"接线检查 · 接通 {missing[0]} 站{CABLES[missing[1]].label}", missing
        elif not state.cw_observed:
            if state.sat_mode != "cw":
                text, target = "检查频谱 · 在卫星设置里应用 CW 单音", ("S", "satellite")
            elif not state.site_a.wires.spec_tap:
                text, target = "检查频谱 · 接通 A 站频谱监测支路", ("A", "spec_tap")
            elif not metrics.a.lnb_powered or not metrics.a.lnb_clock_ok:
                text, target = "检查频谱 · 核对 A 站 LNB 馈电和 10 MHz 参考", ("A", "uhp200")
            elif not metrics.spec_has_signal:
                text, target = "检查频谱 · 调整 A 站天线指向，直到出现信号", ("A", "antenna")
            else:
                text, target = "检查频谱 · 找到单音峰值并点击「记录 CW 峰值」", ("A", "spectrum")
        elif state.sat_mode != "carrier":
            text, target = "载波调试 · 应用双向调制载波，再到两站基带启用发射", ("S", "satellite")
        elif not self._tested:
            text, target = "双向路径已通 · 运行模拟 Ping / iPerf3 完成验证", ("S", "business")
        else:
            text, target = "双向业务已验证 · 可断开 A 站 TX 练习定位和恢复", ("A", "tx_coax")
        self._hint.setText(text)
        self._hint.setStyleSheet("color: #97501e; font-weight: 600;" if state.sat_mode == "carrier" and not metrics.biz_ok else "")
        self._fault_target = target
        self._locate.setEnabled(target is not None)

    @staticmethod
    def _tone(label, okay, fault=False):
        fill, text = ("#e7f5ef", "#126455") if okay else ("#edf2fa", "#435975")
        if fault:
            fill, text = "#fff0df", "#97501e"
        label.setStyleSheet(f"background: {fill}; color: {text}; border-radius: 6px; padding: 5px 8px;")
