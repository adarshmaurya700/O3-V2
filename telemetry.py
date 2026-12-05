"""Seeded campus measurements. Scenario annotations stay outside the feature vector."""

from datetime import datetime, timedelta, timezone
from math import sin, tau
from dataclasses import dataclass
import numpy as np

from o3 import DEVICES, Device


@dataclass(frozen=True)
class Profile:
    device: Device
    category: str
    protocol: str
    packet_size: int


def profile(key, name, category, protocol, size, rate, critical=False):
    device = DEVICES.get(key) or Device(key, name, critical, max(1, rate / 4), rate)
    return Profile(device, category, protocol, size)


PROFILES = {
    p.device.id: p
    for p in [
        profile("camera", "Camera", "CCTV", "RTSP", 980, 24),
        profile(
            "sensor", "Monitoring sensor", "Critical monitoring", "MQTT", 145, 3, True
        ),
        profile("lock", "Smart lock", "Smart lock", "CoAP", 120, 2, True),
        profile("temp", "Room thermometer", "Temperature", "MQTT", 96, 1.5),
        profile("air", "Air quality sensor", "Environmental", "MQTT", 142, 3),
        profile("light", "Lighting controller", "Smart lighting", "CoAP", 110, 2.5),
        profile("reader", "Lobby reader", "Access control", "HTTPS", 230, 6, True),
        profile("gateway", "East gateway", "Gateway", "TLS", 650, 38, True),
        profile("standby", "West gateway", "Gateway", "TLS", 650, 33, True),
    ]
}
# These are synthetic evaluation-only devices, not campus assets. They test
# whether the global detectors generalize outside the nine deployed profiles.
UNSEEN_PROFILES = {
    p.device.id: p
    for p in [
        profile("eval_meter", "Evaluation power meter", "Synthetic holdout", "LoRaWAN", 72, 0.8),
        profile("eval_pump", "Evaluation pump controller", "Synthetic holdout", "Modbus/TCP", 384, 14),
        profile("eval_kiosk", "Evaluation kiosk", "Synthetic holdout", "HTTPS", 1320, 9),
    ]
}
FEATURE_PROFILES = {**PROFILES, **UNSEEN_PROFILES}
BENIGN = ("normal", "firmware", "workload", "maintenance")
KNOWN = ("surge", "unexpected", "failures", "integrity", "drift")
UNSEEN = ("slow_fanout", "backup")
SCENARIOS = BENIGN + KNOWN + UNSEEN
FEATURES = (
    "volume_ratio",
    "packet_size_ratio",
    "receive_ratio",
    "connections",
    "destinations",
    "failures",
    "latency_ms",
    "heartbeat_errors",
    "availability",
    "protocol_changed",
)
EPOCH = datetime(2027, 1, 1, tzinfo=timezone.utc)
WINDOW = 5


def observe(key, scenario, tick, seed):
    p = FEATURE_PROFILES[key]
    if scenario not in SCENARIOS:
        raise ValueError("Unknown synthetic scenario")
    rng = np.random.default_rng([seed, tick, list(FEATURE_PROFILES).index(key)])
    period = 1 + 0.18 * sin(tau * (tick % 17280) / 17280)
    load = period * rng.lognormal(0, 0.22)
    size = rng.lognormal(0, 0.20)
    receive = rng.lognormal(-0.7, 0.33)
    peers = max(1, rng.poisson(1.4))
    failures = rng.poisson(0.18)
    connections = max(0.1, rng.normal(2, 0.7))
    latency = rng.lognormal(2.4, 0.28)
    errors = int(rng.random() < 0.012)
    available = float(rng.uniform(0.982, 1))
    protocol = p.protocol
    if scenario == "firmware":
        load *= rng.uniform(2, 5)
        receive *= rng.uniform(3, 7)
        protocol = "HTTPS"
    elif scenario == "backup":
        # Outbound archival batches have larger payloads and a low acknowledgement ratio.
        load *= rng.uniform(1.7, 3.8)
        size *= rng.uniform(1.2, 1.8)
        receive *= rng.uniform(0.3, 0.65)
        connections *= 0.7
        protocol = "TLS"
    elif scenario == "workload":
        load *= rng.uniform(1.8, 4.2)
        connections *= 2
    elif scenario == "maintenance":
        failures += rng.poisson(2)
        latency *= 2
        peers += 2
    elif scenario == "surge":
        load *= rng.uniform(3.8, 8)
        receive *= 0.4
        size *= 0.7
    elif scenario == "unexpected":
        peers += rng.integers(8, 18)
        connections *= 3
    elif scenario == "failures":
        failures += rng.integers(8, 16)
        latency *= 2
    elif scenario == "integrity":
        errors += rng.integers(6, 12)
    elif scenario == "drift":
        size *= rng.uniform(0.48, 0.89)
        connections *= rng.uniform(1.2, 2.3)
        receive *= rng.uniform(0.4, 0.85)
    elif scenario == "slow_fanout":
        peers += rng.integers(2, 6)
        size *= rng.uniform(0.56, 0.94)
        receive *= 0.62
    packets = max(1, round(p.device.ordinary_rate * load * WINDOW))
    sent = max(1, round(packets * p.packet_size * size))
    return dict(
        device=key,
        category=p.category,
        tick=tick,
        time=(EPOCH + timedelta(seconds=tick * WINDOW)).isoformat(),
        protocol=protocol,
        bytes_sent=sent,
        bytes_received=round(sent * receive),
        packets_s=packets / WINDOW,
        connections=round(connections, 3),
        failures=int(failures),
        destinations=int(peers),
        latency_ms=round(latency, 2),
        heartbeat_errors=int(errors),
        availability=round(available, 4),
    )


def features(row):
    p = FEATURE_PROFILES[row["device"]]
    return [
        row["packets_s"] / p.device.ordinary_rate,
        row["bytes_sent"] / (WINDOW * row["packets_s"] * p.packet_size),
        row["bytes_received"] / row["bytes_sent"],
        row["connections"],
        row["destinations"],
        row["failures"],
        row["latency_ms"],
        row["heartbeat_errors"],
        row["availability"],
        int(row["protocol"] != p.protocol),
    ]


def dataset(split):
    # Disjoint time blocks, random streams and whole episodes. Five windows per episode.
    index = {"train": 0, "validation": 1, "test": 2}[split]
    seed = (3101, 7229, 9907)[index]
    rng = np.random.default_rng(seed)
    families = list(BENIGN + KNOWN) + (list(UNSEEN) if split == "test" else [])
    rows, labels = [], []
    for episode in range((720, 360, 540)[index]):
        key = str(rng.choice(list(PROFILES)))
        family = str(rng.choice(families if rng.random() > 0.30 else ["normal"]))
        for window in range(5):
            tick = index * 100000 + episode * 5 + window
            rows.append(observe(key, family, tick, seed))
            labels.append((family not in BENIGN + ("backup",), family, episode))
    return rows, labels
