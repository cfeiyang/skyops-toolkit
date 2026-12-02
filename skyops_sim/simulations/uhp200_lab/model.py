"""UHP-200 双地对称卫星全链路仿真模型（左 A 站相控阵 ↔ 顶部 MEO 卫星 ↔ 右 B 站抛物面）。"""

from __future__ import annotations

from dataclasses import dataclass, field
import math


@dataclass(frozen=True)
class ModcodSpec:
    name: str
    thresh_db: float
    spectral_eff: float


MODCODS: tuple[ModcodSpec, ...] = (
    ModcodSpec("32APSK 3/4", 12.7, 3.70),
    ModcodSpec("16APSK 3/4", 10.2, 2.96),
    ModcodSpec("8PSK 3/4", 7.9, 2.23),
    ModcodSpec("8PSK 2/3", 6.6, 1.98),
    ModcodSpec("QPSK 3/4", 4.0, 1.49),
    ModcodSpec("QPSK 1/2", 1.0, 0.99),
    ModcodSpec("QPSK 1/4", -2.3, 0.49),
)

ACQUISITION_RANGE_KHZ = 100.0  # 实操模型的捕获窗口

REQUIRED_WIRES = ("ant_pwr", "uhp_pwr", "rtr_pwr", "rx_coax", "tx_coax", "uhp_to_rtr", "rtr_to_pc")


@dataclass
class SiteWires:
    ant_pwr: bool = True
    uhp_pwr: bool = True
    rtr_pwr: bool = True
    ant_debug: bool = True
    rx_coax: bool = True
    tx_coax: bool = True
    spec_tap: bool = True  # 仅 A 站默认开启频谱监测支路
    uhp_to_rtr: bool = True
    rtr_to_pc: bool = True
    swapped: bool = False


@dataclass
class SiteConfig:
    name: str
    antenna_type: str  # "相控阵天线" | "抛物面天线"
    gt_dbk: float = 12.0
    rain_fade_db: float = 2.0
    pointing_err_deg: float = 0.0
    rx_freq_mhz: float = 1250.0
    tx_freq_mhz: float = 1450.0
    symbol_rate_msps: float = 10.0
    tx_symbol_rate_msps: float = 10.0
    rolloff: float = 0.20
    acm: bool = True
    manual_modcod: str = "8PSK 3/4"
    tx_on: bool = True
    tx_level_dbm: float = -15.0
    lnb_dc: bool = True
    lnb_10m: bool = True
    buc_pwr: bool = True
    wires: SiteWires = field(default_factory=SiteWires)


@dataclass
class UhpLabState:
    stage: int = 3  # 1=上电自检, 2=卫星下发单音, 3=双向载波锁定, 4=双端业务测试
    sat_mode: str = "carrier"  # "off" | "cw" | "carrier"
    band: str = "ka"
    sat_eirp_dbw: float = 48.0
    doppler_khz: float = 8.0
    spec_center_mhz: float = 1250.0
    spec_span_mhz: float = 30.0
    beacon_freq_mhz: float = 1250.0
    ab_if_shift_mhz: float = 0.0
    ba_if_shift_mhz: float = 0.0
    cw_observed: bool = False
    active_uhp_site: str = "A"  # "A" | "B"
    site_a: SiteConfig = field(
        default_factory=lambda: SiteConfig(
            name="A站 · 外场/船载 (相控阵)",
            antenna_type="相控阵天线",
            gt_dbk=11.5,
            rain_fade_db=2.0,
            rx_freq_mhz=1250.0,
            tx_freq_mhz=1450.0,
            wires=SiteWires(spec_tap=True),
        )
    )
    site_b: SiteConfig = field(
        default_factory=lambda: SiteConfig(
            name="B站 · 地面信关站 (抛物面)",
            antenna_type="抛物面天线",
            gt_dbk=15.0,
            rain_fade_db=1.5,
            rx_freq_mhz=1450.0,
            tx_freq_mhz=1250.0,
            wires=SiteWires(spec_tap=False),
        )
    )


@dataclass(frozen=True)
class SiteMetrics:
    fspl_db: float
    pointing_loss_db: float
    sr_dbhz: float
    cn0_dbhz: float
    raw_esno_db: float
    esno_db: float
    cw_snr_db: float
    eff_offset_khz: float
    signal_freq_mhz: float
    signal_detected: bool
    ant_ok: bool
    ant_debug_ok: bool
    uhp_pwr_ok: bool
    rtr_ok: bool
    lan_ok: bool
    rx_wire_ok: bool
    tx_wire_ok: bool
    lnb_powered: bool
    lnb_clock_ok: bool
    locked: bool
    active_modcod: ModcodSpec | None
    margin_db: float
    rx_fault: str | None
    rx_fault_at: str
    tx_status: str  # "OK" | "WARN" | "FAULT"
    tx_warn: str | None
    rate_mbps: float
    occupied_bw_mhz: float


@dataclass(frozen=True)
class LinkDirection:
    available: bool
    reason: str
    target: tuple[str, str] | None = None


@dataclass(frozen=True)
class DualSiteMetrics:
    a: SiteMetrics
    b: SiteMetrics
    spec_has_signal: bool
    ab: LinkDirection
    ba: LinkDirection
    biz_ok: bool
    biz_reason: str
    rtt_ms: float
    iperf_ab_mbps: float
    iperf_ba_mbps: float


@dataclass(frozen=True)
class Transmitter:
    status: str
    warning: str | None
    power_delta_db: float
    fault_at: str = "uhp200"


def _compute_site_tx(site: SiteConfig) -> Transmitter:
    w = site.wires
    if not w.uhp_pwr:
        return Transmitter("FAULT", "基带断电", -99.0, "uhp_pwr")
    if not w.ant_pwr:
        return Transmitter("FAULT", "天线断电", -99.0, "ant_pwr")
    if not site.tx_on:
        return Transmitter("WARN", "发射机关闭 (TX OFF)", -99.0)
    if w.swapped:
        return Transmitter("FAULT", "Rx/Tx 同轴接反", -99.0, "tx_coax")
    if not w.tx_coax:
        return Transmitter("FAULT", "TX 同轴线断开", -99.0, "tx_coax")
    if not site.buc_pwr:
        return Transmitter("FAULT", "BUC 供电或参考未开启", -99.0)
    delta = site.tx_level_dbm - (-15.0)
    if site.tx_level_dbm > -8.0:
        return Transmitter("WARN", f"发射电平 {site.tx_level_dbm:.1f} dBm 过高", min(3.0, delta))
    if site.tx_level_dbm < -30.0:
        return Transmitter("WARN", f"发射电平 {site.tx_level_dbm:.1f} dBm 偏低", delta)
    return Transmitter("OK", None, delta)


def _compute_one_site(
    state: UhpLabState,
    rx_site: SiteConfig,
    peer_site: SiteConfig,
    tx: Transmitter,
    peer_tx: Transmitter,
    if_shift_mhz: float,
) -> SiteMetrics:
    w = rx_site.wires
    fspl_db = 204.5 if state.band == "ka" else 200.0
    pointing_loss_db = min(24.0, 12.0 * (abs(rx_site.pointing_err_deg) / 1.2) ** 2)
    peer_pointing_loss = min(24.0, 12.0 * (abs(peer_site.pointing_err_deg) / 1.2) ** 2)
    misc_loss_db = 2.0

    sr_msps = max(0.3, float(rx_site.symbol_rate_msps))
    sr_dbhz = 10.0 * math.log10(sr_msps * 1e6)

    # 载波模式下，对端发射电平、雨衰与指向会影响经卫星转发后的下行 EIRP；单音模式下由卫星直接下发信标单音
    uplink_penalty = 0.0
    if state.sat_mode == "carrier":
        uplink_penalty = max(-4.0, -peer_tx.power_delta_db) + max(0.0, peer_site.rain_fade_db - 2.0) * 0.5 + peer_pointing_loss * 0.5

    cn0_dbhz = (
        state.sat_eirp_dbw
        - uplink_penalty
        - fspl_db
        - rx_site.rain_fade_db
        - pointing_loss_db
        - misc_loss_db
        + rx_site.gt_dbk
        + 228.6
    )
    raw_esno_db = cn0_dbhz - sr_dbhz
    cw_snr_db = (state.sat_eirp_dbw - fspl_db - rx_site.rain_fade_db - pointing_loss_db - misc_loss_db + rx_site.gt_dbk + 228.6) - 40.0
    ro_penalty = 0.1 if abs(rx_site.rolloff - 0.05) < 1e-6 else 0.0

    ant_ok = w.ant_pwr
    ant_debug_ok = ant_ok and w.ant_debug and w.rtr_pwr and w.rtr_to_pc
    uhp_pwr_ok = w.uhp_pwr
    rtr_ok = w.rtr_pwr
    lan_ok = uhp_pwr_ok and w.uhp_to_rtr and rtr_ok and w.rtr_to_pc

    rx_wire_ok = w.rx_coax and not w.swapped
    tx_wire_ok = w.tx_coax and not w.swapped
    lnb_powered = ant_ok and uhp_pwr_ok and rx_wire_ok and rx_site.lnb_dc
    lnb_clock_ok = lnb_powered and rx_site.lnb_10m
    frequency_shift = state.doppler_khz if lnb_clock_ok else state.doppler_khz + 185.0
    nominal_frequency = state.beacon_freq_mhz if state.sat_mode == "cw" else peer_site.tx_freq_mhz + if_shift_mhz
    signal_frequency = nominal_frequency + frequency_shift / 1000.0
    eff_offset_khz = (signal_frequency - rx_site.rx_freq_mhz) * 1000.0
    peer_transmitting = peer_site.tx_on and peer_tx.status != "FAULT"
    signal_detected = lnb_powered and pointing_loss_db < 18.0 and (
        state.sat_mode == "cw" or (state.sat_mode == "carrier" and peer_transmitting)
    )

    rx_fault = None
    rx_fault_at = "uhp200"
    if not uhp_pwr_ok:
        rx_fault, rx_fault_at = "基带 24V 电源已断开", "uhp_pwr"
    elif not ant_ok:
        rx_fault, rx_fault_at = f"{rx_site.antenna_type}电源已断开", "ant_pwr"
    elif w.swapped:
        rx_fault, rx_fault_at = "Rx / Tx 同轴线接反", "rx_coax"
    elif not w.rx_coax:
        rx_fault, rx_fault_at = "RX 同轴线已断开", "rx_coax"
    elif not rx_site.lnb_dc:
        rx_fault = "LNB DC 馈电已关闭，室外 LNB 掉电"
    elif not rx_site.lnb_10m:
        rx_fault = "RX 10 MHz 参考时钟关闭"
    elif state.sat_mode == "off":
        rx_fault, rx_fault_at = "卫星发信关闭", "satellite"
    elif state.sat_mode == "cw":
        rx_fault, rx_fault_at = "当前下发 CW 单音，等待调制载波", "satellite"
    elif not peer_transmitting:
        rx_fault, rx_fault_at = f"对端无上行载波 · {peer_tx.warning}", "peer_tx"
    elif not signal_detected:
        rx_fault, rx_fault_at = "指向偏差过大，未检测到信号", "antenna"
    elif abs(eff_offset_khz) > ACQUISITION_RANGE_KHZ:
        rx_fault = f"接收频偏 {eff_offset_khz:+.1f} kHz 超出捕获范围"
    elif not math.isclose(rx_site.symbol_rate_msps, peer_site.tx_symbol_rate_msps, abs_tol=0.001):
        rx_fault = f"RX 符号率 {rx_site.symbol_rate_msps:g} 与对端 TX {peer_site.tx_symbol_rate_msps:g} Msps 不符"

    locked = False
    active_modcod: ModcodSpec | None = None
    margin_db = 0.0
    esno_db = -99.0 if rx_fault else raw_esno_db

    if rx_fault is None:
        if rx_site.acm:
            for spec in MODCODS:
                if esno_db >= (spec.thresh_db + ro_penalty):
                    active_modcod = spec
                    locked = True
                    margin_db = esno_db - (spec.thresh_db + ro_penalty)
                    break
            if not locked:
                rx_fault = f"接收 Es/N0 ({esno_db:.1f} dB) 低于最低门限 (-2.3 dB)"
        else:
            target = next((m for m in MODCODS if m.name == rx_site.manual_modcod), MODCODS[2])
            need = target.thresh_db + ro_penalty
            if esno_db >= need:
                active_modcod = target
                locked = True
                margin_db = esno_db - need
            else:
                rx_fault = f"ACM 关闭，Es/N0 ({esno_db:.1f} dB) 低于 {target.name} ({need:.1f} dB)"

    rate_mbps = sr_msps * active_modcod.spectral_eff if (locked and active_modcod) else 0.0
    occupied_bw_mhz = peer_site.tx_symbol_rate_msps * (1.0 + peer_site.rolloff)

    return SiteMetrics(
        fspl_db=fspl_db,
        pointing_loss_db=pointing_loss_db,
        sr_dbhz=sr_dbhz,
        cn0_dbhz=cn0_dbhz,
        raw_esno_db=raw_esno_db,
        esno_db=esno_db,
        cw_snr_db=cw_snr_db,
        eff_offset_khz=eff_offset_khz,
        signal_freq_mhz=signal_frequency,
        signal_detected=signal_detected,
        ant_ok=ant_ok,
        ant_debug_ok=ant_debug_ok,
        uhp_pwr_ok=uhp_pwr_ok,
        rtr_ok=rtr_ok,
        lan_ok=lan_ok,
        rx_wire_ok=rx_wire_ok,
        tx_wire_ok=tx_wire_ok,
        lnb_powered=lnb_powered,
        lnb_clock_ok=lnb_clock_ok,
        locked=locked,
        active_modcod=active_modcod,
        margin_db=margin_db,
        rx_fault=rx_fault,
        rx_fault_at=rx_fault_at,
        tx_status=tx.status,
        tx_warn=tx.warning,
        rate_mbps=rate_mbps,
        occupied_bw_mhz=occupied_bw_mhz,
    )


def _direction(
    src_key: str, dst_key: str, dst: SiteMetrics, tx: Transmitter, lan_issue: LinkDirection | None,
) -> LinkDirection:
    if lan_issue:
        return lan_issue
    if dst.locked:
        return LinkDirection(True, "载波已锁定，IP 路径可用")
    if dst.rx_fault_at == "peer_tx":
        target = (src_key, tx.fault_at)
        return LinkDirection(False, f"{dst_key} 站未锁定 · 对端无载波，{src_key} 站{tx.warning}", target)
    target = ("S", "satellite") if dst.rx_fault_at == "satellite" else (dst_key, dst.rx_fault_at)
    return LinkDirection(False, f"{dst_key} 站未锁定 · {dst.rx_fault}", target)


def compute_dual_metrics(state: UhpLabState) -> DualSiteMetrics:
    tx_a, tx_b = _compute_site_tx(state.site_a), _compute_site_tx(state.site_b)
    ma = _compute_one_site(state, state.site_a, state.site_b, tx_a, tx_b, state.ba_if_shift_mhz)
    mb = _compute_one_site(state, state.site_b, state.site_a, tx_b, tx_a, state.ab_if_shift_mhz)

    lan_issue = next((
        LinkDirection(False, f"{key} 站 LAN 中断 · {reason}", (key, attr))
        for key, site in (("A", state.site_a), ("B", state.site_b))
        for attr, reason in (
            ("uhp_pwr", "基带断电"), ("rtr_pwr", "路由器断电"),
            ("uhp_to_rtr", "基带与路由器网线断开"), ("rtr_to_pc", "路由器与电脑网线断开"),
        ) if not getattr(site.wires, attr)
    ), None)
    ab = _direction("A", "B", mb, tx_a, lan_issue)
    ba = _direction("B", "A", ma, tx_b, lan_issue)
    biz_ok = ab.available and ba.available
    biz_reason = "A ↔ B 双向业务可用" if biz_ok else (ba.reason if ab.available else ab.reason)

    rtt_ms = 152.0 + (2.5 if (state.site_a.rain_fade_db > 6.0 or state.site_b.rain_fade_db > 6.0) else 0.0)
    return DualSiteMetrics(
        a=ma,
        b=mb,
        spec_has_signal=state.site_a.wires.spec_tap and ma.signal_detected,
        ab=ab,
        ba=ba,
        biz_ok=biz_ok,
        biz_reason=biz_reason,
        rtt_ms=rtt_ms,
        iperf_ab_mbps=mb.rate_mbps * 0.91 if ab.available else 0.0,
        iperf_ba_mbps=ma.rate_mbps * 0.91 if ba.available else 0.0,
    )


def new_exercise() -> UhpLabState:
    state = UhpLabState(stage=1, sat_mode="off")
    for site in (state.site_a, state.site_b):
        site.wires = SiteWires(
            ant_pwr=False, uhp_pwr=False, rtr_pwr=False, ant_debug=False,
            rx_coax=False, tx_coax=False, spec_tap=False, uhp_to_rtr=False, rtr_to_pc=False,
        )
        site.tx_on = False
    return state


def apply_stage(state: UhpLabState, stage: int) -> str:
    state.stage = stage
    if stage == 1:
        state.sat_mode = "off"
        return "STAGE 1: 双站上电与连线自检（点击任意正交连线可拔插测试）"
    if stage == 2:
        state.sat_mode = "cw"
        state.site_a.pointing_err_deg = 0.8
        return "STAGE 2: 顶部中轨卫星下发单音 CW，请在频谱仪抓尖峰并微调 A 站相控阵对星"
    if stage == 3:
        state.sat_mode = "carrier"
        state.site_a.pointing_err_deg = 0.0
        return "STAGE 3: 双向调制载波建链，请在 UHP-200 界面核对 A/B 两站 LOCK"
    state.sat_mode = "carrier"
    state.site_a.pointing_err_deg = 0.0
    return "STAGE 4: 电脑 A ↔ 电脑 B 双向端到端 Ping / iPerf3 业务测试"


def apply_scenario(state: UhpLabState, scenario: str) -> str:
    state.sat_eirp_dbw = 48.0
    state.doppler_khz = 8.0
    state.sat_mode = "carrier"
    state.stage = 3
    state.site_a.rain_fade_db = 2.0
    state.site_a.pointing_err_deg = 0.0
    state.site_a.tx_on = True
    state.site_a.tx_level_dbm = -15.0
    state.site_a.lnb_dc = True
    state.site_a.lnb_10m = True
    state.site_a.buc_pwr = True
    state.site_a.acm = True
    state.site_a.wires = SiteWires(spec_tap=True)

    state.site_b.rain_fade_db = 1.5
    state.site_b.pointing_err_deg = 0.0
    state.site_b.tx_on = True
    state.site_b.tx_level_dbm = -15.0
    state.site_b.lnb_dc = True
    state.site_b.lnb_10m = True
    state.site_b.buc_pwr = True
    state.site_b.acm = True
    state.site_b.wires = SiteWires(spec_tap=False)

    if scenario == "a_rain":
        state.site_a.rain_fade_db = 11.0
        return "SCENARIO: A 站（相控阵侧）暴雨 11.0 dB，B 站晴天，观察单边 ACM 降档"
    if scenario == "a_tx_cut":
        state.site_a.wires.tx_coax = False
        return "SCENARIO: 拔掉 A 站 Tx 同轴线 → A 站自己仍锁定，但 B 站立刻失锁！"
    if scenario == "b_rtr_off":
        state.site_b.wires.rtr_pwr = False
        return "SCENARIO: B 站路由器断电 → 两边基带仍锁定，但电脑 A Ping 电脑 B 超时"
    if scenario == "a_lnb_off":
        state.site_a.lnb_dc = False
        return "SCENARIO: 关闭 A 站 UHP-200 LNB 直流馈电"
    return "SCENARIO: 已恢复 A/B 双站晴天正常双向通信"
