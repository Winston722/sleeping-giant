"""The league from one season to the next: the finished season kept, and the renewed league (2026-12-26).

    python sync.py season [--replace]   # save the finished season by hand, or save it again after a stat correction
    python sync.py renew [--anyway]     # check the renewed league and switch config.json to it

Sleeper makes a new league, with a new id, when the commissioner renews: its `previous_league_id` is the old one, its
season the next. Trades and adds go on there, and moves made in the old league after its final are lost. So:

- **The finished season is kept.** Once a capture finds the season over (`season_over`), it writes the league, users,
  rosters, every week's matchups, the brackets, the transactions, the traded picks and the drafts to
  `data/seasons/<season>/`, once: no later capture writes over it (it names the weeks a stat correction changed since,
  and `season --replace` takes them, after the renewal too). dave-ledger reads the finished season from there
  under the renewed league's rosters (its `scripts/fetch_sleeper_league.py`).
- **Every capture looks for a league that follows ours** (`successors`). When our season is over and one exists, the
  capture stops and says so: the old league's rosters are no longer the league's. While our season is still being
  played it only says so and goes on.
- **`renew` switches the capture**, after its checks: the finished season is saved whole and as Sleeper has it now (a
  stat correction since is refused until `season --replace` takes it), the new league has the same managers (by Sleeper
  user id) and every team holds players, and what changed in the rosters' sizes, the scoring, the lineup slots, the
  settings and the traded picks is listed. The old id is kept in config.json's `previous_league_ids`.

No league id, user id or username is printed: teams are named by their roster number. Standard library only.
"""
from __future__ import annotations

import argparse
import json
import math
import shutil
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional

import sync

# What a finished season is kept as, one file each, as Sleeper serves them (`matchups`, `transactions`: by week, round)
FILES = ("league", "users", "rosters", "matchups", "winners_bracket", "losers_bracket", "transactions",
         "traded_picks", "drafts")

# A league's settings that are Sleeper's own running counts, not rules: `renew` lists any other one that changed
COUNTERS = {"leg", "last_scored_leg", "last_report", "daily_waivers_last_ran"}


class NotSaved(Exception):
    """Why a season was not saved."""


def folder() -> Path:
    return sync.ROOT / "data" / "seasons"


def last_week(league: Dict[str, Any]) -> int:
    """The league's last week: the regular season's, then one a playoff round."""
    st = league.get("settings") or {}
    teams = max(int(st.get("playoff_teams") or 2), 2)
    return int(st["playoff_week_start"]) - 1 + math.ceil(math.log2(teams))


def champion(winners: List[Dict[str, Any]]) -> Optional[int]:
    """The roster that won the final (the winners' bracket game for first place), or None before Sleeper has it."""
    return next((g["w"] for g in winners or [] if g.get("p") == 1 and g.get("w")), None)


def scored(league: Dict[str, Any]) -> bool:
    """Whether Sleeper has scored the league's last week."""
    return int((league.get("settings") or {}).get("last_scored_leg") or 0) >= last_week(league)


def season_over(league: Dict[str, Any], winners: List[Dict[str, Any]]) -> bool:
    """Whether the league's season is finished: Sleeper calls it complete, or has scored its last week and named the
    final's winner (its status changes only when the week turns, a day or more after the last game)."""
    return str(league.get("status")) == "complete" or (scored(league) and champion(winners) is not None)


def gaps(league: Dict[str, Any], rosters: List[Dict[str, Any]], matchups: Dict[str, Any]) -> List[int]:
    """The league's weeks that are not whole in `matchups`: a team's row missing, or nobody with a point."""
    teams = {r.get("roster_id") for r in rosters}
    out = []
    for w in range(1, last_week(league) + 1):
        rows = matchups.get(str(w)) or []
        if not teams <= {r.get("roster_id") for r in rows} or not any(float(r.get("points") or 0) for r in rows):
            out.append(w)
    return out


def results(league: Dict[str, Any]) -> Dict[str, Any]:
    """A finished season's matchups and brackets, asked of Sleeper week by week whatever week the NFL is in now."""
    lid = league["league_id"]
    return {"matchups": {str(w): sync._get(f"league/{lid}/matchups/{w}") or [] for w in range(1, last_week(league) + 1)},
            **{name: sync._get(f"league/{lid}/{name}") or [] for name in ("winners_bracket", "losers_bracket")}}


def fetch(league: Dict[str, Any]) -> Dict[str, Any]:
    """A finished season's parts, asked of Sleeper."""
    lid = league["league_id"]
    by_round = {str(r): sync._get(f"league/{lid}/transactions/{r}") or [] for r in sync.TRANSACTION_ROUNDS}
    return {"league": league, **results(league), "transactions": {r: rows for r, rows in by_round.items() if rows},
            **{name: sync._get(f"league/{lid}/{name}") or [] for name in ("users", "rosters", "traded_picks", "drafts")}}


def save(parts: Dict[str, Any], replace: bool = False) -> Path:
    """Write a finished season's parts to data/seasons/<season>/, whole or not at all. An existing one is kept
    (refused) unless `replace`; one with a week missing is refused."""
    league = parts["league"]
    season, out = str(league["season"]), folder() / str(league["season"])
    if out.exists() and not replace:
        raise NotSaved(f"the {season} season is already saved (data/seasons/{season}); --replace saves it again")
    missing = gaps(league, parts["rosters"], parts["matchups"])
    if missing:
        raise NotSaved(f"the {season} season is not saved: Sleeper has no results for week(s) "
                       f"{', '.join(map(str, missing))}")
    tmp = folder() / f".{season}.tmp"
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    for name in FILES:
        (tmp / f"{name}.json").write_text(json.dumps(parts[name], indent=2, sort_keys=True) + "\n")
    if out.exists():
        shutil.rmtree(out)
    tmp.rename(out)
    return out


def saved(league_id: str) -> Optional[Dict[str, Any]]:
    """The saved season of the league `league_id`, its parts by name; None when none is saved."""
    for f in sorted(folder().glob("[0-9]*/league.json")):
        if str(json.loads(f.read_text()).get("league_id")) == str(league_id):
            return {name: json.loads((f.parent / f"{name}.json").read_text()) for name in FILES}
    return None


def keep_season(league: Dict[str, Any]) -> None:
    """A capture's own save of a finished season: once, never over a saved one."""
    if saved(league["league_id"]) is not None:
        return
    parts = fetch(league)
    try:
        save(parts)
    except NotSaved as e:
        print(f"  NOTE: {e}")
        return
    print(f"  the {league['season']} season is over: saved to data/seasons/{league['season']}/ (commit it)")
    _say_no_champion(parts["winners_bracket"])


def _say_no_champion(winners: List[Dict[str, Any]]) -> None:
    if champion(winners) is None:
        print("  NOTE: Sleeper names no winner of the final yet: once it does, `python sync.py season --replace`")


def corrected(kept: Optional[Dict[str, Any]], now: Dict[str, Any]) -> List[str]:
    """What Sleeper has changed since the season `kept` was saved (a stat correction): the weeks whose points, a team's
    or a player's, are others in `now` (`results`' names), and the brackets. What `now` lacks is no change; nothing
    when no season is saved."""
    if kept is None:
        return []

    def moved(w: str) -> bool:
        was = {r.get("roster_id"): r for r in kept["matchups"][w]}
        return any(r.get(k) is not None and r[k] != was.get(r.get("roster_id"), {}).get(k)
                   for r in now["matchups"].get(w) or [] for k in ("points", "players_points"))
    return [f"week {w}" for w in sorted(kept["matchups"], key=int) if moved(w)] + [
        f"the {side}' bracket" for side in ("winners", "losers")
        if now[f"{side}_bracket"] and now[f"{side}_bracket"] != kept[f"{side}_bracket"]]


def keep_weeks(matchups: Dict[str, Any], league: Dict[str, Any]) -> Dict[str, Any]:
    """This capture's matchups, with any week the last capture of the same league held and this one lacks. Sleeper's
    state turns to another season, or its week starts again in the NFL playoffs, and the sweep then asks for fewer
    weeks: the season's results must not leave the file for that."""
    held, was = sync.RAW / "matchups.json", sync.RAW / "league.json"
    if not held.exists() or not was.exists():
        return matchups
    if str(json.loads(was.read_text()).get("league_id")) != str(league.get("league_id")):
        return matchups                                             # another league's: a renewed one starts afresh
    kept = {w: rows for w, rows in json.loads(held.read_text()).items() if w not in matchups}
    if not kept:
        return matchups
    print(f"  NOTE: week(s) {', '.join(sorted(kept, key=int))} kept from the last capture: this one brought no matchups "
          "for them")
    return {**kept, **matchups}


def successors(league: Dict[str, Any], users: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The leagues renewed from `league`: next season's leagues of its commissioners whose `previous_league_id` is
    this one (Sleeper lists a user's leagues by season; only a commissioner can renew)."""
    season, me = int(league["season"]) + 1, str(league["league_id"])
    asked = [u["user_id"] for u in users if u.get("is_owner")] or [u["user_id"] for u in users]
    found: Dict[str, Any] = {}
    for uid in asked:
        for lg in sync._get(f"user/{uid}/leagues/nfl/{season}") or []:
            if str(lg.get("previous_league_id")) == me:
                found[str(lg["league_id"])] = lg
    return list(found.values())


def renewed(league: Dict[str, Any], users: List[Dict[str, Any]], state: Dict[str, Any]) -> bool:
    """Whether a league follows ours. Not asked while Sleeper makes no league of the next season yet
    (`league_create_season`, which turns in December); a failed look is said, and never stops a capture."""
    opens = (state or {}).get("league_create_season")
    if opens and int(opens) <= int(league["season"]):
        return False
    try:
        return bool(successors(league, users))
    except RuntimeError:
        print("  NOTE: Sleeper did not answer whether a renewed league exists: the next capture looks again")
        return False


def after_the_final(league: Dict[str, Any], users: List[Dict[str, Any]], state: Dict[str, Any],
                    winners: List[Dict[str, Any]]) -> None:
    """The capture's look at the season's end, before it writes anything: the finished season saved, then a stop when
    the league has been renewed (with every week scored, the final's winner named or not)."""
    follows = renewed(league, users, state)
    over = season_over(league, winners) or (follows and scored(league))
    if over:
        keep_season(league)
    if follows and over:
        raise SystemExit(f"the league has been renewed: its {int(league['season']) + 1} league exists, and the "
                         f"{league['season']} one's rosters are out of date. Nothing captured. Run `python sync.py "
                         "renew`, then `python sync.py`")
    if follows:
        print(f"  NOTE: a {int(league['season']) + 1} league already follows ours; the {league['season']} season is "
              "still being played, so this capture goes on")


def _short(v: Any) -> str:
    return "none" if v is None else str(v)


def differences(old: Dict[str, Any], new: Dict[str, Any]) -> tuple[List[str], List[str]]:
    """(what stops the switch, what changed) between a saved season and the renewed league, both by parts (`FILES`'
    names; the new league's `league`, `rosters`, `traded_picks`). Teams by roster number, in the league named beside it,
    never by name."""
    stop, said = [], []
    a, b = old["league"], new["league"]
    ids_a = {str(r.get("owner_id")): r["roster_id"] for r in old["rosters"] if r.get("owner_id")}
    ids_b = {str(r.get("owner_id")): r["roster_id"] for r in new["rosters"] if r.get("owner_id")}
    if len(old["rosters"]) != len(new["rosters"]):
        stop.append(f"{len(old['rosters'])} teams before, {len(new['rosters'])} now")
    gone = sorted(r["roster_id"] for r in old["rosters"] if str(r.get("owner_id")) not in ids_b)
    if gone:
        stop.append(f"the managers of {a['season']}'s team(s) {', '.join(map(str, gone))} hold no team in the new "
                    "league (left, or not joined yet)")
    size = {str(r.get("owner_id")): len(r.get("players") or []) for r in new["rosters"]}
    if empty := sorted(r["roster_id"] for r in new["rosters"] if not r.get("players")):
        stop.append(f"the new league's team(s) {', '.join(map(str, empty))} hold no players (not carried over yet)")
    for r in old["rosters"]:
        was, now = len(r.get("players") or []), size.get(str(r.get("owner_id")))
        if now and now != was:
            said.append(f"{a['season']}'s team {r['roster_id']}: {was} players when the season was saved, {now} now")
    moved = sum(ids_b[o] != t for o, t in ids_a.items() if o in ids_b)
    if moved:
        said.append(f"{moved} team(s) have another roster number (dave-ledger matches them by manager)")
    sa, sb = a.get("scoring_settings") or {}, b.get("scoring_settings") or {}
    said += [f"scoring {k}: {_short(sa.get(k))} -> {_short(sb.get(k))}" for k in sorted(set(sa) | set(sb))
             if sa.get(k) != sb.get(k)]
    na, nb = Counter(a.get("roster_positions") or []), Counter(b.get("roster_positions") or [])
    said += [f"slots {k}: {na[k]} -> {nb[k]}" for k in sorted(set(na) | set(nb)) if na[k] != nb[k]]
    ta, tb = a.get("settings") or {}, b.get("settings") or {}
    said += [f"setting {k}: {_short(ta.get(k))} -> {_short(tb.get(k))}" for k in sorted({*ta, *tb} - COUNTERS)
             if ta.get(k) != tb.get(k)]

    def picks(rows, owner_of):                  # (season, round, original manager) -> the manager who holds it
        return {(str(p["season"]), p["round"], owner_of.get(p["roster_id"])): owner_of.get(p["owner_id"])
                for p in rows if int(p["season"]) > int(a["season"]) and p["owner_id"] != p["roster_id"]}
    pa = picks(old["traded_picks"], {t: o for o, t in ids_a.items()})
    pb = picks(new["traded_picks"], {t: o for o, t in ids_b.items()})
    lost = sum(pb.get(k) != v for k, v in pa.items())
    if lost:
        said.append(f"traded picks: {lost} of {len(pa)} future picks traded before are not with the same manager now "
                    "(traded since, or not carried over: check them on Sleeper)")
    return stop, said


def renew(argv: List[str]) -> int:
    ap = argparse.ArgumentParser(prog="sync.py renew", description="Switch config.json to the renewed league.")
    ap.add_argument("--anyway", action="store_true",
                    help="switch though a manager of the old league holds no team in the new one, or a team no players")
    a = ap.parse_args(argv)
    path = sync.ROOT / "config.json"
    cfg = json.loads(path.read_text())
    lid = str(cfg["league_id"])
    old = saved(lid)
    if old is None:
        ours = sync._get(f"league/{lid}") or {}
        if saved(str(ours.get("previous_league_id"))) is not None:
            raise SystemExit(f"config.json already names the {ours['season']} league, renewed from the saved season: nothing "
                             "to switch, run `python sync.py`")
        raise SystemExit("the finished season is not saved yet, and the renewed league does not hold it: run `python "
                         "sync.py` once Sleeper has scored the last week (it saves the season and stops), or `python "
                         "sync.py season`, then renew again")
    season = old["league"]["season"]
    missing = gaps(old["league"], old["rosters"], old["matchups"])
    if missing:
        raise SystemExit(f"data/seasons/{season} lacks week(s) {', '.join(map(str, missing))}: run `python sync.py "
                         "season --replace`, then renew again")
    if changed := corrected(old, results(old["league"])):
        raise SystemExit(f"Sleeper has changed {', '.join(changed)} since the {season} season was saved (a stat "
                         "correction), and no capture of the new league would say so: run `python sync.py season --replace`, "
                         "then renew again")
    found = successors(old["league"], old["users"])
    if not found:
        raise SystemExit(f"no {int(season) + 1} league follows ours yet: the commissioner has not renewed it")
    if len(found) > 1:
        raise SystemExit(f"{len(found)} leagues say they follow ours: ask the commissioner which one is the league, and "
                         "put its id in config.json by hand (the old one goes in previous_league_ids)")
    nid = str(found[0]["league_id"])
    new = {name: sync._get(f"league/{nid}{'' if name == 'league' else '/' + name}")
           for name in ("league", "rosters", "traded_picks")}
    stop, said = differences(old, {**new, "traded_picks": new["traded_picks"] or []})
    print(f"the {season} season is saved whole; the {new['league']['season']} league has {len(new['rosters'])} teams")
    _say_no_champion(old["winners_bracket"])
    for x in stop + said:
        print(f"  {x}")
    if stop and not a.anyway:
        raise SystemExit("not switched: the new league is not whole. Wait until Sleeper has filled its rosters and the "
                         "managers have joined, or --anyway when the change is meant")
    if not said and not stop:
        print("  same managers, roster sizes, scoring, slots, settings and traded picks")
    cfg = {**cfg, "league_id": nid, "previous_league_ids": [*cfg.get("previous_league_ids", []), lid]}
    path.write_text(json.dumps(cfg, indent=2) + "\n")
    print("config.json names the renewed league, the old one kept in previous_league_ids. Next: `python sync.py`, then "
          "dave-ledger's scripts/fetch_sleeper_league.py --from-raw, and commit both")
    return 0


def season(argv: List[str]) -> int:
    ap = argparse.ArgumentParser(prog="sync.py season", description="Save the finished season by hand.")
    ap.add_argument("--replace", action="store_true", help="save it again over the one kept (after a stat correction)")
    a = ap.parse_args(argv)
    cfg = json.loads((sync.ROOT / "config.json").read_text())
    league = sync._get(f"league/{cfg['league_id']}")
    if not scored(league) and str(league.get("status")) != "complete":
        # renewed already: the season that ended, by Sleeper's own link back where config.json was switched by hand
        back = None if (league.get("settings") or {}).get("last_scored_leg") else league.get("previous_league_id")
        before = cfg.get("previous_league_ids") or [x for x in [back] if str(x or 0) != "0"]
        if not before:
            raise SystemExit(f"the {league['season']} season is not over: Sleeper has scored week "
                             f"{(league.get('settings') or {}).get('last_scored_leg') or 0} of {last_week(league)}")
        league = sync._get(f"league/{before[-1]}")                  # renewed already: the season that ended
    parts = fetch(league)
    try:
        save(parts, replace=a.replace)
    except NotSaved as e:
        raise SystemExit(str(e)) from None
    print(f"the {league['season']} season saved to data/seasons/{league['season']}/ (commit it)")
    _say_no_champion(parts["winners_bracket"])
    return 0


def main(argv: List[str]) -> int:
    """`sync.py season` and `sync.py renew`; a failed request is said without its address, which holds a league id."""
    try:
        return {"season": season, "renew": renew}[argv[0]](argv[1:])
    except RuntimeError:
        raise SystemExit("Sleeper did not answer: nothing changed; try again") from None
