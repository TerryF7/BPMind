"""按稳定 ID 比较两个快照；录像核验与原始接口差异分别计数。"""

import csv
import json
import sqlite3
import zlib
from collections import Counter, defaultdict
from decimal import ROUND_HALF_UP, Decimal
from itertools import groupby


def csvfile(directory, name, columns, records):
    with (directory / (name + ".csv")).open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(columns)
        w.writerows(records)


def index(records, key):
    result = {}
    for row in records:
        rid = row[key]
        if rid in result:
            raise ValueError(f"重复的 {key}={rid}")
        result[rid] = row
    return result


def grouped(db, sql):
    result = defaultdict(list)
    for row in db.execute(sql):
        result[row[0]].append(tuple(row)[1:])
    return result


def jsonl(file):
    with file.open(encoding="utf-8-sig") as f:
        for line in f:
            if line.strip():
                yield json.loads(line)


def token(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def named(actions):
    return [
        (camp, action, hid)
        for camp, action, hid, name, *_ in actions
        if name and hid not in (None, "0")
    ]


def rounded(value):
    return float(
        Decimal.from_float(float(value)).quantize(
            Decimal("0.1"), rounding=ROUND_HALF_UP
        )
    )


def scoped_stats(db, data, dest):
    local = {}
    for scope, group in [
        ("all", "'all'"),
        ("year", "cast(l.year as text)"),
        ("league", "l.league_id"),
    ]:
        joins = " from games g join matches m using(match_id) join leagues l using(league_id) "
        denom = dict(
            db.execute(
                "select "
                + group
                + ",count(*)"
                + joins
                + "where g.bp_status='count_complete' group by 1"
            )
        )
        for k, h, p, b, w in db.execute(
            "select "
            + group
            + ", a.hero_name,sum(a.action='pick'),sum(a.action='ban'),sum(a.action='pick' and g.win_camp=a.camp)"
            + joins
            + "join bp_actions a using(game_id) where g.bp_status='count_complete' group by 1,2"
        ):
            local[scope, str(k), h] = (denom[k], p, b, w)
    remote = {}
    for scope, fn in [("all", "all"), ("year", "by-year"), ("league", "by-league")]:
        for key, stats in json.loads(
            (data / f"stats/hero-stats-{fn}.json").read_text()
        ).items():
            for r in stats["heroes"]:
                remote[scope, str(key), r["hero"]] = (
                    stats["games"],
                    r["picks"],
                    r["bans"],
                    r["wins"],
                )
    blank = (None,) * 4
    rows = [
        (*k, *local.get(k, blank), *remote.get(k, blank))
        for k in sorted(local.keys() | remote.keys())
        if local.get(k) != remote.get(k)
    ]
    csvfile(
        dest,
        "hero_statistics",
        ["scope", "key", "hero"]
        + [
            p + "_" + k
            for p in ["local", "upstream"]
            for k in ["games_in_scope", "picks", "bans", "wins"]
        ],
        rows,
    )
    return len(rows)


def compare(db, archive, revision, upstream, dest):
    data = upstream / "data"
    db.row_factory = sqlite3.Row
    loc_l = index(db.execute("select * from leagues"), "league_id")
    loc_m = index(db.execute("select * from matches"), "match_id")
    loc_g = index(db.execute("select * from games"), "game_id")
    ul = index(json.loads((data / "leagues.json").read_text()), "league_id")
    with (data / "matches.csv").open(encoding="utf-8-sig", newline="") as f:
        um = index(csv.DictReader(f), "match_id")
    ug = index(jsonl(data / "battles.jsonl"), "battle_id")
    up = index(jsonl(data / "players.jsonl"), "battle_id")
    if up.keys() != ug.keys():
        raise ValueError("上游阵容和小局键不一致")
    acts = grouped(
        db,
        "select game_id,camp,action,source_hero_id,hero_name,position from bp_actions order by game_id,source_order",
    )
    lineups = grouped(
        db,
        "select game_id,camp,hero_name,player_name,position_name from lineups order by game_id,source_order",
    )
    reviewed = grouped(
        db, "select game_id,camp,action,hero_id,hero_name from analysis_bp_actions"
    )
    checks = grouped(
        db,
        "select game_id, camp,action,hero_id,verified_order_from,verified_order_to from analysis_bp_actions where verified_order_from is not null",
    )
    prec = grouped(
        db,
        "select game_id,earlier_camp,earlier_action,earlier_hero_id,later_camp,later_action,later_hero_id from verified_precedence",
    )
    review_ids = (
        set(checks)
        | set(prec)
        | {x[0] for x in db.execute("select game_id from partial_game_reviews")}
    )
    arc = sqlite3.connect(archive.resolve().as_uri() + "?mode=ro", uri=True)
    field, only, game_rows, action_rows, order_rows = [], [], [], [], []
    coverage = {}
    for level, ls, us in [
        ("league", loc_l, ul),
        ("match", loc_m, um),
        ("game", loc_g, ug),
    ]:
        li, ui = ls.keys(), us.keys()
        coverage[level] = {
            "local": len(li),
            "upstream": len(ui),
            "shared": len(li & ui),
            "local_only": len(li - ui),
            "upstream_only": len(ui - li),
        }
        for k in sorted(li ^ ui):
            if level == "game":
                if k in ls:
                    mid = ls[k]["match_id"]
                    lg = loc_m[mid]["league_id"]
                else:
                    mid = us[k]["match_id"]
                    lg = us[k]["league_id"]
            elif level == "match":
                mid = k
                lg = (ls[k] if k in ls else us[k])["league_id"]
            else:
                mid = None
                lg = k
            only.append(
                (level, k, lg, mid, "local_only" if k in ls else "upstream_only")
            )

    def differs(level, key, field_name, a, b):
        if a != b:
            field.append((level, key, field_name, token(a), token(b)))

    original_leagues = index(
        json.loads((data / "provenance/source-leagues.json").read_text()), "league_id"
    )
    if original_leagues.keys() != ul.keys():
        raise ValueError("上游两个赛事目录的 ID 不一致")
    for k in sorted(loc_l.keys() & ul.keys()):
        differs(
            "league", k, "status", loc_l[k]["status"], original_leagues[k]["status"]
        )
        for name in [
            "league_name",
            "league_type",
            "year",
            "season",
            "start_time",
            "end_time",
        ]:
            value = loc_l[k][name]
            if name == "season" and value not in ("", None):
                value = int(value)
            differs("league", k, name, value, ul[k][name])
    local_games_by_match = Counter(g["match_id"] for g in loc_g.values())
    leagues_shared = loc_l.keys() & ul.keys()
    for lid in sorted(leagues_shared):
        local_matches = [m["match_id"] for m in loc_m.values() if m["league_id"] == lid]
        gids = [g for g in loc_g.values() if loc_m[g["match_id"]]["league_id"] == lid]
        for key, val in [
            ("matches", len(local_matches)),
            ("games", len(gids)),
            ("games_with_bp", sum(bool(acts[g["game_id"]]) for g in gids)),
            ("games_complete", sum(g["bp_status"] == "count_complete" for g in gids)),
        ]:
            differs("league", lid, key, val, ul[lid][key])
    venues = {}
    for sha in {m["source_sha256"] for m in loc_m.values()}:
        result = arc.execute(
            "select compressed from bodies where sha256=?", (sha,)
        ).fetchone()
        for match_data in json.loads(zlib.decompress(result[0]))["results"]:
            venues[sha, str(match_data["match_id"])] = (
                match_data.get("match_address") or ""
            )
    for k in sorted(loc_m.keys() & um.keys()):
        m, r = loc_m[k], um[k]
        win = m["winner_slot"]
        winner = m["team1_name"] if win == 1 else m["team2_name"] if win == 2 else ""
        for key, v in [
            ("league_id", m["league_id"]),
            ("league", loc_l[m["league_id"]]["league_name"]),
            ("year", loc_l[m["league_id"]]["year"]),
            ("date", (m["start_time"] or "")[:10]),
            ("venue", venues[m["source_sha256"], k]),
            ("stage", m["stage_name"]),
            ("bo", m["bo"]),
            ("team1", m["team1_name"]),
            ("team2", m["team2_name"]),
            ("score1", m["team1_score"]),
            ("score2", m["team2_score"]),
            ("winner", winner),
            ("games", local_games_by_match[k]),
        ]:
            uv = r[key]
            if key in ("year", "bo", "score1", "score2", "games"):
                uv = int(uv) if uv else None
            differs("match", k, key, v, uv)
    stats = Counter()
    side = lambda n: {1: "blue", 2: "red"}.get(n)
    hdr = [
        "game_id",
        "league_id",
        "match_id",
        "presence",
        "local_bp_status",
        "upstream_complete",
        "local_blue_id",
        "local_red_id",
        "upstream_blue_id",
        "upstream_red_id",
        "teams",
        "local_winner",
        "upstream_winner",
        "local_actions",
        "upstream_actions",
        "raw_draft",
        "named_sequence",
        "lineup",
        "review_vs_upstream",
        "order_difference_detail",
        "local_winning_team_id",
        "upstream_winning_team_id",
    ]
    for k in sorted(loc_g.keys() | ug.keys()):
        g, r = loc_g.get(k), ug.get(k)
        if g is None or r is None:
            mid = g["match_id"] if g else r["match_id"]
            lg = loc_m[mid]["league_id"] if g else r["league_id"]
            game_rows.append(
                (
                    k,
                    lg,
                    mid,
                    "local_only" if g else "upstream_only",
                    g["bp_status"] if g else None,
                    r["complete"] if r else None,
                    g["blue_team_id"] if g else None,
                    g["red_team_id"] if g else None,
                    r["blue"]["team_id"] if r else None,
                    r["red"]["team_id"] if r else None,
                    None,
                    side(g["win_camp"]) if g else None,
                    r["winner_side"] if r else None,
                    len(acts[k]) if g else None,
                    len(r["draft"]) if r else None,
                    None,
                    None,
                    None,
                    None,
                    None,
                    None,
                    None,
                )
            )
            continue
        m = loc_m[g["match_id"]]
        lid = m["league_id"]
        lg = loc_l[lid]
        local = (g["blue_team_id"], g["red_team_id"])
        remote = (r["blue"]["team_id"], r["red"]["team_id"])
        teams = (
            "identical"
            if local == remote
            else "reversed"
            if all(local + remote) and local == remote[::-1]
            else "other"
        )
        stats["teams_" + teams] += 1
        ws = side(g["win_camp"])
        uw = r["winner_side"]
        if uw != ws:
            stats["winner_camp_diff"] += 1
        wt = local[g["win_camp"] - 1] if ws else None
        uteam = r[uw]["team_id"] if uw else None
        if wt != uteam:
            stats["winner_team_diff"] += 1
        if not wt or not uteam:
            stats["winner_team_unknown"] += 1
        elif wt != uteam:
            stats["winner_team_conflict"] += 1
        duration = (g["duration_ms"] + 500) // 1000 if g["duration_ms"] else None
        for key, x, y in [
            ("match_id", g["match_id"], r["match_id"]),
            ("game_no", g["game_number"], r["game_no"]),
            ("league_id", lid, r["league_id"]),
            ("league", lg["league_name"], r["league"]),
            ("year", lg["year"], r["year"]),
            ("league_type", lg["league_type"], r["league_type"]),
            ("date", (m["start_time"] or "")[:10], r["date"]),
            ("stage", m["stage_name"], r["stage"]),
            ("bo", m["bo"], r["bo"]),
            ("winner_side", ws, uw),
            ("winner_team_id", wt, uteam),
            ("duration_sec", duration, r["duration_sec"]),
            ("bans", g["ban_count"], r["bans"]),
            ("picks", g["pick_count"], r["picks"]),
            ("complete", g["bp_status"] == "count_complete", r["complete"]),
            (
                "first_pick_side",
                next((side(a[0]) for a in acts[k] if a[1] == "pick"), None),
                r["first_pick_side"],
            ),
        ]:
            differs("game", k, key, x, y)
        receipt = arc.execute(
            "select compressed from observations join bodies using(sha256) where url=? and id<=? and compressed is not null order by id desc limit 1",
            (g["source_url"], revision),
        ).fetchone()
        if not receipt:
            raise ValueError("没有归档小局 " + k)
        body = json.loads(zlib.decompress(receipt[0]))["data"]
        if str(body["battle_id"]) != k:
            raise ValueError(k)
        for n, label in [(1, "blue"), (2, "red")]:
            team = r[label]
            raw = body.get("camp" + str(n), {})
            for key, val in [
                ("team_id", local[n - 1]),
                ("team", g[label + "_team_name"]),
                ("abbr", raw.get("team_abbreviation") or None),
                ("win", None if ws is None else ws == label),
            ]:
                differs(
                    "game",
                    k,
                    label + "." + key,
                    val,
                    (team.get(key) or None) if key == "abbr" else team.get(key),
                )
            if local[n - 1] in (m["team1_id"], m["team2_id"]):
                score = (
                    m["team1_score"]
                    if local[n - 1] == m["team1_id"]
                    else m["team2_score"]
                )
                differs("game", k, label + ".series_score", score, team.get("score"))
            for metric, raw_key in [
                ("kills", "kill_num"),
                ("deaths", "death_num"),
                ("assists", "assist_num"),
                ("gold", "gold"),
                ("towers", "push_tower_num"),
            ]:
                differs(
                    "game",
                    k,
                    label + "." + metric,
                    raw.get(raw_key),
                    (r["stats"][label] or {}).get(metric),
                )
        ua = [
            (
                x["camp"],
                x["action"],
                str(x["hid"]) if x["hid"] is not None else None,
                x["hero"],
                x["pos"],
            )
            for x in r["draft"]
        ]
        if [a["n"] for a in r["draft"]] != list(range(1, len(ua) + 1)):
            raise ValueError("上游动作序号非连续 " + k)
        la = acts[k]
        nl, nu = named(la), named(ua)
        rawmatch = la == ua
        seq = (
            "identical"
            if nl == nu
            else "order_only"
            if Counter(nl) == Counter(nu)
            else "different_actions"
        )
        order_detail = None
        if seq == "order_only":
            lgroups = [
                (side_act, list(items))
                for side_act, items in groupby(nl, lambda x: x[:2])
            ]
            ugroups = [
                (side_act, list(items))
                for side_act, items in groupby(nu, lambda x: x[:2])
            ]
            same_groups = len(lgroups) == len(ugroups) and all(
                kl == ku and Counter(al) == Counter(au)
                for (kl, al), (ku, au) in zip(lgroups, ugroups)
            )
            changed_groups = [
                (kl, al)
                for (kl, al), (ku, au) in zip(lgroups, ugroups)
                if (kl, al) != (ku, au)
            ]
            if same_groups and all(
                key[1] == "pick" and len(items) == 2 for key, items in changed_groups
            ):
                order_detail = "within_same_side_pick_pairs"
            elif same_groups:
                order_detail = "within_other_same_side_blocks"
            else:
                order_detail = "across_blocks"
            stats[order_detail] += 1
        if not rawmatch:
            stats["raw_draft_different"] += 1
            action_rows.append(
                (
                    k,
                    "shape_or_values" if nl != nu else "source_fields_or_unnamed_rows",
                    token(la),
                    token(ua),
                )
            )
        stats["named_sequence_different"] += int(nl != nu)
        stats["complete_different"] += int(
            (g["bp_status"] == "count_complete") != r["complete"]
        )
        local_line = [(side(c), h, p or "", pos or "") for c, h, p, pos in lineups[k]]
        remote_line = [tuple(v) for v in up[k]["players"]]
        lmatch = Counter(local_line) == Counter(remote_line)
        if not lmatch:
            stats["lineup_different"] += 1
            differs("game", k, "lineup_players", local_line, remote_line)
        rev = None
        if k in review_ids:
            rev = (
                "same_named_multiset"
                if Counter(named(reviewed[k])) == Counter(nu)
                else "different_named_multiset"
            )
            stats["review_" + rev] += 1
        game_rows.append(
            (
                k,
                lid,
                g["match_id"],
                "shared",
                g["bp_status"],
                r["complete"],
                *local,
                *remote,
                teams,
                ws,
                uw,
                len(la),
                len(ua),
                "identical" if rawmatch else "different",
                seq,
                "identical" if lmatch else "different",
                rev,
                order_detail,
                wt,
                uteam,
            )
        )

    def positions(k, camp, act, hid):
        return [
            a["n"]
            for a in ug.get(k, {}).get("draft", [])
            if a["camp"] == camp and a["action"] == act and str(a["hid"]) == hid
        ]

    for k, items in sorted(checks.items()):
        for camp, act, hid, lo, hi in items:
            pos = positions(k, camp, act, hid)
            outcome = (
                "no_upstream_game"
                if k not in ug
                else "identity_unresolved"
                if not hid
                else "missing_action"
                if not pos
                else "ambiguous"
                if len(pos) > 1
                else "within_window"
                if lo <= pos[0] <= hi
                else "different_position"
            )
            order_rows.append(
                (
                    k,
                    "window",
                    camp,
                    act,
                    hid,
                    lo,
                    hi,
                    token(pos),
                    None,
                    None,
                    None,
                    None,
                    outcome,
                )
            )
    for k, items in sorted(prec.items()):
        for ca, aa, ha, cb, ab, hb in items:
            p, q = positions(k, ca, aa, ha), positions(k, cb, ab, hb)
            outcome = (
                "no_upstream_game"
                if k not in ug
                else "missing_action"
                if not p or not q
                else "ambiguous"
                if len(p) != 1 or len(q) != 1
                else "agrees"
                if p[0] < q[0]
                else "reversed"
            )
            order_rows.append(
                (
                    k,
                    "precedence",
                    ca,
                    aa,
                    ha,
                    None,
                    None,
                    token(p),
                    cb,
                    ab,
                    hb,
                    token(q),
                    outcome,
                )
            )
    arc.close()
    csvfile(dest, "game_comparison", hdr, game_rows)
    csvfile(
        dest,
        "only_one_side",
        ["level", "id", "league_id", "match_id", "presence"],
        only,
    )
    csvfile(
        dest,
        "field_differences",
        ["level", "id", "field", "local_json", "upstream_json"],
        field,
    )
    csvfile(
        dest,
        "draft_differences",
        ["game_id", "difference", "local_draft", "upstream_draft"],
        action_rows,
    )
    csvfile(
        dest,
        "verified_order_comparison",
        [
            "game_id",
            "kind",
            "camp",
            "action",
            "hero_id",
            "verified_from",
            "verified_to",
            "upstream_positions",
            "later_camp",
            "later_action",
            "later_hero_id",
            "later_upstream_positions",
            "outcome",
        ],
        order_rows,
    )
    upstream_heroes = {
        str(r["hero_id"]): r["hero"]
        for r in json.loads((data / "heroes.json").read_text())
    }
    local_heroes = defaultdict(set)
    for actions in acts.values():
        for _, _, hid, name, _ in actions:
            if hid and name:
                local_heroes[hid].add(name)
    hero_names = [
        (h, token(sorted(local_heroes.get(h, set()))), upstream_heroes.get(h))
        for h in sorted(local_heroes.keys() | upstream_heroes.keys())
        if local_heroes.get(h, set()) != {upstream_heroes.get(h)}
    ]
    csvfile(
        dest,
        "hero_names",
        ["hero_id", "local_observed_names", "upstream_name"],
        hero_names,
    )
    team_counts = defaultdict(Counter)
    team_leagues = defaultdict(set)
    for g in loc_g.values():
        for camp, label in [(1, "blue"), (2, "red")]:
            name = g[label + "_team_name"]
            if name:
                team_leagues[name].add(loc_m[g["match_id"]]["league_id"])
                tally = team_counts[name]
                tally["games"] += 1
                tally["wins"] += int(g["win_camp"] == camp)
                tally["unknown"] += int(g["win_camp"] not in (1, 2))
    ute = index(json.loads((data / "stats/team-stats.json").read_text()), "team")
    teamdiff = []
    for name in sorted(team_counts.keys() | ute.keys()):
        l = team_counts.get(name, {})
        u = ute.get(name, {})
        metrics = ("games", "wins", "losses", "win_rate", "leagues")
        current = {}
        if l:
            decided = l["games"] - l["unknown"]
            current.update(
                games=l["games"],
                wins=l["wins"],
                losses=decided - l["wins"],
                win_rate=rounded(l["wins"] / decided * 100) if decided else None,
                leagues=len(team_leagues[name]),
            )
        if any(current.get(metric) != u.get(metric) for metric in metrics) or l.get(
            "unknown", 0
        ):
            teamdiff.append(
                (
                    name,
                    *(
                        value
                        for metric in metrics
                        for value in (current.get(metric), u.get(metric))
                    ),
                    l.get("unknown"),
                )
            )
    csvfile(
        dest,
        "team_statistics",
        ["team"]
        + [
            prefix + "_" + metric
            for metric in metrics
            for prefix in ("local", "upstream")
        ]
        + ["local_unknown_winner"],
        teamdiff,
    )
    csvfile(
        dest,
        "field_coverage",
        ["topic", "local", "upstream", "comparison_basis"],
        [
            (
                "赛事／系列赛／小局",
                "leagues、matches、games",
                "leagues.json、matches.csv、battles.jsonl",
                "ID，日期、轮次、队名、比分等同义字段",
            ),
            (
                "BP",
                "原始数组位置、零值、核验证据",
                "具名 BP 及连续编号",
                "原序列含原英雄 ID、名称、位置；具名序列再比较阵营、类型、ID及顺序",
            ),
            (
                "选手与英雄",
                "lineups；接口英雄 ID、选手名、分路",
                "players.jsonl；无选手和英雄 ID",
                "按阵营、英雄名、选手名和分路比较多重集合",
            ),
            (
                "赛后统计",
                "腾讯原始小局 camp1/camp2",
                "各局 stats.blue/red",
                "按数字阵营逐项核实击杀、死亡、助攻、经济和推塔",
            ),
            ("时长", "毫秒", "整数秒", "按上游规则四舍五入至秒，0 或缺失按空值"),
            (
                "英雄字典与统计",
                "接口 BP 中实见的英雄名、原口径完整常规局",
                "heroes.json，stats/hero-stats-*",
                "字典按英雄 ID；三种统计范围按英雄名比较选、禁及胜场和分母",
            ),
            (
                "队伍统计",
                "当局队名和阵营；胜方未知独立",
                "stats/team-stats.json",
                "按队名合并全量出场和胜场",
            ),
            (
                "本地专有",
                "巅峰对决、版本证据、英雄改动、原始响应、录像核验及顺序区间",
                "",
                "上游没有对应表",
            ),
            (
                "上游导出特有",
                "场馆从归档赛程提取，蓝红胜场和累计时长按当局重新统计",
                "场馆、英雄主位置/禁位份额、按年按赛事首抢及平均时长",
                "场馆与 matches.csv 对照；英雄派生统计及全库、年度、赛事阵营统计另列 CSV",
            ),
        ],
    )
    stat_field_rows = derived_stats(db, data, dest, loc_g, loc_m, loc_l, acts)
    if any(len(row) != len(hdr) for row in game_rows):
        raise ValueError("小局对照列未对齐")
    grid = Counter()
    for row in game_rows:
        gid, league_id = row[:2]
        u = ug.get(gid)
        upstream_status = (
            "absent"
            if u is None
            else "complete"
            if u["complete"]
            else "partial"
            if u["draft"]
            else "empty"
        )
        local_status = row[4] or "absent"
        grid["all", local_status, upstream_status] += 1
        grid[league_id, local_status, upstream_status] += 1
    csvfile(
        dest,
        "bp_status_comparison",
        ["league_id_or_all", "local_bp_status", "upstream_bp_status", "games"],
        [(*keys, count) for keys, count in sorted(grid.items())],
    )
    result = dict(stats)
    for key in [
        "teams_identical",
        "teams_reversed",
        "teams_other",
        "winner_camp_diff",
        "winner_team_diff",
        "raw_draft_different",
        "named_sequence_different",
        "lineup_different",
        "complete_different",
        "winner_team_unknown",
        "winner_team_conflict",
        "within_same_side_pick_pairs",
        "within_other_same_side_blocks",
        "across_blocks",
    ]:
        result.setdefault(key, 0)
    result.update(
        derived_stat_differences=stat_field_rows,
        order_only=sum(row[16] == "order_only" for row in game_rows),
        different_named_actions=sum(
            row[16] == "different_actions" for row in game_rows
        ),
        coverage=coverage,
        local_complete=sum(g["bp_status"] == "count_complete" for g in loc_g.values()),
        upstream_complete=sum(g["complete"] for g in ug.values()),
        hero_stat_rows=scoped_stats(db, data, dest),
        team_stat_rows=len(teamdiff),
        different_hero_names=len(hero_names),
        field_diff_counts=dict(Counter(r[2] for r in field)),
        verified_order_counts=dict(Counter(r[-1] for r in order_rows)),
        raw_actions_local=sum(map(len, acts.values())),
        raw_actions_upstream=sum(len(r["draft"]) for r in ug.values()),
    )
    return result


def derived_stats(db, data, dest, games, matches, leagues, actions):
    """沿用上游一位小数的展示口径，按各版本自身的完整局计算汇总指标。"""

    sides = defaultdict(Counter)
    heroes = defaultdict(Counter)
    for gid, g in games.items():
        if g["bp_status"] != "count_complete":
            continue
        lid = matches[g["match_id"]]["league_id"]
        first = next((camp for camp, act, *_ in actions[gid] if act == "pick"), None)
        for scope, key in [
            ("all", "all"),
            ("year", str(leagues[lid]["year"])),
            ("league", lid),
        ]:
            s = sides[scope, key]
            s["games"] += 1
            s["ban_slots"] += g["ban_count"]
            s["pick_slots"] += g["pick_count"]
            if g["win_camp"] in (1, 2):
                s["blue_wins" if g["win_camp"] == 1 else "red_wins"] += 1
            if first:
                s["first", first] += 1
                s["first_win", first] += int(g["win_camp"] == first)
            if g["duration_ms"]:
                s["duration"] += (g["duration_ms"] + 500) // 1000
                s["timed"] += 1
            for camp, act, hid, name, pos in actions[gid]:
                hero = heroes[scope, key, name]
                hero[act] += 1
                if act == "pick":
                    if g["win_camp"] in (1, 2):
                        hero["wins" if camp == g["win_camp"] else "losses"] += 1
                    if pos is not None:
                        hero["pos", pos] += 1

    diffs = []

    def diff(scope, key, subject, metric, local, up):
        if local != up:
            diffs.append((scope, key, subject, metric, local, up))

    summary = json.loads((data / "stats/summary.json").read_text())
    for scope, suffix in [("all", "all"), ("year", "by-year"), ("league", "by-league")]:
        u = json.loads((data / f"stats/hero-stats-{suffix}.json").read_text())
        side_key = {
            "all": "side_stats_all",
            "year": "side_stats_by_year",
            "league": "side_stats_by_league",
        }[scope]
        up_sides = {"all": summary[side_key]} if scope == "all" else summary[side_key]
        keys = {k for sc, k in sides if sc == scope} | set(up_sides) | set(u)
        for k in sorted(keys):
            s = sides[scope, k]
            us = up_sides.get(k, {})
            fp = 1 if s["first", 1] >= s["first", 2] else 2
            n = s["games"]
            ls = (
                {}
                if n == 0
                else {
                    "games": n,
                    "blue_wins": s["blue_wins"],
                    "red_wins": s["red_wins"],
                    "blue_win_rate": rounded(s["blue_wins"] / n * 100),
                    "first_pick_side": "blue" if fp == 1 else "red",
                    "first_pick_win_rate": rounded(
                        s["first_win", fp] / max(1, s["first", fp]) * 100
                    ),
                    "avg_duration_min": rounded(s["duration"] / s["timed"] / 60)
                    if s["timed"]
                    else None,
                }
            )
            for metric in sorted(ls.keys() | us.keys()):
                diff(scope, k, "all_teams", metric, ls.get(metric), us.get(metric))
            hu = u.get(k, {})
            for metric in ("ban_slots", "pick_slots"):
                diff(
                    scope,
                    k,
                    "all_heroes",
                    metric,
                    s[metric] if n else None,
                    hu.get(metric),
                )
            official = {h["hero"]: h for h in hu.get("heroes", [])}
            names = {h for sc, ky, h in heroes if sc == scope and ky == k} | set(
                official
            )
            for name in sorted(names):
                h = heroes.get((scope, k, name))
                other = official.get(name, {})
                values = {}
                if h:
                    ps = {pos[1]: v for pos, v in h.items() if isinstance(pos, tuple)}
                    values = {
                        "picks": h["pick"],
                        "bans": h["ban"],
                        "wins": h["wins"],
                        "losses": h["losses"],
                        "win_rate": rounded(h["wins"] / (h["wins"] + h["losses"]) * 100)
                        if h["wins"] + h["losses"]
                        else None,
                        "pick_rate": rounded(h["pick"] / n * 100),
                        "ban_rate": rounded(h["ban"] / n * 100),
                        "ban_share_of_slots": rounded(h["ban"] / s["ban_slots"] * 100)
                        if s["ban_slots"]
                        else None,
                        "presence": rounded((h["pick"] + h["ban"]) / n * 100),
                        "main_pos": min(ps, key=lambda pos: (-ps[pos], pos))
                        if ps
                        else None,
                    }
                for metric in sorted((values.keys() | other.keys()) - {"hero"}):
                    diff(scope, k, name, metric, values.get(metric), other.get(metric))
    csvfile(
        dest,
        "derived_statistics",
        ["scope", "scope_key", "subject", "field", "local_value", "upstream_value"],
        diffs,
    )
    return len(diffs)
