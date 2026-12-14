"""Side checks, measured: the same v0 propose path run with the rallies' ends as they were
("before": the set's end only, no checks) and with the two checks of wieplay/core/sides.py
("after"). Truth: the answered labels of each export (scored like actions_eval) and the blind
labels of truth/<game>/blind_truth.json (consensus contacts, and the agreed ones only).

    backend/.venv/bin/python scripts/ml/actions_side_eval.py EXPORT_DIR --conf CONF.tsv \\
        --blind BLIND_ROOT [--root /mnt/nas/wieplay/analysis] [--json OUT.json]

CONF.tsv: id|serve_confidence|score_confidence|serving_court rows of the segment table (read-only
SELECT), used to rebuild the priors exactly. Blind truth: team us/them is the labellers'; the
rally's near/far comes from the run's own ends, so a side match measures the ends of that run.
Nothing is written to the database.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from collections import Counter
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import actions_eval as base
from wieplay.core import sides as sd
from wieplay.ml import action_eval as ev
from wieplay.ml import actions as ac
from wieplay.ml.features import Signals

DEFAULT_ROOT = base.DEFAULT_ROOT
MODES = {
    "before": {"fill_gaps": False, "check": False},
    "after": {"fill_gaps": True, "check": True},
}


def read_conf(path: Path) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        rid, serve, score = (line.split("|") + ["", ""])[:3]
        out[rid] = {
            "serve": float(serve) if serve else None,
            "score": float(score) if score else None,
        }
    return out


def facts_of(
    entry: dict[str, Any], conf: dict[str, dict[str, Any]]
) -> list[sd.RallyFact]:
    """The live rallies of an export, as the side logic reads them, in time order."""
    out = []
    for r in sorted(
        (r for r in entry["rallies"] if r["live"]), key=lambda r: r["start_ms"]
    ):
        c = conf.get(r["id"], {})
        out.append(sd.RallyFact(
            id=r["id"], start_ms=int(r["start_ms"]), end_ms=int(r["end_ms"]),
            set_no=r["period_no"], score_us_after=r["score_us_after"],
            score_them_after=r["score_them_after"], serving=r["serving"],
            model_serving=r["model_serving"], serve_confidence=c.get("serve"),
            serving_court=r["serving_court"], won_by=r["won_by"],
            model_won_by=r["model_won_by"], score_confidence=c.get("score"),
            score_sure=r["score_sure"],
        ))  # fmt: skip
    return out


def sets_of(entry: dict[str, Any]) -> list[sd.SetSide]:
    return [
        sd.SetSide(
            no=p["no"], start_us=p["start_us"], start_them=p["start_them"],
            our_side=p["our_court_side_at_start"], model_side=p["model_court_side"],
            switch=p["side_switch_at_score"],
        )
        for p in entry["periods"] if not p["deleted_at"]
    ]  # fmt: skip


def ends(
    entry: dict[str, Any], conf: dict, mode: str
) -> tuple[dict[str, bool], list[sd.RallyFact]]:
    facts = facts_of(entry, conf)
    return sd.near_by_rally(sets_of(entry), facts, **MODES[mode]), facts


def rally_ins(facts: list[sd.RallyFact], near: dict[str, bool]) -> list[ac.RallyIn]:
    out = []
    for f in facts:
        if f.id not in near:
            continue
        p = sd.rally_input(f, near[f.id])
        out.append(ac.RallyIn(
            id=f.id, start_ms=f.start_ms, end_ms=f.end_ms, serve_near=p["serve_near"],
            won_near=p["won_near"], serve_sure=p["serve_sure"],
        ))  # fmt: skip
    return out


def load_va(entry: dict[str, Any], root: Path) -> ac.VideoActions:
    feats = entry["artifacts"]["features"]
    path = root / feats["nas_path"]
    if base.sha256(path) != feats["sha256"]:
        raise ValueError(f"{path.name}: SHA-256 does not match the export")
    cam = entry["camera"]
    return ac.prepare(Signals.load(path), cam["camera"], float(cam["aspect"] or 16 / 9))


def answered_game(entry, va, near, facts, rins) -> base.Game:
    """The answered scope: the rallies with human labels, truth converted with this run's ends."""
    by_id = {r.id: r for r in rins}
    truth, manual, notes = [], set(), Counter()
    for h in entry["human_truth"]:
        side = base.side_near_far(near.get(h["rally_id"]), h["side"])
        if side is None:
            notes["truth dropped: no near side"] += 1
            continue
        if h["rally_id"] not in by_id:
            notes["truth dropped: rally without rally inputs"] += 1
            continue
        truth.append((int(h["t_ms"]), h["code"], side, h["rally_id"]))
        if h["truth_source"] == "manual":
            manual.add(h["rally_id"])
    scored = sorted({t[3] for t in truth})
    rejected = []
    for m in entry["model_actions"]:
        side = base.side_near_far(near.get(m["rally_id"]), m["side"])
        if (
            m.get("deleted_at")
            and m.get("source") == "model"
            and m["rally_id"] in scored
            and side
        ):
            rejected.append((int(m["t_ms"]), m["code"], side, m["rally_id"]))
    notes["rallies scored (human truth)"] = len(scored)
    return base.Game(entry["video"]["id"], va, None, [by_id[i] for i in scored], truth,  # type: ignore[arg-type]
                     manual, rejected, notes)  # fmt: skip


def blind_scope(
    blind_path: Path, near: dict[str, bool]
) -> tuple[list[dict], list[tuple], set[str]]:
    """Blind contacts (team us/them when the labellers agreed on it, else side None) and the
    known non-contacts, for the rallies the blind labels cover."""
    b = json.loads(blind_path.read_text())
    contacts, non, rallies = [], [], set()
    for rec in b["rallies"]:
        rid = rec["rally_id"]
        rallies.add(rid)
        for c in rec.get("contacts", []):
            has = c.get("side") in ("us", "them")
            side = base.side_near_far(near.get(rid), c["side"]) if has else None
            contacts.append({"t": int(c["t_ms"]), "code": c["skill"], "side": side, "rid": rid,
                                 "agreed": bool(c.get("agreed")), "has_side": has})  # fmt: skip
        for n in rec.get("non_contacts", []):
            non.append((int(n["t_ms"]), rid))
    return contacts, non, rallies


def score_blind(
    pred: list[base.Row], contacts: list[dict], non: list[tuple], agreed: bool
) -> dict[str, Any]:
    """Contact precision (all suggestions, and on the known ones), recall, skill and side
    accuracy, E precision, early S/R, serve timing, for the blind truth."""
    T = [c for c in contacts if c["agreed"] or not agreed]
    pt = [p[0] for p in pred]
    pairs = ev.match(pt, [c["t"] for c in T])
    hit_truth = {i: j for i, j in pairs}
    nc_pairs = ev.match(pt, [n[0] for n in non])
    hit_non = {i for i, _ in nc_pairs}
    known = [i for i in range(len(pred)) if i in hit_truth or i in hit_non]
    side_pairs = [(i, j) for i, j in pairs if T[j]["side"] is not None]
    e_pred = [i for i, p in enumerate(pred) if p[1] == "E"]
    serve_offsets = [
        pred[i][0] - T[j]["t"]
        for i, j in pairs
        if pred[i][1] == "S" and T[j]["code"] == "S"
    ]
    early = 0
    for rid in {c["rid"] for c in T}:
        serves = [c["t"] for c in T if c["rid"] == rid and c["code"] == "S"]
        if serves:
            tr = [(c["t"], c["code"], c["side"], rid) for c in T if c["rid"] == rid]
            pr = [p for p in pred if p[3] == rid]
            early += ev.early(pr, tr, min(serves))
    e_ok = sum(pred[i][1] == "E" for i, _ in pairs)
    return {
        "truth": len(T), "pred": len(pred), "matched": len(pairs),
        "precision_all": _r(len(pairs), len(pred)),
        "precision_known": _r(sum(1 for i in known if i in hit_truth), len(known)),
        "known_nc": len(hit_non),
        "recall": _r(len(pairs), len(T)),
        "skill_acc": _r(sum(pred[i][1] == T[j]["code"] for i, j in pairs), len(pairs)),
        "side_acc": _r(sum(pred[i][2] == T[j]["side"] for i, j in side_pairs), len(side_pairs)),
        "side_n": len(side_pairs),
        "side_swaps": sum(pred[i][2] != T[j]["side"] for i, j in side_pairs),
        "E_precision": _r(e_ok, len(e_pred)), "E_n": len(e_pred),
        "early_SR": early,
        "serve_offset_ms": int(statistics.median(serve_offsets)) if serve_offsets else None,
        "serve_n": len(serve_offsets),
    }  # fmt: skip


def _r(a: int, b: int) -> float | None:
    return round(a / b, 3) if b else None


def changed(before: list[base.Row], after: list[base.Row]) -> dict[str, int]:
    """Suggestions per rally, matched by code and time (±300 ms): kept, added, removed."""
    kept = added = removed = 0
    for rid in {r[3] for r in before + after}:
        b = [r for r in before if r[3] == rid]
        a = [r for r in after if r[3] == rid]
        pairs = ev.match([r[0] for r in a], [r[0] for r in b])
        ok = {i for i, j in pairs if a[i][1] == b[j][1] and a[i][2] == b[j][2]}
        kept += len(ok)
        added += len(a) - len(ok)
        removed += len(b) - len(ok)
    return {"kept": kept, "added": added, "removed": removed}


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("export_dir", type=Path)
    ap.add_argument("--conf", type=Path, required=True)
    ap.add_argument(
        "--blind",
        type=Path,
        required=True,
        help="truth folder with <game8>/blind_truth.json",
    )
    ap.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    ap.add_argument("--json", type=Path)
    args = ap.parse_args(argv)

    conf = read_conf(args.conf)
    out: dict[str, Any] = {}
    for path in sorted(args.export_dir.glob("*.json")):
        if len(path.stem) != 36:
            continue
        entry = json.loads(path.read_text())
        game = path.stem[:8]
        va = load_va(entry, args.root)
        game_out: dict[str, Any] = {"video": entry["video"]["id"]}
        runs: dict[str, dict[str, Any]] = {}
        for mode in ("before", "after"):
            near, facts = ends(entry, conf, mode)
            rins = rally_ins(facts, near)
            allp = base.suggest(
                base.Game(
                    entry["video"]["id"], va, None, rins, [], set(), [], Counter()
                ),
                None,
            )  # type: ignore[arg-type]
            ans = answered_game(entry, va, near, facts, rins)
            ans_pred = base.suggest(ans, None)
            blind_path = args.blind / game / "blind_truth.json"
            contacts, non, b_rallies = blind_scope(blind_path, near)
            b_pred = [p for p in allp if p[3] in b_rallies]
            runs[mode] = {
                "near": near,
                "suggested_all_rallies": len(allp),
                "rallies_with_end": len(near),
                "rallies_live": len(facts),
                "answered": base.score_game(ans, ans_pred),
                "blind_all": score_blind(b_pred, contacts, non, agreed=False),
                "blind_agreed": score_blind(b_pred, contacts, non, agreed=True),
                "allp": allp,
            }
        bn, an = runs["before"]["near"], runs["after"]["near"]
        game_out["rallies_ends_changed"] = sum(
            bn.get(k) != an.get(k) for k in set(bn) | set(an)
        )
        game_out["rallies_end_added"] = sum(k not in bn and k in an for k in an)
        game_out["rallies_end_removed"] = sum(k in bn and k not in an for k in bn)
        game_out["suggestions"] = changed(runs["before"]["allp"], runs["after"]["allp"])
        game_out["suggested_before"] = runs["before"]["suggested_all_rallies"]
        game_out["suggested_after"] = runs["after"]["suggested_all_rallies"]
        for mode, r in runs.items():
            r.pop("allp")
            r.pop("near")
        game_out["runs"] = runs
        out[game] = game_out
        print(f"{game}: rallies with ends before/after {len(bn)}/{len(an)}, "
              f"changed ends {game_out['rallies_ends_changed']}, "
              f"suggestions before/after {game_out['suggested_before']}/{game_out['suggested_after']}",
              file=sys.stderr)  # fmt: skip
    if args.json:
        args.json.write_text(json.dumps(out, indent=1, default=str))


if __name__ == "__main__":
    main()
