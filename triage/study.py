"""Prepare, record and summarize local O3 analyst triage trials from the repository root."""

import argparse
import csv
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import statistics
import sys
import time


STUDY_DIR = Path(".runtime/triage")
LIMIT_SECONDS = 300
PACKETS = {
    "A": (78875, (
        ("camera", "failures"), ("air", "backup"), ("gateway", "unexpected"),
        ("light", "surge"), ("sensor", "integrity"), ("standby", "maintenance"),
    )),
    "B": (83717, (
        ("temp", "failures"), ("lock", "unexpected"), ("light", "backup"),
        ("camera", "surge"), ("gateway", "maintenance"), ("reader", "integrity"),
    )),
}
SIGNALS = {
    "integrity": "integrity",
    "unexpected": "peers",
    "failures": "retries",
    "surge": "volume",
}
ORDERS = (
    (("manual", "A"), ("assisted", "B")),
    (("assisted", "A"), ("manual", "B")),
    (("manual", "B"), ("assisted", "A")),
    (("assisted", "B"), ("manual", "A")),
)
FIELDS = (
    "participant", "round", "mode", "condition", "packet", "packet_sha256",
    "started_utc", "elapsed_seconds", "submission", "status", "classification_correct",
    "signal_correct", "rank_correct", "exact_correct",
)
INSTRUCTIONS = (
    "Identify plausible security cases and their dominant signal. Enter the ranked security "
    "cases only as space-separated CASE:signal pairs, for example D:peers A:volume. "
    "Unlisted cases are assessed as benign. Enter '-' if all are benign. "
    "Order security cases by critical device first, then integrity, peers, retries, volume, "
    "then alphabetical case code to break ties. Submit once within 300 seconds."
)


def case_id(index):
    return chr(ord("A") + index)


def digest(packet):
    encoded = json.dumps(packet, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def packet_body(packet_id):
    from campus import SERVICES
    from telemetry import PROFILES, observe

    seed, spec = PACKETS[packet_id]
    notes = {
        "backup": "Change calendar: approved archival transfer for this device in this window.",
        "maintenance": "Change calendar: approved connectivity check for this device in this window.",
    }
    cases = []
    for index, (device, family) in enumerate(spec):
        profile = PROFILES[device]
        cases.append({
            "case": case_id(index),
            "device": device,
            "name": profile.device.name,
            "critical": profile.device.critical,
            "nominal_packets_s": profile.device.ordinary_rate,
            "nominal_protocol": profile.protocol,
            "calendar_note": notes.get(family, "Change calendar: no relevant approved change."),
            "observation": observe(device, family, index + 1, seed),
        })
    topology = {
        service: {"required_groups": groups, "floor": floor}
        for service, (groups, floor, _) in SERVICES.items()
    }
    return {"packet": packet_id, "seed": seed, "cases": cases, "topology": topology}


def prepare(directory):
    from detection import detector
    from operations import Store

    # Validate the fixed observations before creating any study databases.
    packets = [packet_body(packet_id) for packet_id in PACKETS]
    model = detector()
    for packet in packets:
        if any(not model.inspect(case["observation"])["flag"] for case in packet["cases"]):
            raise ValueError(f"Packet {packet['packet']} no longer matches the assisted queue.")
    directory.mkdir(parents=True, exist_ok=False)
    for packet in packets:
        packet_id = packet["packet"]
        store = Store(directory / f"packet-{packet_id}.sqlite")
        store.command("reset", {"seed": packet["seed"]})
        for case, (device, family) in zip(packet["cases"], PACKETS[packet_id][1], strict=True):
            with store.transaction() as db:
                result = store.ingest(db, store.current(db), device, family, case["observation"])
                if result["incident"] is None:
                    raise ValueError(f"Packet {packet_id} case {case['case']} produced no incident.")
        snapshot = store.snapshot()
        if snapshot["run"]["running"] or len(snapshot["incidents"]) != len(packet["cases"]):
            raise ValueError(f"Packet {packet_id} did not produce a paused queue of six cases.")
        saved = {row["device"]: row["latest"] for row in snapshot["incidents"]}
        if any(saved[case["device"]] != case["observation"] for case in packet["cases"]):
            raise ValueError(f"Packet {packet_id} raw and console observations differ.")
        (directory / f"packet-{packet_id}.json").write_text(
            json.dumps(packet, indent=2), encoding="utf-8",
        )
        print(f"Packet {packet_id}: six alerts, seed {packet['seed']}, SHA-256 {digest(packet)}")
    print(f"Prepared paused packet databases in {directory.resolve()}")


def show_packet(packet):
    print(f"\nPacket {packet['packet']}. Approved change notes apply to the displayed window only.")
    for case in packet["cases"]:
        row = case["observation"]
        print(
            f"{case['case']}  {case['name']} ({case['device']})  "
            f"critical={case['critical']}  nominal={case['nominal_packets_s']} pkt/s "
            f"over {case['nominal_protocol']}"
        )
        print(
            f"   {row['packets_s']} pkt/s  {row['protocol']}  sent/received bytes "
            f"{row['bytes_sent']}/{row['bytes_received']}   peers={row['destinations']}  "
            f"failures={row['failures']}  heartbeat errors={row['heartbeat_errors']}  "
            f"latency={row['latency_ms']}ms"
        )
        print(f"   {case['calendar_note']}")
    print("Required service groups (AND between groups, OR within a group):")
    for service, rule in packet["topology"].items():
        groups = " AND ".join("(" + " OR ".join(group) + ")" for group in rule["required_groups"])
        print(f"   {service}: {groups}, floor={rule['floor']:.0%}")


def grade(packet, submission):
    case_codes = {case["case"] for case in packet["cases"]}
    answer = {}
    tokens = [] if submission == "-" else submission.split()
    if not tokens and submission != "-":
        raise ValueError("No final answer was submitted.")
    for token in tokens:
        case, _, signal = token.partition(":")
        case, signal = case.upper(), signal.lower()
        if case not in case_codes or signal not in SIGNALS.values() or case in answer:
            raise ValueError("Final answer contains an invalid or duplicate case/signal pair.")
        answer[case] = signal

    correct = {
        case["case"]: SIGNALS[family]
        for case, (_, family) in zip(packet["cases"], PACKETS[packet["packet"]][1], strict=True)
        if family in SIGNALS
    }
    critical = {case["case"]: case["critical"] for case in packet["cases"]}
    precedence = tuple(SIGNALS.values())
    rank = sorted(correct, key=lambda case: (not critical[case], precedence.index(correct[case]), case))
    return {
        "submission": " ".join(f"{case}:{signal}" for case, signal in answer.items()) or "-",
        "classification_correct": int(answer.keys() == correct.keys()),
        "signal_correct": int(answer == correct),
        "rank_correct": int(list(answer) == rank),
    }


def read_rows(path):
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def record(directory, participant, round_number, mode):
    if mode == "human" and not sys.stdin.isatty():
        raise ValueError("Human trials require an interactive terminal. Use practice for automation.")
    condition, packet_id = ORDERS[(participant - 1) % len(ORDERS)][round_number - 1]
    packet = json.loads((directory / f"packet-{packet_id}.json").read_text(encoding="utf-8"))
    if packet != json.loads(json.dumps(packet_body(packet_id))):
        raise ValueError("Packet differs from the fixed study fixture. Re-prepare in a new directory.")
    out = directory / ("trials.csv" if mode == "human" else "practice.csv")
    if any((row["participant"], row["round"]) == (str(participant), str(round_number))
           for row in read_rows(out)):
        raise ValueError("This participant and round already have a recorded submission.")
    print(f"Participant {participant}, round {round_number}, {condition}, packet {packet_id}.")
    print(INSTRUCTIONS)
    input("After the facilitator confirms readiness, press Enter to reveal evidence and start timing. ")
    started_utc = datetime.now(timezone.utc).isoformat()
    started = time.perf_counter()
    show_packet(packet)
    try:
        submission = input("\nFinal answer: ").strip()
        aborted = False
    except (EOFError, KeyboardInterrupt):
        submission, aborted = "", True
    elapsed = time.perf_counter() - started
    result = {"submission": "", "classification_correct": 0, "signal_correct": 0, "rank_correct": 0}
    status = "aborted" if aborted else "submitted"
    if not aborted:
        try:
            result = grade(packet, submission)
        except ValueError:
            status = "invalid"
        if elapsed > LIMIT_SECONDS:
            status = "timeout"
    exact = int(status == "submitted" and result["signal_correct"] and result["rank_correct"])
    row = {
        "participant": participant, "round": round_number, "mode": mode,
        "condition": condition, "packet": packet_id, "packet_sha256": digest(packet),
        "started_utc": started_utc, "elapsed_seconds": f"{elapsed:.3f}",
        **result, "status": status, "exact_correct": exact,
    }
    has_header = out.exists() and out.stat().st_size > 0
    with out.open("a", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=FIELDS)
        if not has_header:
            writer.writeheader()
        writer.writerow(row)
    print(f"\nRecorded {status} round, {elapsed:.3f} seconds, in {out.resolve()}")


def summarize(directory):
    rows = read_rows(directory / "trials.csv")
    people = {}
    for row in rows:
        if row["mode"] != "human":
            raise ValueError("Practice rows do not belong in trials.csv.")
        condition = row["condition"]
        participant = people.setdefault(row["participant"], {})
        expected = ORDERS[(int(row["participant"]) - 1) % len(ORDERS)][int(row["round"]) - 1]
        if expected != (condition, row["packet"]) or condition in participant:
            raise ValueError("A participant's round assignments are invalid or duplicated.")
        participant[condition] = row
    for condition in ("manual", "assisted"):
        for packet in (None, "A", "B"):
            selected = [
                row for row in rows if row["condition"] == condition
                and (packet is None or row["packet"] == packet)
            ]
            times = [float(row["elapsed_seconds"]) for row in selected if row["exact_correct"] == "1"]
            label = condition if packet is None else f"  {condition} packet {packet}"
            median = f"{statistics.median(times):.3f} s" if times else "unavailable"
            print(f"{label}: {len(times)} / {len(selected)} exact, correct-time median {median}")
    complete_pairs = [pair for pair in people.values() if set(pair) == {"manual", "assisted"}]
    changes = [
        float(pair["manual"]["elapsed_seconds"]) - float(pair["assisted"]["elapsed_seconds"])
        for pair in complete_pairs if all(row["exact_correct"] == "1" for row in pair.values())
    ]
    print(f"Complete participant pairs: {len(complete_pairs)}; both correct: {len(changes)}")
    if changes:
        print(f"Paired median manual minus assisted among both correct: {statistics.median(changes):.3f} s")
    else:
        print("A paired time difference requires at least one participant correct in both conditions.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=STUDY_DIR)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("prepare", help="create new paused databases and matching case packets")
    timer = commands.add_parser("record", help="time one assigned round and append a local CSV row")
    timer.add_argument("--participant", type=int, required=True)
    timer.add_argument("--round", type=int, choices=(1, 2), required=True)
    timer.add_argument("--mode", choices=("human", "practice"), required=True)
    commands.add_parser("summarize", help="show human accuracy and elapsed-time summaries")
    args = parser.parse_args()
    try:
        if args.command == "prepare":
            prepare(args.directory)
        elif args.command == "record":
            if args.participant < 1:
                raise ValueError("Participant number must be a positive integer.")
            record(args.directory, args.participant, args.round, args.mode)
        else:
            summarize(args.directory)
    except (FileNotFoundError, FileExistsError, ValueError) as error:
        parser.exit(2, f"{error}\n")


if __name__ == "__main__":
    main()
