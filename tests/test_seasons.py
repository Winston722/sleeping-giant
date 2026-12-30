"""The league from one season to the next (seasons.py, 2026-12-26): the finished season is kept once, a capture never
loses weeks it had, a renewed league stops the capture, and `sync.py renew` checks it before it switches. Made-up
leagues of four teams: three regular weeks, semifinals in week 4, the final in week 5."""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import seasons  # noqa: E402
import sync  # noqa: E402

OLD, NEW = "old-league", "new-league"
STATE = {"season": "2026", "season_type": "regular", "week": 5, "league_create_season": "2027"}


def league(lid=OLD, season="2026", prev="0", status="post_season", done=4, **over):
    return {"league_id": lid, "season": season, "previous_league_id": prev, "status": status, "name": "Made up",
            "total_rosters": 4, "roster_positions": ["QB", "WR", "BN"], "scoring_settings": {"rec": 1.0},
            "settings": {"playoff_week_start": 4, "playoff_teams": 4, "last_scored_leg": done, "draft_rounds": 2,
                         "taxi_slots": 2, **over}}


def rosters(order=(1, 2, 3, 4)):
    """Team k of the old league at the k-th number of `order`, its manager and players with it."""
    return [{"roster_id": n, "owner_id": f"u{k}", "players": [str(k)], "taxi": [], "reserve": [], "settings": {}}
            for k, n in enumerate(order, 1)]


def week(w):
    return [{"roster_id": r, "matchup_id": (r + 1) // 2, "points": 10.0 * w + r, "players": [str(r)]}
            for r in (1, 2, 3, 4)]


def sleeper(lg=None, weeks=5, winner=None, state=STATE, after=(), new_rosters=None, new_picks=None):
    """Sleeper's answers by path. `after`: the commissioner's leagues of the next season."""
    lg = lg or league()
    out = {"state/nfl": state, "players/nfl": {str(k): {"player_id": str(k), "position": "WR"} for k in range(1, 5)}}
    for x, rr, tp in ((lg, rosters(), [{"season": "2027", "round": 1, "roster_id": 2, "owner_id": 1,
                                        "previous_owner_id": 2}]),
                      *((a, new_rosters or rosters(), new_picks) for a in after)):
        lid = x["league_id"]
        out |= {f"league/{lid}": x, f"league/{lid}/rosters": rr, f"league/{lid}/traded_picks": tp or [],
                f"league/{lid}/users": [{"user_id": f"u{k}", "display_name": f"handle{k}", "is_owner": k == 3}
                                        for k in range(1, 5)],
                f"league/{lid}/drafts": [{"season": x["season"], "type": "linear"}],
                f"league/{lid}/transactions/3": [{"type": "waiver", "status": "complete"}],
                f"league/{lid}/losers_bracket": []}
    out |= {f"league/{lg['league_id']}/matchups/{w}": week(w) for w in range(1, weeks + 1)}
    out[f"league/{lg['league_id']}/winners_bracket"] = [{"r": 2, "m": 3, "p": 1, "t1": 1, "t2": 2, "w": winner}]
    out["user/u3/leagues/nfl/2027"] = list(after)
    return out


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A copy of the repository's layout with Sleeper answered from `repo.say` (every request in `repo.asked`)."""
    class Repo:
        root, say, asked = tmp_path, {}, []

        def raw(self, name):
            return json.loads((tmp_path / "data" / "raw" / f"{name}.json").read_text())

        def config(self):
            return json.loads((tmp_path / "config.json").read_text())

        def season(self, name):
            return json.loads((tmp_path / "data" / "seasons" / "2026" / f"{name}.json").read_text())

        def files(self):
            return {str(p.relative_to(tmp_path)): p.read_bytes() for p in sorted(tmp_path.rglob("*")) if p.is_file()}
    r = Repo()
    (tmp_path / "config.json").write_text(json.dumps({"league_id": OLD, "id_type": "sleeper"}, indent=2) + "\n")

    def get(path, retries=4):
        r.asked.append(path)
        return copy.deepcopy(r.say.get(path))
    monkeypatch.setattr(sync, "ROOT", tmp_path)
    monkeypatch.setattr(sync, "RAW", tmp_path / "data" / "raw")
    monkeypatch.setattr(sync, "_get", get)
    return r


def test_a_capture_while_the_season_runs_keeps_no_season(repo):
    """In season nothing changes: the same files, the matchups Sleeper's state names, and one more question from
    December on (before it Sleeper makes no league of the next season, so it is not asked)."""
    repo.say = sleeper(weeks=5)
    sync.main()
    raw = {f"data/raw/{n}.json" for n in ("league", "rosters", "users", "state", "traded_picks", "matchups",
                                          "players_rostered", "transactions", "winners_bracket", "losers_bracket",
                                          "players", "players.fetched_at")}
    injuries = {f for f in repo.files() if f.startswith("data/raw/injuries/")}
    assert set(repo.files()) == raw | injuries | {"config.json", "data/league_state.json"} and len(injuries) == 1
    assert repo.raw("matchups") == {str(w): week(w) for w in range(1, 6)}
    assert repo.asked.count("user/u3/leagues/nfl/2027") == 1 and not any("drafts" in p for p in repo.asked)
    repo.asked.clear()
    repo.say = sleeper(state={**STATE, "league_create_season": "2026"})
    sync.main()
    assert not any(p.startswith("user/") for p in repo.asked)


def test_a_finished_season_is_saved_once_and_never_written_over(repo, capsys):
    repo.say = sleeper(league(done=5), winner=2)
    sync.main()
    assert sorted(p.name for p in (repo.root / "data" / "seasons" / "2026").iterdir()) == sorted(
        f"{n}.json" for n in seasons.FILES)
    assert repo.season("matchups") == {str(w): week(w) for w in range(1, 6)}
    assert repo.season("winners_bracket")[0]["w"] == 2 and repo.season("drafts")[0]["type"] == "linear"
    kept = {k: v for k, v in repo.files().items() if "seasons" in k}
    # a stat correction later: said, not taken; the raw capture has it
    changed = week(5)
    changed[0]["points"] += 1.5
    repo.say[f"league/{OLD}/matchups/5"] = changed
    capsys.readouterr()
    sync.main()
    assert {k: v for k, v in repo.files().items() if "seasons" in k} == kept
    assert "changed week 5" in capsys.readouterr().out and repo.raw("matchups")["5"] == changed
    with pytest.raises(SystemExit, match="already saved"):
        seasons.main(["season"])
    assert seasons.main(["season", "--replace"]) == 0 and repo.season("matchups")["5"] == changed


def test_a_week_without_results_or_a_final_without_a_winner_is_not_a_finished_season(repo):
    repo.say = sleeper(league(done=5), winner=None)                    # scored, but Sleeper names no champion yet
    sync.main()
    assert not (repo.root / "data" / "seasons").exists()
    repo.say = sleeper(league(done=5, status="complete"), winner=2, weeks=4)          # the final's week is missing
    sync.main()                                                        # said, never a failed capture
    assert not (repo.root / "data" / "seasons").exists() and "5" in repo.raw("matchups")       # the last capture's week 5 stays
    with pytest.raises(SystemExit, match=r"no results for week\(s\) 5"):
        seasons.main(["season"])
    repo.say = sleeper(league(done=5), winner=None)                    # by hand, every week scored is enough
    assert seasons.main(["season"]) == 0


def test_a_shrinking_capture_is_refused(repo, capsys):
    """Sleeper's week starts again in the NFL playoffs, or its state turns to the next season: the weeks stay."""
    repo.say = sleeper(weeks=5)
    sync.main()
    for state in ({**STATE, "season_type": "post", "week": 1}, {**STATE, "season": "2027", "season_type": "off"}):
        capsys.readouterr()
        repo.say = sleeper(weeks=5, state=state)
        sync.main()
        assert repo.raw("matchups") == {str(w): week(w) for w in range(1, 6)}
        assert "kept from the last capture" in capsys.readouterr().out


def test_a_renewed_league_stops_the_capture_after_the_final_only(repo, capsys):
    new = league(NEW, "2027", prev=OLD, status="pre_draft", done=0)
    repo.say = sleeper(after=[league("other", "2027", prev="another")])          # another league's successor: not ours
    sync.main()
    assert "follows" not in capsys.readouterr().out
    repo.say = sleeper(after=[new])                                    # renewed early: the season is still played
    sync.main()
    assert "still being played" in capsys.readouterr().out
    before = repo.raw("rosters")
    repo.say = sleeper(league(done=5), winner=2, after=[new])
    repo.say[f"league/{OLD}/rosters"][0]["players"] = ["9"]
    with pytest.raises(SystemExit) as e:
        sync.main()
    assert "sync.py renew" in str(e.value) and OLD not in str(e.value) and NEW not in str(e.value)
    assert repo.raw("rosters") == before                               # nothing captured
    assert repo.season("league")["league_id"] == OLD                   # but the finished season is saved


def test_renew_checks_then_switches_and_keeps_the_old_id(repo, capsys):
    new = league(NEW, "2027", prev=OLD, status="pre_draft", done=0)
    repo.say = sleeper(league(done=5), winner=2)
    with pytest.raises(SystemExit, match="not saved yet"):
        seasons.main(["renew"])
    sync.main()
    with pytest.raises(SystemExit, match="no 2027 league follows ours yet"):
        seasons.main(["renew"])
    # renewed with its roster numbers moved, the one traded pick carried over, and one rule changed
    order = (3, 1, 4, 2)
    new["scoring_settings"] = {"rec": 0.5}
    new["roster_positions"] = ["QB", "WR", "WR", "BN"]
    new["settings"] |= {"taxi_slots": 3, "playoff_type": 1, "last_report": 9}
    picks = [{"season": "2027", "round": 1, "roster_id": 1, "owner_id": 3, "previous_owner_id": 1}]
    repo.say = sleeper(league(done=5), winner=2, after=[new], new_rosters=rosters(order), new_picks=picks)
    capsys.readouterr()
    assert seasons.main(["renew"]) == 0
    said = capsys.readouterr().out
    assert repo.config() == {"league_id": NEW, "id_type": "sleeper", "previous_league_ids": [OLD]}
    for x in ("4 team(s) have another roster number", "scoring rec: 1.0 -> 0.5", "slots WR: 1 -> 2",
              "setting taxi_slots: 2 -> 3", "setting playoff_type: none -> 1"):
        assert x in said
    assert "last_" not in said                                         # Sleeper's own counts are no rules
    assert "traded picks" not in said and OLD not in said and NEW not in said and "handle" not in said
    # the next capture is the renewed league's: no weeks of the old season in it, and the saved season untouched
    sync.main()
    assert repo.raw("league")["league_id"] == NEW and repo.raw("matchups") == {}
    assert len(repo.season("matchups")) == 5
    # a stat correction after the switch still reaches the finished season
    repo.say[f"league/{OLD}/matchups/5"][0]["points"] = 99.0
    assert seasons.main(["season", "--replace"]) == 0 and repo.season("matchups")["5"][0]["points"] == 99.0


def test_renew_waits_for_the_managers(repo, capsys):
    new = league(NEW, "2027", prev=OLD, status="pre_draft", done=0)
    three = rosters()
    three[1]["owner_id"] = None                                        # team 2's manager has not joined yet
    repo.say = sleeper(league(done=5), winner=2, after=[new], new_rosters=three)
    with pytest.raises(SystemExit):
        sync.main()
    with pytest.raises(SystemExit, match="not switched"):
        seasons.main(["renew"])
    out = capsys.readouterr().out
    assert "team(s) 2 hold no team" in out and "1 of 1 future picks" in out        # the pick was not carried over
    assert repo.config()["league_id"] == OLD
    assert seasons.main(["renew", "--anyway"]) == 0 and repo.config()["league_id"] == NEW
    with pytest.raises(SystemExit, match="already names the 2027 league"):         # its own season has not ended
        seasons.main(["renew"])


def test_renew_waits_for_the_rosters(repo, capsys):
    """Sleeper's new league before its rosters are filled: a team without a player stops the switch, a smaller one is
    said."""
    rows = rosters()
    rows[0]["players"], rows[2]["players"] = None, ["3", "33"]
    repo.say = sleeper(league(done=5), winner=2, after=[league(NEW, "2027", prev=OLD, done=0)], new_rosters=rows)
    with pytest.raises(SystemExit):
        sync.main()
    with pytest.raises(SystemExit, match="not whole"):
        seasons.main(["renew"])
    out = capsys.readouterr().out
    assert "team(s) 1 hold no players" in out and "2026's team 3: 1 players when the season was saved, 2 now" in out
    assert "team 2:" not in out and "team 4:" not in out and repo.config()["league_id"] == OLD


def test_renew_takes_no_season_sleeper_has_changed_since(repo, capsys):
    """A correction after the season was saved, seen by a capture or not, stops the switch until it is taken: the
    winner of the final, a team's points, or one bench player's (which move the maximum possible points alone)."""
    new = league(NEW, "2027", prev=OLD, status="pre_draft", done=0)
    repo.say = sleeper(league(done=5), winner=None, after=[new])
    with pytest.raises(SystemExit):
        sync.main()                                                    # saved with every week scored, no winner named
    assert "names no winner" in capsys.readouterr().out
    repo.say[f"league/{OLD}/matchups/2"][3]["players_points"] = {"4": 3.0}
    repo.say[f"league/{OLD}/matchups/5"][0]["points"] = 81.0
    repo.say[f"league/{OLD}/winners_bracket"][0]["w"] = 1
    with pytest.raises(SystemExit, match="changed week 2, week 5, the winners' bracket since the 2026 season was saved"):
        seasons.main(["renew"])
    assert repo.config()["league_id"] == OLD
    assert seasons.main(["season", "--replace"]) == 0 and seasons.main(["renew"]) == 0
    assert repo.season("winners_bracket")[0]["w"] == 1 and repo.season("matchups")["5"][0]["points"] == 81.0


def test_renew_says_the_final_has_no_winner_yet(repo, capsys):
    repo.say = sleeper(league(done=5), winner=None, after=[league(NEW, "2027", prev=OLD, done=0)])
    with pytest.raises(SystemExit):
        sync.main()
    capsys.readouterr()
    assert seasons.main(["renew"]) == 0 and "names no winner of the final yet" in capsys.readouterr().out


def test_a_config_switched_by_hand_finds_its_way_back(repo):
    repo.say = sleeper(league(done=5), winner=2, after=[league(NEW, "2027", prev=OLD, status="pre_draft", done=0)])
    (repo.root / "config.json").write_text(json.dumps({"league_id": NEW}))
    with pytest.raises(SystemExit, match="not saved yet"):
        seasons.main(["renew"])
    assert seasons.main(["season"]) == 0 and repo.season("league")["league_id"] == OLD
    with pytest.raises(SystemExit, match="already names the 2027 league"):
        seasons.main(["renew"])
    # a league in season never saves the one before it
    repo.say = sleeper(league(OLD, prev="older", done=4))
    (repo.root / "config.json").write_text(json.dumps({"league_id": OLD}))
    with pytest.raises(SystemExit, match="the 2026 season is not over"):
        seasons.main(["season"])


def test_a_failed_look_never_stops_a_capture_nor_shows_an_id(repo, monkeypatch, capsys):
    repo.say = sleeper()
    get = sync._get

    def broken(path, retries=4):
        if path.startswith("user/"):
            raise RuntimeError(f"Failed to GET {path}")
        return get(path)
    monkeypatch.setattr(sync, "_get", broken)
    sync.main()
    assert "did not answer" in capsys.readouterr().out and set(repo.raw("matchups")) == {"1", "2", "3", "4", "5"}
    monkeypatch.setattr(sync, "_get", lambda path, retries=4: (_ for _ in ()).throw(RuntimeError(f"GET {path}")))
    with pytest.raises(SystemExit) as e:
        seasons.main(["season"])
    assert OLD not in str(e.value)
