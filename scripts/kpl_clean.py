"""从固定 KPL 发布版生成精简 SQLite、CSV 和离线检索文档。"""

import argparse
import csv
import hashlib
import json
import sqlite3
import tempfile
from collections import Counter
from pathlib import Path

import kpl_clean_bp
import kpl_clean_heroes

GAME_SQL = """
CREATE TABLE games (
    game_id TEXT PRIMARY KEY, match_id TEXT NOT NULL, league_id TEXT NOT NULL,
    league_name TEXT NOT NULL, stage TEXT, series_start TEXT, bo INTEGER,
    game_number INTEGER, blue_team_id TEXT, blue_team TEXT, red_team_id TEXT, red_team TEXT,
    win_camp INTEGER, duration_ms INTEGER, is_peak_showdown INTEGER,
    bp_status TEXT NOT NULL, bp_coverage TEXT NOT NULL, issue_flags TEXT,
    game_url TEXT NOT NULL, schedule_url TEXT NOT NULL, peak_evidence_url TEXT
);
INSERT INTO games
SELECT g.game_id,m.match_id,l.league_id,l.league_name,nullif(trim(m.stage_name),''),
       m.start_time,m.bo,g.game_number,nullif(trim(g.blue_team_id),''),
       nullif(trim(g.blue_team_name),''),nullif(trim(g.red_team_id),''),
       nullif(trim(g.red_team_name),''),g.win_camp,g.duration_ms,g.is_peak_showdown,
       g.bp_status,
       CASE WHEN g.is_peak_showdown=1 THEN 'blind_pick'
            WHEN e.game_id IS NOT NULL THEN 'video_from_empty'
            WHEN p.game_id IS NOT NULL THEN 'partial_reviewed'
            WHEN g.bp_status='missing' THEN 'lineup_only' ELSE g.bp_status END,
       (SELECT group_concat(flag,',') FROM (
           SELECT DISTINCT i.issue AS flag FROM src.match_data_issues i
           WHERE i.match_id=m.match_id AND (i.game_id IS NULL OR i.game_id=g.game_id)
           ORDER BY i.issue)),
       g.source_url,m.source_url,nullif(trim(g.peak_evidence_url),'')
FROM src.games g JOIN src.matches m USING(match_id) JOIN src.leagues l USING(league_id)
LEFT JOIN src.game_reviews e USING(game_id) LEFT JOIN src.partial_game_reviews p USING(game_id)
ORDER BY g.game_id;

CREATE TABLE lineups (
    game_id TEXT NOT NULL REFERENCES games, camp INTEGER NOT NULL, hero_id TEXT NOT NULL,
    hero_name TEXT NOT NULL, player_name TEXT, position_name TEXT,
    PRIMARY KEY(game_id,camp,hero_id)
) WITHOUT ROWID;
INSERT INTO lineups
SELECT game_id,camp,hero_id,trim(hero_name),nullif(trim(player_name),''),
       nullif(nullif(trim(position_name),''),'未知') FROM src.lineups;

CREATE INDEX games_by_series ON games(match_id,game_number);
CREATE INDEX lineup_hero ON lineups(hero_id,game_id);
"""


def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def context(g):
    def team(side):
        return g[side + "_team"] or g[side + "_team_id"] or "队伍未知"

    return " ".join(
        str(x)
        for x in [
            (g["series_start"] or "")[:10],
            g["league_name"],
            g["stage"],
            f"第{g['game_number']}局" if g["game_number"] is not None else None,
            f"蓝方{team('blue')}，红方{team('red')}",
        ]
        if x
    )


CAMP = {1: "蓝方", 2: "红方"}
ACTION = {"pick": "选", "ban": "禁"}


def action_label(row):
    return (
        CAMP[row["camp"]] + ACTION[row["action"]] + (row["hero_name"] or "（英雄未知）")
    )


def game_document(g, kind, lines, sources, extra=None):
    meta = {
        k: g[k]
        for k in (
            "game_id",
            "match_id",
            "league_id",
            "league_name",
            "stage",
            "series_start",
            "game_number",
            "blue_team_id",
            "red_team_id",
            "blue_team",
            "red_team",
            "bp_coverage",
            "is_peak_showdown",
            "issue_flags",
        )
        if g[k] is not None
    }
    meta.update(usage="retrospective", **(extra or {}))
    return {
        "doc_id": f"game:{g['game_id']}:{kind}",
        "kind": kind,
        "text": "\n".join([context(g), *lines]),
        "metadata": meta,
        "sources": list(dict.fromkeys(s for s in sources if s)),
    }


def game_documents(db):
    for g in db.execute("SELECT * FROM games ORDER BY game_id"):
        gid = g["game_id"]
        lineup = list(
            db.execute(
                "SELECT * FROM lineups WHERE game_id=? ORDER BY camp,hero_id", (gid,)
            )
        )
        lines = []
        if g["bp_coverage"] == "lineup_only":
            lines.append("接口 BP 为空，仅有最终阵容。")
        if g["is_peak_showdown"] == 1:
            lines.append("巅峰对决，双方盲选，允许镜像英雄。")
        for camp in (1, 2):
            selected = []
            for row in lineup:
                if row["camp"] == camp:
                    details = "、".join(
                        x for x in (row["player_name"], row["position_name"]) if x
                    )
                    selected.append(
                        row["hero_name"] + ("（" + details + "）" if details else "")
                    )
            lines.append(CAMP[camp] + "最终阵容：" + "，".join(selected) + "。")
        if g["win_camp"] in CAMP:
            lines.append(CAMP[g["win_camp"]] + "获胜。")
        if g["duration_ms"] is not None:
            mins, secs = divmod(g["duration_ms"] // 1000, 60)
            lines.append(f"对局时长 {mins} 分 {secs} 秒。")
        main_sources = [g["game_url"], g["schedule_url"]]
        yield game_document(
            g,
            "result",
            lines,
            [*main_sources, g["peak_evidence_url"]],
            {"hero_ids": sorted({r["hero_id"] for r in lineup})},
        )
        if g["bp_coverage"] in ("lineup_only", "blind_pick"):
            continue
        actions = list(
            db.execute(
                "SELECT * FROM bp_actions WHERE game_id=? ORDER BY source_order IS NULL,source_order,verified_order_from,action_id",
                (gid,),
            )
        )
        notes = list(
            db.execute(
                "SELECT * FROM bp_notes WHERE game_id=? ORDER BY note_id", (gid,)
            )
        )
        if not actions and not notes:
            continue
        evidence = list(
            db.execute(
                "SELECT * FROM bp_evidence WHERE game_id=? ORDER BY evidence_id", (gid,)
            )
        )
        sources = list(main_sources)
        for ev in evidence:
            sources.extend(
                ev[k]
                for k in (
                    "video_url",
                    "final_video_url",
                    "lineup_url",
                    "report_url",
                    "support_url",
                )
                if ev[k]
            )
        by_evidence = {row["evidence_id"]: row for row in evidence}
        lines = []
        from_api = [
            f"{r['source_order']} {action_label(r)}"
            for r in actions
            if r["source_order"] is not None and r["origin"] != "identified_placeholder"
        ]
        if from_api:
            lines.append(
                "腾讯接口数组位置（实际锁定顺序仅在有录像证据时确认）："
                + "；".join(from_api)
                + "。"
            )
        turns = {}
        for r in actions:
            if r["verified_order_from"] is not None:
                label = action_label(r)
                ev = by_evidence[r["evidence_id"]]
                support = []
                if ev["report_type"] == "official_match_report":
                    support.append("官方战报")
                elif ev["report_type"] == "media_match_report":
                    support.append("媒体战报")
                if ev["lineup_url"]:
                    support.append("腾讯最终阵容")
                if support:
                    label += "（另见" + "、".join(support) + "）"
                turns.setdefault(
                    (r["verified_order_from"], r["verified_order_to"]), []
                ).append(label)
        for (lo, hi), labels in sorted(turns.items()):
            desc = (
                f"录像第{lo}手"
                if lo == hi
                else f"录像第{lo}–{hi}手区间（内部先后未知）"
            )
            lines.append(desc + "：" + "、".join(sorted(labels)) + "。")
        for n in notes:
            finding = {
                "empty_ban_slot": "有空 Ban 位",
                "ban_rights_revoked": "失去 Ban 资格",
            }[n["finding"]]
            why = ("，" + n["reason"]) if n["reason"] else ""
            lines.append(
                f"{CAMP[n['camp']]}{finding}，涉及 {n['affected_slots']} 个禁用位{why}。"
            )
        labels = {r["action_id"]: action_label(r) for r in actions}
        for pair in db.execute(
            "SELECT * FROM bp_precedence WHERE game_id=? ORDER BY earlier_action_id,later_action_id",
            (gid,),
        ):
            lines.append(
                "录像确认先后："
                + labels[pair["earlier_action_id"]]
                + "先于"
                + labels[pair["later_action_id"]]
                + "。"
            )
        yield game_document(
            g,
            "bp",
            lines,
            sources,
            {
                "hero_ids": sorted({r["hero_id"] for r in actions if r["hero_id"]}),
                "evidence_ids": [r["evidence_id"] for r in evidence],
            },
        )


def write_outputs(db, stage):
    csv_dir = stage / "csv"
    csv_dir.mkdir()
    counts = {}
    for (name,) in db.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ):
        if not name.isidentifier():
            raise ValueError(name)
        keys = sorted(
            (r[5], r[1]) for r in db.execute(f'PRAGMA table_info("{name}")') if r[5]
        )
        sort = ",".join('"' + col + '"' for _, col in keys) if keys else "rowid"
        rows = db.execute(f'SELECT * FROM "{name}" ORDER BY ' + sort)
        with (csv_dir / (name + ".csv")).open("w", encoding="utf-8", newline="") as f:
            out = csv.writer(f)
            out.writerow(c[0] for c in rows.description)
            out.writerows(rows)
        counts[name] = db.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0]
    seen = set()
    kinds = Counter()
    with (stage / "documents.jsonl").open("w", encoding="utf-8") as f:
        for documents in (game_documents(db), kpl_clean_heroes.documents(db)):
            for doc in documents:
                if (
                    doc["doc_id"] in seen
                    or not doc["text"].strip()
                    or not doc["sources"]
                ):
                    raise ValueError(doc["doc_id"])
                seen.add(doc["doc_id"])
                kinds[doc["kind"]] += 1
                f.write(
                    json.dumps(doc, ensure_ascii=False, separators=(",", ":")) + "\n"
                )
    return counts, kinds


def build(release, output):
    release = release.resolve(strict=True)
    source = release / "kpl.sqlite3"
    manifest = json.loads((release / "manifest.json").read_text())
    source_hash = sha(source)
    if source_hash != manifest["output_sha256"]["kpl.sqlite3"]:
        raise ValueError("输入数据库摘要与发布清单不符")
    if output.exists():
        raise FileExistsError(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        stage = Path(tmp) / "clean"
        stage.mkdir()
        db = sqlite3.connect(stage / "kpl-clean.sqlite3", uri=True)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("ATTACH DATABASE ? AS src", (source.as_uri() + "?mode=ro",))
            db.executescript(GAME_SQL)
            kpl_clean_bp.prepare(db)
            kpl_clean_heroes.prepare(db)
            db.commit()
            db.execute("VACUUM main")
            if (
                db.execute("PRAGMA main.integrity_check").fetchone()[0] != "ok"
                or db.execute("PRAGMA main.foreign_key_check").fetchone()
            ):
                raise ValueError("SQLite 完整性校验失败")
            counts, kinds = write_outputs(db, stage)
            for table in ("games", "lineups"):
                if counts[table] != manifest["csv_rows"][table]:
                    raise ValueError(table + " 行数与来源不符")
            if kinds["result"] != counts["games"]:
                raise ValueError("阵容结果文档不齐")
        finally:
            db.close()
        info = {
            "schema_version": 2,
            "source_snapshot": manifest["snapshot"],
            "source_db_sha256": source_hash,
            "tables": counts,
            "documents": kinds,
            "output_sha256": {
                str(f.relative_to(stage)): sha(f)
                for f in sorted(stage.rglob("*"))
                if f.is_file()
            },
        }
        (stage / "manifest.json").write_text(
            json.dumps(info, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        stage.rename(output)
    return info


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    info = build(args.release, args.output)
    print(json.dumps({k: info[k] for k in ("tables", "documents")}, ensure_ascii=False))
