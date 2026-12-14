"""Offline baseline of the action model (PLAN §10.4a, wieplay/ml/actions.py): v0 (the rules) and
v1 (the classifier, trained on the other games' labels: leave one game out) against the human
labels of each labelled game, scored with wieplay/ml/action_eval.py at ±300 ms.

The inputs are the read-only exports of the database (one <video id>.json per game: rallies,
human truth, model rows, the worker's training labels, the NAS paths and hashes) plus the NAS
signals they point at. Nothing is written to the database; the exports hold real data and are
never committed. Run from the repo root with the backend's venv (analysis extra):

    backend/.venv/bin/python scripts/ml/actions_eval.py EXPORT_DIR \\
        [--root /mnt/nas/wieplay/analysis] [--video VIDEO_ID ...] [--threads 4] \\
        [--json OUT.json] > baseline.md

Truth. The rally's human labels only. Coach-tagged rallies (manual tags) are fully known; in
rallies with answered model rows only, the truth is the confirmed and corrected rows. Those
rows are the model's own earlier output (same times), so the answered scope measures agreement
with earlier runs, and its timing is circular: it is reported, but only the coach scope
measures timing. A truth event without a near side or without rally inputs is dropped and
counted in the data notes.

Precision has two bounds. "All" counts every suggestion in the scored rallies as a suggestion
(a lower bound). "known" counts only the suggestions whose truth is known: matched to a human
label, in a coach-tagged rally, or matched to a suggestion a person rejected (an upper bound).

Patterns (pooled): early S/R (suggested serves or receptions before the coach's serve, matched
to nothing), E precision (suggested sets matched to a set), side swap rate (matched pairs on the
other side), serve timing (median suggested - coach, ms, matched serves).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

BACKEND = Path(__file__).resolve().parents[2] / "backend"
sys.path.insert(0, str(BACKEND))

from wieplay.ml import action_eval as ev  # noqa: E402
from wieplay.ml import actions as ac  # noqa: E402
from wieplay.ml.features import Signals  # noqa: E402

Row = tuple[int, str, str, str]  # t_ms, skill code, side near|far, rally id
NEAR, FAR = "near", "far"
DEFAULT_ROOT = Path("/mnt/nas/wieplay/analysis")
COUNT_KEYS = ("pred", "true", "matched", "same_skill", "same_side", "both")


@dataclass
class Game:
    video_id: str
    va: ac.VideoActions
    tv: ac.TrainVideo  # the worker's view of the game (v1 trains on its training labels)
    rallies: list[ac.RallyIn]  # the rallies scored: human truth and rally inputs
    truth: list[Row]  # human-known actions in those rallies
    manual: set[str]  # rallies a coach tagged
    rejected: list[Row]  # model suggestions a person deleted, in those rallies
    notes: Counter[str] = field(default_factory=Counter)
    known_neg: list[tuple[int, str]] = field(
        default_factory=list
    )  # blind: (t_ms, rally) non-contacts


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def side_near_far(near_us: bool | None, side_us: str) -> str | None:
    """A team's side (us or them) as the camera's: near or far (None without the set's sides)."""
    if near_us is None:
        return None
    return NEAR if (side_us == "us") == bool(near_us) else FAR


def blind_truth(
    entry: dict[str, Any], blind_dir: Path, agreed_only: bool
) -> tuple[list[Row], list[tuple[int, str]], Counter[str], set[str]] | None:
    """The blind labels of one game (truth/<video>/blind_truth.json, LOW confidence): the
    consensus contacts with a team (us/them: the rally's near side turns it into near/far; the
    'missed' contacts with a team count too), the known non-contacts (t_ms, rally), and the
    times that stay unknown (unclear candidates, contacts without a team; with agreed_only also
    the contacts that are not agreed). Unknown is neither right nor wrong. None without a file."""
    vid = entry["video"]["id"]
    path = next(
        (
            p
            for p in (
                blind_dir / vid[:8] / "blind_truth.json",
                blind_dir / vid / "blind_truth.json",
            )
            if p.exists()
        ),
        None,
    )
    if path is None:
        return None
    near = {r["id"]: r.get("near_us") for r in entry["rallies"]}
    live = {r["id"] for r in entry["rallies"] if r["live"] and r["rally_inputs"] is not None}
    notes: Counter[str] = Counter()
    truth: list[Row] = []
    neg: list[tuple[int, str]] = []
    scored: set[str] = set()
    for rec in json.loads(path.read_text())["rallies"]:
        rid = rec["rally_id"]
        if rid not in live:
            notes["blind: rally without rally inputs"] += 1
            continue
        if near.get(rid) is None:
            notes["blind: rally without near side"] += 1
            continue
        scored.add(rid)
        for c in rec["contacts"]:
            if c["side"] in ("us", "them") and not (agreed_only and not c["agreed"]):
                truth.append((int(c["t_ms"]), c["skill"], side_near_far(near[rid], c["side"]), rid))
        for m in rec["missed"]:
            if m.get("team") in ("us", "them") and not agreed_only:
                truth.append(
                    (int(m["approx_ms"]), m["skill"], side_near_far(near[rid], m["team"]), rid)
                )
        neg.extend((int(n["t_ms"]), rid) for n in rec["non_contacts"])
    notes["blind: truth contacts"] = len(truth)
    notes["blind: known non-contacts"] = len(neg)
    return truth, neg, notes, scored


def load_game(
    entry: dict[str, Any], root: Path, blind: Path | None = None, agreed_only: bool = False
) -> Game:
    feats = entry["artifacts"]["features"]
    path = root / feats["nas_path"]
    if sha256(path) != feats["sha256"]:
        raise ValueError(f"{path.name}: SHA-256 does not match the export")
    cam = entry["camera"]
    va = ac.prepare(Signals.load(path), cam["camera"], float(cam["aspect"] or 16 / 9))
    rallies = [
        ac.RallyIn(
            id=r["id"], start_ms=int(r["start_ms"]), end_ms=int(r["end_ms"]),
            serve_near=r["rally_inputs"]["serve_near"], won_near=r["rally_inputs"]["won_near"],
            serve_sure=bool(r["rally_inputs"]["serve_sure"]),
        )
        for r in entry["rallies"] if r["live"] and r["rally_inputs"] is not None
    ]  # fmt: skip
    events = [(int(t), c, s, str(r)) for t, c, s, r in entry["training_labels"]["events"]]
    tv = ac.TrainVideo(entry["video"]["id"], va, rallies, events)
    by_id = {r.id: r for r in rallies}
    notes: Counter[str] = Counter()
    truth: list[Row] = []
    manual: set[str] = set()
    for h in entry["human_truth"]:
        side = side_near_far(h["rally_near_us"], h["side"])
        if side is None:
            notes["truth dropped: no near side"] += 1
            continue
        if h["rally_id"] not in by_id:
            notes["truth dropped: rally without rally inputs"] += 1
            continue
        truth.append((int(h["t_ms"]), h["code"], side, h["rally_id"]))
        if h["truth_source"] == "manual":
            manual.add(h["rally_id"])
    scored = {r[3] for r in truth}
    rejected: list[Row] = []
    for m in entry["model_actions"]:
        side = side_near_far(m["rally_near_us"], m["side"])
        if m.get("deleted_at") and m.get("source") == "model" and m["rally_id"] in scored and side:
            rejected.append((int(m["t_ms"]), m["code"], side, m["rally_id"]))
    notes["rallies in the game (live, with rally inputs)"] = len(rallies)
    notes["rallies scored (human truth)"] = len(scored)
    notes["  of them coach-tagged"] = len(manual)
    notes["  of them answered model rows only"] = len(scored - manual)
    notes["truth actions scored"] = len(truth)
    notes["rejected suggestions in those rallies"] = len(rejected)
    notes["training labels (v1 fit)"] = len(events)
    known_neg: list[tuple[int, str]] = []
    bt = blind_truth(entry, blind, agreed_only) if blind is not None else None
    if bt is not None:  # the blind scope replaces the human truth of this game
        truth, known_neg, bnotes, scored = bt[0], bt[1], bt[2], bt[3]
        manual, rejected = set(), []  # the export's deletions are not the blind scope's
        notes.update(bnotes)
        notes["rallies scored (blind truth)"] = len(scored)
        notes["truth actions scored"] = len(truth)
    return Game(
        entry["video"]["id"], va, tv, [by_id[i] for i in sorted(scored) if i in by_id], truth,
        manual, rejected, notes, known_neg,
    )  # fmt: skip


def suggest(game: Game, model: ac.ActionModel | None) -> list[Row]:
    """The suggested actions in the scored rallies (production's propose: v0, or v1)."""
    acts = ac.propose(game.va, game.rallies, model)
    return [(round(a.frame / game.va.fps * 1000), a.code, a.side, a.rally_id) for a in acts]


def known(pred: list[Row], game: Game) -> list[Row]:
    """The suggestions whose truth is known: matched to a human label, in a coach-tagged rally,
    or matched to a suggestion a person rejected. The others are unknown, not wrong."""
    matched = {i for i, _ in ev.match([p[0] for p in pred], [t[0] for t in game.truth])}
    rejected = {i for i, _ in ev.match([p[0] for p in pred], [r[0] for r in game.rejected])}
    negative = {i for i, _ in ev.match([p[0] for p in pred], [n[0] for n in game.known_neg])}
    return [
        p for i, p in enumerate(pred)
        if i in matched or i in rejected or i in negative or p[3] in game.manual
    ]  # fmt: skip


def counts(pred: list[Row], true: list[Row]) -> dict[str, int]:
    pairs = ev.match([p[0] for p in pred], [t[0] for t in true])
    return {
        "pred": len(pred),
        "true": len(true),
        "matched": len(pairs),
        "same_skill": sum(pred[i][1] == true[j][1] for i, j in pairs),
        "same_side": sum(pred[i][2] == true[j][2] for i, j in pairs),
        "both": sum(pred[i][1] == true[j][1] and pred[i][2] == true[j][2] for i, j in pairs),
    }


def _ratio(a: int, b: int) -> float | None:
    return round(a / b, 4) if b else None


def _f1(p: float | None, r: float | None) -> float | None:
    if p is None or r is None:
        return None
    return round(2 * p * r / (p + r), 4) if p + r else 0.0


def rates(c: dict[str, int]) -> dict[str, float | None]:
    p, r = _ratio(c["matched"], c["pred"]), _ratio(c["matched"], c["true"])
    ap, ar = _ratio(c["both"], c["pred"]), _ratio(c["both"], c["true"])
    return {
        "suggested": c["pred"], "coach": c["true"], "matched": c["matched"],
        "precision": p, "recall": r, "f1": _f1(p, r),
        "skill_acc": _ratio(c["same_skill"], c["matched"]),
        "side_acc": _ratio(c["same_side"], c["matched"]),
        "side_swap": _ratio(c["matched"] - c["same_side"], c["matched"]),
        "action_precision": ap, "action_recall": ar, "action_f1": _f1(ap, ar),
    }  # fmt: skip


def early_serves(pred: list[Row], game: Game) -> tuple[int, int]:
    """(suggested S or R before the coach's serve and matched to nothing, all suggested S or R
    in the rallies that have a serve truth)."""
    bad = denom = 0
    for rid in {t[3] for t in game.truth}:
        truth_r = [t for t in game.truth if t[3] == rid]
        serves = [t[0] for t in truth_r if t[1] == "S"]
        if not serves:
            continue
        pred_r = [p for p in pred if p[3] == rid]
        bad += ev.early(pred_r, truth_r, min(serves))
        denom += sum(p[1] in ("S", "R") for p in pred_r)
    return bad, denom


def score_game(game: Game, pred: list[Row]) -> dict[str, Any]:
    kn = known(pred, game)
    strict_pred = [p for p in pred if p[3] in game.manual]
    strict_true = [t for t in game.truth if t[3] in game.manual]
    cands = {c.frame for r in game.rallies for c in ac.in_rally(game.va.candidates, r, game.va.fps)}
    return {
        "known": counts(kn, game.truth),
        "all": counts(pred, game.truth),
        "coach": counts(strict_pred, strict_true),
        "skills": ev.skill_table(kn, game.truth),
        "skills_all": ev.skill_table(pred, game.truth),
        "offsets": ev.offsets(kn, game.truth),
        "offsets_coach": ev.offsets(strict_pred, strict_true),
        "early_known": early_serves(kn, game),
        "early_all": early_serves(pred, game),
        "ceiling": ev.contact_recall(
            [round(f / game.va.fps * 1000) for f in cands], [t[0] for t in game.truth]
        ),
    }  # fmt: skip


def pool(scores: list[dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {k: dict.fromkeys(COUNT_KEYS, 0) for k in ("known", "all", "coach")}
    out.update(skills={}, skills_all={}, offsets=[], offsets_coach=[])
    out.update(early_known=[0, 0], early_all=[0, 0])
    for s in scores:
        for scope in ("known", "all", "coach"):
            for k in COUNT_KEYS:
                out[scope][k] += s[scope][k]
        for key in ("skills", "skills_all"):
            for code, row in s[key].items():
                blank = {"true": 0, "pred": 0, "correct": 0, "confusion": Counter()}
                agg = out[key].setdefault(code, blank)
                for k in ("true", "pred", "correct"):
                    agg[k] += row[k]
                agg["confusion"].update(row["confusion"])
        for key in ("offsets", "offsets_coach"):
            out[key].extend(s[key])
        for key in ("early_known", "early_all"):
            out[key] = [out[key][0] + s[key][0], out[key][1] + s[key][1]]
    return out


# --- output --------------------------------------------------------------------------------------


def fmt(x: Any) -> str:
    if x is None:
        return "-"
    if isinstance(x, float):
        return f"{x:.3f}" if abs(x) < 10 else f"{x:.0f}"
    return str(x)


def table(headers: list[str], rows: list[list[Any]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    lines += ["| " + " | ".join(fmt(c) for c in row) + " |" for row in rows]
    return "\n".join(lines)


def scope_row(name: str, c_known: dict[str, int], c_all: dict[str, int]) -> list[Any]:
    rk, ra = rates(c_known), rates(c_all)
    return [name, ra["suggested"], rk["suggested"], rk["coach"], rk["matched"],
            ra["precision"], rk["precision"], rk["recall"], rk["f1"], rk["skill_acc"],
            rk["side_acc"], rk["action_f1"]]  # fmt: skip


SCOPE_HEAD = ["method", "suggested (all)", "known", "coach", "matched", "precision (all)",
              "precision (known)", "recall", "F1 (known)", "skill acc", "side acc",
              "action F1 (known)"]  # fmt: skip


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("export_dir", type=Path)
    ap.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    ap.add_argument("--video", action="append", default=[], help="only these video ids")
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--json", type=Path, help="also write the raw numbers here")
    ap.add_argument("--blind", type=Path, help="blind truth dir (<video>/blind_truth.json)")
    ap.add_argument("--agreed", action="store_true", help="blind: only the agreed contacts")
    ap.add_argument("--dump", type=Path, help="write v0's suggestions per game here")
    args = ap.parse_args(argv)

    files = sorted(p for p in args.export_dir.glob("*.json") if len(p.stem) == 36)
    if args.video:
        files = [p for p in files if p.stem in args.video]
    loaded = [
        load_game(json.loads(p.read_text()), args.root, args.blind, args.agreed) for p in files
    ]
    games = [g for g in loaded if g.rallies]
    if not games:
        raise SystemExit("no game with scored rallies")

    v0_pred = {g.video_id: suggest(g, None) for g in games}
    if args.dump:
        args.dump.mkdir(parents=True, exist_ok=True)
        for g in games:
            (args.dump / f"{g.video_id}.json").write_text(json.dumps(v0_pred[g.video_id]))
    v0 = {g.video_id: score_game(g, v0_pred[g.video_id]) for g in games}
    v1 = {}
    fitted: dict[str, bool] = {}
    for g in games:  # leave one game out: the other loaded games' training labels train v1
        model = ac.fit([o.tv for o in loaded if o is not g], threads=args.threads)
        fitted[g.video_id] = model is not None
        v1[g.video_id] = score_game(g, suggest(g, model) if model is not None else [])
    pooled = {"v0": pool(list(v0.values())), "v1": pool(list(v1.values()))}

    print("## Data\n")
    keys = sorted({k for g in loaded for k in g.notes})
    print(table(["data"] + [g.video_id[:8] for g in loaded],
                [[k] + [g.notes.get(k, 0) for g in loaded] for k in keys]))  # fmt: skip
    print("\nv1 fitted for each held-out game (no fit: no suggestions): " + ", ".join(
        f"{g.video_id[:8]} {fitted[g.video_id]}" for g in games))  # fmt: skip

    print("\n## Pooled, answered scope (every scored rally; truth = human labels)\n")
    print(table(SCOPE_HEAD, [
        scope_row(name, pooled[name]["known"], pooled[name]["all"]) for name in ("v0", "v1")
    ]))  # fmt: skip
    print("\n## Pooled, coach-tagged scope (only rallies a coach tagged)\n")
    print(table(SCOPE_HEAD, [
        scope_row(name, pooled[name]["coach"], pooled[name]["coach"]) for name in ("v0", "v1")
    ]))  # fmt: skip
    print("\n## Per game, answered scope\n")
    rows = []
    for g in games:
        for name, sc in (("v0", v0), ("v1", v1)):
            s = sc[g.video_id]
            rows.append([g.video_id[:8], *scope_row(name, s["known"], s["all"]), s["ceiling"]])
    print(table(["game", *SCOPE_HEAD, "contact ceiling"], rows))

    print(
        "\n## Per skill, pooled, answered scope (known suggestions; confusion = coach skill "
        "-> suggested skill of the matched contacts)\n"
    )
    rows = []
    for name in ("v0", "v1"):
        for code, s in sorted(pooled[name]["skills"].items()):
            s_all = pooled[name]["skills_all"].get(code, {"pred": 0, "correct": 0})
            rows.append([
                name, code, s["true"], s_all["pred"], s["pred"], s["correct"],
                _ratio(s_all["correct"], s_all["pred"]), _ratio(s["correct"], s["pred"]),
                _ratio(s["correct"], s["true"]),
                ", ".join(f"{k} {v}" for k, v in sorted(s["confusion"].items())),
            ])  # fmt: skip
    head = [
        "method",
        "skill",
        "coach",
        "suggested (all)",
        "known",
        "correct",
        "precision (all)",
        "precision (known)",
        "recall",
        "matched coach skill -> suggested",
    ]
    print(table(head, rows))

    print("\n## Timing of matched pairs (suggested - coach, ms)\n")
    rows = []
    for name in ("v0", "v1"):
        for scope, key in (("coach", "offsets_coach"), ("answered (circular)", "offsets")):
            for code, t in ev.summarise_offsets(pooled[name][key]).items():
                rows.append([name, scope, code, t["n"], t["median_ms"], t["median_abs_ms"],
                             t["p90_abs_ms"]])  # fmt: skip
    print(table(["method", "scope", "skill", "n", "median signed", "median abs", "p90 abs"], rows))

    print("\n## Patterns, pooled\n")
    rows = []
    for name in ("v0", "v1"):
        p = pooled[name]
        none_e = {"pred": 0, "correct": 0}
        e_all = p["skills_all"].get("E", none_e)
        e_known = p["skills"].get("E", none_e)
        serve_coach = ev.summarise_offsets(p["offsets_coach"]).get("S", {})
        serve_ans = ev.summarise_offsets(p["offsets"]).get("S", {})
        rows.append([
            name,
            f"{p['early_all'][0]} of {p['early_all'][1]}",
            f"{p['early_known'][0]} of {p['early_known'][1]}",
            f"{e_all['correct']} of {e_all['pred']}",
            f"{e_known['correct']} of {e_known['pred']}",
            rates(p["known"])["side_swap"],
            f"{serve_coach.get('n', 0)} / {serve_coach.get('median_ms')}",
            f"{serve_ans.get('n', 0)} / {serve_ans.get('median_ms')}",
        ])  # fmt: skip
    print(table(["method", "early S/R (all)", "early S/R (known)", "E correct (all)",
                 "E correct (known)", "side swap rate (known)", "serve n / median ms (coach)",
                 "serve n / median ms (answered, circular)"], rows))  # fmt: skip

    if args.json:
        dump = {
            "games": {g.video_id: dict(g.notes) for g in loaded},
            "v1_fitted": fitted,
            "pooled": {k: {s: v[s] for s in ("known", "all", "coach")} for k, v in pooled.items()},
        }
        args.json.write_text(json.dumps(dump, indent=1, default=str))


if __name__ == "__main__":
    main()
