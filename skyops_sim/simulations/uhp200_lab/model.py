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
    tx_status: str  # "OK" | "WARN" | "FAULT"
    tx_warn: str | None
    rate_mbps: float
    occupied_bw_mhz: float


@dataclass(frozen=True)
class DualSiteMetrics:
    a: SiteMetrics
    b: SiteMetrics
    spec_has_signal: bool
    biz_ok: bool
    biz_reason: str
    rtt_ms: float
    iperf_ab_mbps: float
    iperf_ba_mbps: float


def _compute_site_tx(site: SiteConfig) -> tuple[str, str | None, float]:
    """返回 (tx_status, tx_warn, tx_power_delta_db)。"""
    w = site.wires
    if not w.uhp_pwr:
        return "FAULT", f"{site.name} 基带断电", -99.0
    if not w.ant_pwr:
        return "FAULT", f"{site.name} 天线断电", -99.0
    if not site.tx_on:
        return "WARN", f"{site.name} 发射机关闭 (TX OFF)", -99.0
    if w.swapped:
        return "FAULT", f"{site.name} Rx/Tx 同轴接反", -99.0
    if not w.tx_coax:
        return "FAULT", f"{site.name} Tx 同轴线断开", -99.0
    if not site.buc_pwr:
        return "FAULT", f"{site.name} BUC 供电/10MHz 未开", -99.0
    delta = site.tx_level_dbm - (-15.0)
    if site.tx_level_dbm > -8.0:
        return "WARN", f"Tx Level ({site.tx_level_dbm:.1f} dBm) 过高，BUC 饱和风险", min(3.0, delta)
    if site.tx_level_dbm < -30.0:
        return "WARN", f"Tx Level ({site.tx_level_dbm:.1f} dBm) 过低，对端余量不足", delta
    return "OK", None, delta


def _compute_one_site(
    state: UhpLabState,
    rx_site: SiteConfig,
    peer_site: SiteConfig,
    peer_tx_status: str,
    peer_tx_warn: str | None,
    peer_tx_delta: float,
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
        uplink_penalty = max(-4.0, -peer_tx_delta) + max(0.0, peer_site.rain_fade_db - 2.0) * 0.5 + peer_pointing_loss * 0.5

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
    eff_offset_khz = state.doppler_khz if lnb_clock_ok else (state.doppler_khz + 185.0)

    tx_status, tx_warn, _ = _compute_site_tx(rx_site)

    rx_fault: str | None = None
    if not uhp_pwr_ok:
        rx_fault = "基带 24V 电源已断开"
    elif not ant_ok:
        rx_fault = f"{rx_site.antenna_type}电源已断开"
    elif w.swapped:
        rx_fault = "Rx / Tx 同轴线接反"
    elif not w.rx_coax:
        rx_fault = "Rx 同轴线已断开"
    elif not rx_site.lnb_dc:
        rx_fault = "LNB DC 馈电已关闭，室外 LNB 掉电"
    elif not rx_site.lnb_10m:
        rx_fault = f"Rx 10 MHz 参考时钟关闭，频偏超限 ({eff_offset_khz:+.1f} kHz)"
    elif state.sat_mode == "off":
        rx_fault = "卫星暂未发信号（处于阶段 1 上电自检）"
    elif state.sat_mode == "cw":
        rx_fault = "卫星当前下发单音 CW（用于频谱仪找星，非调制载波）"
    elif peer_tx_status == "FAULT" or not peer_site.tx_on:
        rx_fault = f"对端无上行载波（{peer_tx_warn}）"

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
    occupied_bw_mhz = sr_msps * (1.0 + rx_site.rolloff)

    return SiteMetrics(
        fspl_db=fspl_db,
        pointing_loss_db=pointing_loss_db,
        sr_dbhz=sr_dbhz,
        cn0_dbhz=cn0_dbhz,
        raw_esno_db=raw_esno_db,
        esno_db=esno_db,
        cw_snr_db=cw_snr_db,
        eff_offset_khz=eff_offset_khz,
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
        tx_status=tx_status,
        tx_warn=tx_warn,
        rate_mbps=rate_mbps,
        occupied_bw_mhz=occupied_bw_mhz,
    )


def compute_dual_metrics(state: UhpLabState) -> DualSiteMetrics:
    tx_a_st, tx_a_warn, tx_a_delta = _compute_site_tx(state.site_a)
    tx_b_st, tx_b_warn, tx_b_delta = _compute_site_tx(state.site_b)

    ma = _compute_one_site(state, state.site_a, state.site_b, tx_b_st, tx_b_warn, tx_b_delta)
    mb = _compute_one_site(state, state.site_b, state.site_a, tx_a_st, tx_a_warn, tx_a_delta)

    spec_has_signal = (
        state.site_a.wires.spec_tap
        and ma.ant_ok
        and ma.lnb_powered
        and state.sat_mode in ("cw", "carrier")
        and ma.pointing_loss_db < 18.0
        and (state.sat_mode == "cw" or (tx_b_st != "FAULT" and state.site_b.tx_on))
    )

    biz_ok = False
    if not ma.lan_ok:
        biz_reason = "A站 电脑/路由器/基带局域网未通（请检查 A站 电源与网线）"
    elif not mb.lan_ok:
        biz_reason = "B站 电脑/路由器/基带局域网未通（请检查 B站 电源与网线）"
    elif not ma.locked:
        biz_reason = f"A站 基带未锁定（{ma.rx_fault}）"
    elif not mb.locked:
        biz_reason = f"B站 基带未锁定（{mb.rx_fault}）"
    else:
        biz_ok = True
        biz_reason = "电脑 A ↔ 卫星 ↔ 电脑 B 双向端到端业务畅通"

    rtt_ms = 152.0 + (2.5 if (state.site_a.rain_fade_db > 6.0 or state.site_b.rain_fade_db > 6.0) else 0.0)
    return DualSiteMetrics(
        a=ma,
        b=mb,
        spec_has_signal=spec_has_signal,
        biz_ok=biz_ok,
        biz_reason=biz_reason,
        rtt_ms=rtt_ms,
        iperf_ab_mbps=mb.rate_mbps * 0.91 if biz_ok else 0.0,
        iperf_ba_mbps=ma.rate_mbps * 0.91 if biz_ok else 0.0,
    )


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
