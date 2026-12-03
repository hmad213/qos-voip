from dataclasses import dataclass

R0_G711 = 93.2
PACKETIZATION_MS = 20.0
DELAY_KNEE_MS = 177.3
IE_G711 = 0.0
BPL_G711_PLC = 25.1


@dataclass(frozen=True)
class EModelScore:
    total_delay_ms: float
    effective_loss_pct: float
    id: float
    ie_eff: float
    r_factor: float
    mos: float
    quality: str


def delay_impairment(total_delay_ms: float) -> float:
    d = max(0.0, float(total_delay_ms))
    excess = max(0.0, d - DELAY_KNEE_MS)
    return 0.024 * d + 0.11 * excess


def loss_impairment(effective_loss_pct: float, ie: float = IE_G711,
                    bpl: float = BPL_G711_PLC) -> float:
    ppl = min(100.0, max(0.0, float(effective_loss_pct)))
    if ppl == 0.0:
        return ie
    return ie + (95.0 - ie) * (ppl / (ppl + bpl))


def r_to_mos(r_factor: float) -> float:
    r = min(100.0, max(0.0, float(r_factor)))
    if r <= 0.0:
        return 1.0
    if r >= 100.0:
        return 4.5
    mos = 1.0 + 0.035 * r + r * (r - 60.0) * (100.0 - r) * 7e-6
    return max(1.0, mos)


def quality_label(mos: float) -> str:
    if mos >= 4.0:
        return "Good"
    if mos >= 3.6:
        return "Fair"
    if mos >= 3.1:
        return "Poor"
    if mos >= 2.6:
        return "Bad"
    return "Unusable"


def score_call(owd_mean_ms: float, jitter_buffer_ms: float, effective_loss_pct: float,
               packetization_ms: float = PACKETIZATION_MS) -> EModelScore:
    total_delay = max(0.0, float(owd_mean_ms)) + max(0.0, float(jitter_buffer_ms)) + packetization_ms
    id_val = delay_impairment(total_delay)
    ie_val = loss_impairment(effective_loss_pct)
    r = min(100.0, max(0.0, R0_G711 - id_val - ie_val))
    mos = r_to_mos(r)
    return EModelScore(
        total_delay_ms=round(total_delay, 2),
        effective_loss_pct=round(float(effective_loss_pct), 3),
        id=round(id_val, 2),
        ie_eff=round(ie_val, 2),
        r_factor=round(r, 2),
        mos=round(mos, 3),
        quality=quality_label(mos),
    )
