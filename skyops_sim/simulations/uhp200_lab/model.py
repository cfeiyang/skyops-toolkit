"""UHP-200 全链路实操台仿真模型（支持 eNSP 风格自由摆放设备、选线缆弹端口连线 + 4 阶段实验流程）。"""

from __future__ import annotations

from dataclasses import dataclass, field
import math


@dataclass(frozen=True)
class ModcodSpec:
    name: str
    thresh_db: float
    spectral_eff: float


@dataclass(frozen=True)
class PortDef:
    port_id: str
    device: str
    label: str
    kind: str  # "pwr" | "coax" | "eth" | "debug"


MODCODS: tuple[ModcodSpec, ...] = (
    ModcodSpec("32APSK 3/4", 12.7, 3.70),
    ModcodSpec("16APSK 3/4", 10.2, 2.96),
    ModcodSpec("8PSK 3/4", 7.9, 2.23),
    ModcodSpec("8PSK 2/3", 6.6, 1.98),
    ModcodSpec("QPSK 3/4", 4.0, 1.49),
    ModcodSpec("QPSK 1/2", 1.0, 0.99),
    ModcodSpec("QPSK 1/4", -2.3, 0.49),
)

ALL_DEVICES: tuple[str, ...] = ("power", "satellite", "antenna", "spectrum", "uhp200", "router", "laptop")

DEVICE_META: dict[str, tuple[str, str]] = {
    "power": ("电源排插", "power"),
    "satellite": ("MEO 卫星", "satellite.png"),
    "antenna": ("室外天线+ODU", "antenna.png"),
    "spectrum": ("功分器+频谱仪", "spectrum_analyzer.png"),
    "uhp200": ("UHP-200 基带", "uhp200.png"),
    "router": ("路由器", "router.png"),
    "laptop": ("测试电脑 PC", "laptop.png"),
}

PORTS: dict[str, PortDef] = {
    "pwr_1": PortDef("pwr_1", "power", "AC/DC-1", "pwr"),
    "pwr_2": PortDef("pwr_2", "power", "AC/DC-2", "pwr"),
    "pwr_3": PortDef("pwr_3", "power", "AC/DC-3", "pwr"),
    "ant_pwr": PortDef("ant_pwr", "antenna", "PWR-IN", "pwr"),
    "ant_dbg": PortDef("ant_dbg", "antenna", "DEBUG", "debug"),
    "ant_rx": PortDef("ant_rx", "antenna", "Rx-OUT", "coax"),
    "ant_tx": PortDef("ant_tx", "antenna", "Tx-IN", "coax"),
    "spec_in": PortDef("spec_in", "spectrum", "RF-IN", "coax"),
    "spec_dc_out": PortDef("spec_dc_out", "spectrum", "DC-Pass", "coax"),
    "spec_iso_out": PortDef("spec_iso_out", "spectrum", "ISO(无DC)", "coax"),
    "uhp_pwr": PortDef("uhp_pwr", "uhp200", "24V-IN", "pwr"),
    "uhp_rx": PortDef("uhp_rx", "uhp200", "IF-Rx1", "coax"),
    "uhp_tx": PortDef("uhp_tx", "uhp200", "IF-Tx", "coax"),
    "uhp_lan": PortDef("uhp_lan", "uhp200", "GE0/0/1", "eth"),
    "rtr_pwr": PortDef("rtr_pwr", "router", "PWR-IN", "pwr"),
    "rtr_wan": PortDef("rtr_wan", "router", "WAN0", "eth"),
    "rtr_lan": PortDef("rtr_lan", "router", "LAN1", "eth"),
    "pc_lan": PortDef("pc_lan", "laptop", "ETH0", "eth"),
    "pc_dbg": PortDef("pc_dbg", "laptop", "COM/DBG", "debug"),
}

STANDARD_CONNECTIONS: tuple[tuple[str, str], ...] = (
    ("pwr_1", "ant_pwr"),
    ("pwr_2", "uhp_pwr"),
    ("pwr_3", "rtr_pwr"),
    ("ant_rx", "spec_in"),
    ("spec_dc_out", "uhp_rx"),
    ("uhp_tx", "ant_tx"),
    ("uhp_lan", "rtr_wan"),
    ("rtr_lan", "pc_lan"),
    ("pc_dbg", "ant_dbg"),
)

DEFAULT_POSITIONS: dict[str, tuple[float, float]] = {
    "power": (0.50, 0.12),
    "satellite": (0.14, 0.34),
    "antenna": (0.44, 0.38),
    "spectrum": (0.78, 0.38),
    "laptop": (0.16, 0.78),
    "router": (0.46, 0.78),
    "uhp200": (0.78, 0.78),
}


def default_connections() -> list[tuple[str, str]]:
    return [tuple(pair) for pair in STANDARD_CONNECTIONS]


def device_ports(device: str, kind: str | None = None) -> list[PortDef]:
    return [p for p in PORTS.values() if p.device == device and (kind is None or p.kind == kind)]


def validate_port_connection(p1: str, p2: str, existing: list[tuple[str, str]]) -> tuple[bool, str]:
    if p1 == p2:
        return False, "不能把端口连到它自己。"
    d1, d2 = PORTS.get(p1), PORTS.get(p2)
    if d1 is None or d2 is None:
        return False, "未知端口。"
    if d1.device == d2.device:
        return False, "同一台设备的两个接口不能互连。"
    if d1.kind != d2.kind:
        names = {"pwr": "电源线", "coax": "射频同轴线", "eth": "网线", "debug": "调试线"}
        return False, f"线缆类型不匹配：{names[d1.kind]}端口不能连接到{names[d2.kind]}端口。"
    for a, b in existing:
        if (a == p1 and b == p2) or (a == p2 and b == p1):
            return False, "这两个接口已经连接。"
        if p1 in (a, b):
            return False, f"接口 {d1.label} 已被占用，请先删除旧连线。"
        if p2 in (a, b):
            return False, f"接口 {d2.label} 已被占用，请先删除旧连线。"
    return True, f"已连接：{DEVICE_META[d1.device][0]}({d1.label}) ↔ {DEVICE_META[d2.device][0]}({d2.label})"


@dataclass
class WireState:
    antenna_pwr: bool = True
    antenna_debug: bool = True
    rx_coax: bool = True
    tx_coax: bool = True
    spec_coax: bool = True
    uhp_pwr: bool = True
    uhp_to_router: bool = True
    router_pwr: bool = True
    router_to_pc: bool = True
    direct_pc_uhp: bool = False
    swapped: bool = False
    splitter_dc_wrong: bool = False


@dataclass
class UhpConfig:
    rx_freq_mhz: float = 1250.0
    symbol_rate_msps: float = 10.0
    rolloff: float = 0.20
    acm: bool = True
    manual_modcod: str = "8PSK 3/4"
    tx_on: bool = True
    cw_mode: bool = False
    tx_freq_mhz: float = 1450.0
    tx_level_dbm: float = -15.0
    lnb_dc: bool = True
    lnb_10m: bool = True
    buc_pwr: bool = True


@dataclass
class UhpLabState:
    stage: int = 3
    sat_mode: str = "carrier"  # "off" | "cw" | "carrier"
    band: str = "ka"
    eirp_dbw: float = 48.0
    rain_fade_db: float = 2.0
    gt_dbk: float = 12.0
    doppler_khz: float = 8.0
    pointing_err_deg: float = 0.0
    spec_center_mhz: float = 1250.0
    spec_span_mhz: float = 30.0
    placed_devices: set[str] = field(default_factory=lambda: set(ALL_DEVICES))
    device_positions: dict[str, tuple[float, float]] = field(default_factory=lambda: dict(DEFAULT_POSITIONS))
    connections: list[tuple[str, str]] = field(default_factory=default_connections)
    wires: WireState = field(default_factory=WireState)
    cfg: UhpConfig = field(default_factory=UhpConfig)


def sync_wires_from_connections(state: UhpLabState) -> WireState:
    # Filter connections whose endpoints are both placed on canvas
    valid_conns: list[tuple[str, str]] = []
    for a, b in state.connections:
        if PORTS[a].device in state.placed_devices and PORTS[b].device in state.placed_devices:
            valid_conns.append((a, b))
    state.connections = valid_conns

    adj: dict[str, str] = {}
    for a, b in valid_conns:
        adj[a] = b
        adj[b] = a

    def linked(p1: str, p2: str) -> bool:
        return adj.get(p1) == p2

    def powered(port_id: str) -> bool:
        return adj.get(port_id, "").startswith("pwr_")

    w = WireState(
        antenna_pwr=("antenna" in state.placed_devices) and powered("ant_pwr"),
        uhp_pwr=("uhp200" in state.placed_devices) and powered("uhp_pwr"),
        router_pwr=("router" in state.placed_devices) and powered("rtr_pwr"),
        antenna_debug=linked("ant_dbg", "pc_dbg"),
        rx_coax=False,
        tx_coax=False,
        spec_coax=False,
        uhp_to_router=False,
        router_to_pc=False,
        direct_pc_uhp=False,
        swapped=False,
        splitter_dc_wrong=False,
    )

    ant_rx_peer = adj.get("ant_rx")
    if ant_rx_peer == "uhp_rx":
        w.rx_coax = True
    elif ant_rx_peer == "spec_in":
        w.spec_coax = True
        if adj.get("spec_dc_out") == "uhp_rx":
            w.rx_coax = True
        elif adj.get("spec_iso_out") == "uhp_rx":
            w.rx_coax = True
            w.splitter_dc_wrong = True
        elif adj.get("spec_dc_out") == "uhp_tx" or adj.get("spec_iso_out") == "uhp_tx":
            w.swapped = True
    elif ant_rx_peer == "uhp_tx":
        w.swapped = True

    uhp_tx_peer = adj.get("uhp_tx")
    if uhp_tx_peer == "ant_tx":
        w.tx_coax = True
    elif uhp_tx_peer == "ant_rx" or adj.get("ant_tx") == "uhp_rx":
        w.swapped = True

    if linked("uhp_lan", "pc_lan"):
        w.direct_pc_uhp = True
    else:
        w.uhp_to_router = adj.get("uhp_lan") in ("rtr_wan", "rtr_lan")
        w.router_to_pc = adj.get("pc_lan") in ("rtr_wan", "rtr_lan")

    state.wires = w
    return w


@dataclass(frozen=True)
class UhpLabMetrics:
    fspl_db: float
    pointing_loss_db: float
    splitter_loss_db: float
    sr_dbhz: float
    cn0_dbhz: float
    raw_esno_db: float
    esno_db: float
    cw_snr_db: float
    eff_offset_khz: float
    sat_present: bool
    ant_ok: bool
    ant_debug_ok: bool
    pwr_ok: bool
    router_ok: bool
    lan_ok: bool
    rx_wire_ok: bool
    tx_wire_ok: bool
    spec_has_signal: bool
    lnb_powered: bool
    lnb_clock_ok: bool
    locked: bool
    active_modcod: ModcodSpec | None
    margin_db: float
    rx_fault: str | None
    tx_status: str
    tx_warn: str | None
    rate_mbps: float
    occupied_bw_mhz: float
    biz_ok: bool
    biz_reason: str
    rtt_ms: float
    iperf_mbps: float


def compute_uhp_metrics(state: UhpLabState) -> UhpLabMetrics:
    w = sync_wires_from_connections(state)
    sat_present = "satellite" in state.placed_devices

    fspl_db = 204.5 if state.band == "ka" else 200.0
    pointing_loss_db = min(24.0, 12.0 * (abs(state.pointing_err_deg) / 1.2) ** 2)
    splitter_loss_db = 3.5 if w.spec_coax else 0.0
    misc_loss_db = 2.0

    sr_msps = max(0.3, float(state.cfg.symbol_rate_msps))
    sr_dbhz = 10.0 * math.log10(sr_msps * 1e6)
    eff_splitter_deg = 0.5 if w.spec_coax else 0.0
    cn0_dbhz = (
        state.eirp_dbw
        - fspl_db
        - state.rain_fade_db
        - pointing_loss_db
        - eff_splitter_deg
        - misc_loss_db
        + state.gt_dbk
        + 228.6
    )
    raw_esno_db = cn0_dbhz - sr_dbhz
    cw_snr_db = cn0_dbhz - 40.0
    ro_penalty = 0.1 if abs(state.cfg.rolloff - 0.05) < 1e-6 else 0.0

    ant_ok = w.antenna_pwr
    ant_debug_ok = ant_ok and w.antenna_debug
    pwr_ok = w.uhp_pwr
    router_ok = w.router_pwr
    lan_ok = pwr_ok and ("laptop" in state.placed_devices) and (w.direct_pc_uhp or (w.uhp_to_router and router_ok and w.router_to_pc))

    rx_wire_ok = w.rx_coax and not w.swapped
    tx_wire_ok = w.tx_coax and not w.swapped

    lnb_powered = ant_ok and pwr_ok and rx_wire_ok and state.cfg.lnb_dc and (not w.splitter_dc_wrong)
    lnb_clock_ok = lnb_powered and state.cfg.lnb_10m
    eff_offset_khz = state.doppler_khz if lnb_clock_ok else (state.doppler_khz + 185.0)

    spec_has_signal = (
        sat_present
        and w.spec_coax
        and ant_ok
        and lnb_powered
        and state.sat_mode in ("cw", "carrier")
        and pointing_loss_db < 18.0
    )

    rx_fault: str | None = None
    if not sat_present:
        rx_fault = "画布上未放置 MEO 卫星"
    elif "uhp200" not in state.placed_devices:
        rx_fault = "画布上未放置 UHP-200 基带"
    elif not pwr_ok:
        rx_fault = "UHP-200 未接电源线（请用电源线连接 电源排插 ↔ UHP-200 24V-IN）"
    elif "antenna" not in state.placed_devices:
        rx_fault = "画布上未放置室外天线"
    elif not ant_ok:
        rx_fault = "室外天线未接电源线"
    elif w.swapped:
        rx_fault = "射频同轴线接反（天线 Rx/Tx 与基带 IF-Rx1/IF-Tx 接反）"
    elif not w.rx_coax:
        rx_fault = "基带 IF-Rx1 未接入下行同轴信号"
    elif w.splitter_dc_wrong:
        rx_fault = "基带 IF-Rx1 误接在功分器 ISO(无DC) 口，LNB 直流馈电被阻断"
    elif not state.cfg.lnb_dc:
        rx_fault = "UHP-200 界面中关闭了 LNB DC 馈电"
    elif not state.cfg.lnb_10m:
        rx_fault = f"Rx 10 MHz 参考时钟关闭，频偏超限 ({eff_offset_khz:+.1f} kHz)"
    elif state.sat_mode == "off":
        rx_fault = "卫星暂未发信号（处于阶段 1 上电接线）"
    elif state.sat_mode == "cw":
        rx_fault = "卫星当前下发纯单音 CW（用于频谱仪找星，尚未切调制载波）"

    locked = False
    active_modcod: ModcodSpec | None = None
    margin_db = 0.0
    esno_db = -99.0 if rx_fault else raw_esno_db

    if rx_fault is None:
        if state.cfg.acm:
            for spec in MODCODS:
                if esno_db >= (spec.thresh_db + ro_penalty):
                    active_modcod = spec
                    locked = True
                    margin_db = esno_db - (spec.thresh_db + ro_penalty)
                    break
            if not locked:
                rx_fault = f"接收 Es/N0 ({esno_db:.1f} dB) 低于最低门限 (-2.3 dB)"
        else:
            target = next((m for m in MODCODS if m.name == state.cfg.manual_modcod), MODCODS[2])
            need = target.thresh_db + ro_penalty
            if esno_db >= need:
                active_modcod = target
                locked = True
                margin_db = esno_db - need
            else:
                rx_fault = f"ACM 关闭，Es/N0 ({esno_db:.1f} dB) 低于 {target.name} ({need:.1f} dB)"

    tx_status = "OK"
    tx_warn: str | None = None
    if not pwr_ok or not ant_ok:
        tx_status = "FAULT"
        tx_warn = "基带或天线未通电"
    elif not state.cfg.tx_on:
        tx_status = "WARN"
        tx_warn = "发射机已关闭 (TX OFF)"
    elif w.swapped:
        tx_status = "FAULT"
        tx_warn = "Rx/Tx 同轴接反"
    elif not w.tx_coax:
        tx_status = "FAULT"
        tx_warn = "未连接基带 IF-Tx → 天线 Tx-IN 同轴线"
    elif not state.cfg.buc_pwr:
        tx_status = "FAULT"
        tx_warn = "BUC 24V/10MHz 未开启"
    elif state.cfg.tx_level_dbm > -8.0:
        tx_status = "WARN"
        tx_warn = f"Tx Level ({state.cfg.tx_level_dbm:.1f} dBm) 过高，BUC 饱和风险"
    elif state.cfg.tx_level_dbm < -30.0:
        tx_status = "WARN"
        tx_warn = f"Tx Level ({state.cfg.tx_level_dbm:.1f} dBm) 过低"

    rate_mbps = sr_msps * active_modcod.spectral_eff if (locked and active_modcod) else 0.0
    occupied_bw_mhz = sr_msps * (1.0 + state.cfg.rolloff)

    biz_ok = False
    if "laptop" not in state.placed_devices:
        biz_reason = "画布上未放置测试电脑 PC"
    elif not lan_ok:
        if not pwr_ok:
            biz_reason = "UHP-200 未通电"
        elif not w.direct_pc_uhp and not w.router_pwr:
            biz_reason = "路由器未通电（请用电源线给路由器供电，或用网线将 PC 直连基带 GE0/0/1）"
        elif not w.direct_pc_uhp and not w.uhp_to_router:
            biz_reason = "未用网线连接 UHP-200(GE0/0/1) ↔ 路由器(WAN0)"
        else:
            biz_reason = "未用网线连接 路由器(LAN1) ↔ 测试电脑(ETH0)"
    elif not locked:
        biz_reason = f"卫星下行未锁定（{rx_fault}）"
    elif tx_status == "FAULT" or not state.cfg.tx_on:
        biz_reason = f"卫星上行异常（{tx_warn}）"
    elif state.cfg.tx_level_dbm < -30.0:
        biz_reason = "发信电平过低，Ping 超时"
    else:
        biz_ok = True
        biz_reason = "端到端双向卫星链路畅通" + ("（PC 直连基带）" if w.direct_pc_uhp else "（经路由器转发）")

    rtt_ms = 151.0 + (2.5 if state.rain_fade_db > 6.0 else 0.0)
    iperf_mbps = rate_mbps * 0.91 if biz_ok else 0.0

    return UhpLabMetrics(
        fspl_db=fspl_db,
        pointing_loss_db=pointing_loss_db,
        splitter_loss_db=splitter_loss_db,
        sr_dbhz=sr_dbhz,
        cn0_dbhz=cn0_dbhz,
        raw_esno_db=raw_esno_db,
        esno_db=esno_db,
        cw_snr_db=cw_snr_db,
        eff_offset_khz=eff_offset_khz,
        sat_present=sat_present,
        ant_ok=ant_ok,
        ant_debug_ok=ant_debug_ok,
        pwr_ok=pwr_ok,
        router_ok=router_ok,
        lan_ok=lan_ok,
        rx_wire_ok=rx_wire_ok,
        tx_wire_ok=tx_wire_ok,
        spec_has_signal=spec_has_signal,
        lnb_powered=lnb_powered,
        lnb_clock_ok=lnb_clock_ok,
        locked=locked,
        active_modcod=active_modcod,
        margin_db=margin_db,
        rx_fault=rx_fault,
        tx_status=tx_status,
        tx_warn=tx_warn,
        rate_mbps=rate_mbps,
        occupied_bw_mhz=occupied_bw_mhz,
        biz_ok=biz_ok,
        biz_reason=biz_reason,
        rtt_ms=rtt_ms,
        iperf_mbps=iperf_mbps,
    )


def apply_stage(state: UhpLabState, stage: int) -> str:
    state.stage = stage
    if stage == 1:
        state.sat_mode = "off"
        return "STAGE 1: eNSP 拓扑搭建与上电接线"
    if stage == 2:
        state.sat_mode = "cw"
        state.pointing_err_deg = 0.8
        return "STAGE 2: 卫星下发单音 CW，请在频谱仪抓尖峰并微调天线指向"
    if stage == 3:
        state.sat_mode = "carrier"
        state.pointing_err_deg = 0.0
        return "STAGE 3: 卫星切换调制载波，请在 UHP-200 界面核对 LOCK"
    state.sat_mode = "carrier"
    state.pointing_err_deg = 0.0
    return "STAGE 4: 双向载波建立，请双击测试电脑运行 Ping / iPerf3"


def apply_scenario(state: UhpLabState, scenario: str) -> str:
    state.eirp_dbw = 48.0
    state.rain_fade_db = 2.0
    state.gt_dbk = 12.0
    state.doppler_khz = 8.0
    state.pointing_err_deg = 0.0
    state.sat_mode = "carrier"
    state.stage = 3
    state.placed_devices = set(ALL_DEVICES)
    state.device_positions = dict(DEFAULT_POSITIONS)
    state.connections = default_connections()
    state.cfg.lnb_dc = True
    state.cfg.lnb_10m = True
    state.cfg.buc_pwr = True
    state.cfg.tx_on = True
    state.cfg.tx_level_dbm = -15.0
    state.cfg.acm = True
    state.cfg.symbol_rate_msps = 10.0

    if scenario == "blank":
        state.placed_devices = set()
        state.connections = []
        state.stage = 1
        state.sat_mode = "off"
        return "eNSP: 已新建空白拓扑画布！请从左侧设备栏点选放置设备，再选线缆连线"
    if scenario == "empty_wires":
        state.connections = []
        state.stage = 1
        state.sat_mode = "off"
        return "eNSP: 已清空全部连线（保留设备），请从左侧选线缆点击设备弹出接口连线"
    if scenario == "rain":
        state.rain_fade_db = 11.5
        return "SCENARIO: 注入暴雨衰减 11.5 dB"
    if scenario == "lnb_off":
        state.cfg.lnb_dc = False
        return "SCENARIO: 关闭 LNB 18V 直流馈电"
    if scenario == "no_10m":
        state.cfg.lnb_10m = False
        return "SCENARIO: 关闭 Rx 10 MHz 参考时钟"
    if scenario == "router_off":
        state.connections = [c for c in state.connections if "rtr_pwr" not in c]
        return "SCENARIO: 拆除路由器电源线（基带仍锁定，但电脑业务中断）"
    return "eNSP: 已加载标准中轨卫星全链路拓扑"
