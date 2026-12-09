"""把腾讯快照和录像核验表合成发布版，并与上游固定提交对照。"""

import argparse
import csv
import hashlib
import json
import shutil
import sqlite3
import subprocess
import tempfile
from pathlib import Path

from kpl_compare import compare


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1048576), b""):
            h.update(chunk)
    return h.hexdigest()


def readonly(path):
    return sqlite3.connect(path.resolve(strict=True).as_uri() + "?mode=ro", uri=True)


def export(db, name, directory):
    if not name.isidentifier():
        raise ValueError(name)
    path = directory / (name + ".csv")
    rows = db.execute(f'SELECT * FROM "{name}"')
    columns = [c[0] for c in rows.description]
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(columns)
        writer.writerows(rows)
    with path.open(encoding="utf-8", newline="") as f:
        reader = csv.reader(f)
        if next(reader) != columns:
            raise ValueError(name)
        count = sum(1 for _ in reader)
    if count != db.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0]:
        raise ValueError(f"{name} CSV 行数不符")
    return count


def merge(db, review_path):
    with readonly(review_path) as review:
        tables = review.execute(
            "SELECT name,sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY rowid"
        ).fetchall()
        for name, ddl in tables:
            if not name.isidentifier():
                raise ValueError(name)
            db.execute(ddl)
            cur = review.execute(f'SELECT * FROM "{name}"')
            db.executemany(
                f'INSERT INTO "{name}" VALUES ('
                + ",".join("?" for _ in cur.description)
                + ")",
                cur,
            )
        return [name for name, _ in tables]


ANALYSIS_VIEW = """
CREATE VIEW analysis_bp_actions AS
SELECT a.game_id, a.camp, a.action, coalesce(v.hero_id,a.hero_id) AS hero_id,
       coalesce(v.hero_name,a.hero_name) AS hero_name, a.source_order,
       coalesce(v.order_from,w.order_from) AS verified_order_from,
       coalesce(v.order_to,w.order_to) AS verified_order_to,
       CASE WHEN v.finding='identified_placeholder' THEN 'identified_placeholder'
            WHEN w.source_order IS NOT NULL THEN 'api_verified_window' ELSE 'api' END AS origin
FROM bp_actions a
LEFT JOIN partial_bp_annotations v ON a.game_id=v.game_id AND a.source_order=v.source_order
LEFT JOIN verified_pick_windows w ON a.game_id=w.game_id AND a.source_order=w.source_order
WHERE v.finding IS NULL OR v.finding='identified_placeholder'
UNION ALL
SELECT game_id,camp,action,hero_id,hero_name,NULL,order_from,order_to,'video_missing'
FROM partial_bp_annotations WHERE finding='missing_action'
UNION ALL
SELECT game_id,camp,action,hero_id,hero_name,NULL,order_from,order_to,'video_empty_array'
FROM bp_annotations
"""


def build(snapshot, reviews, archive, upstream, output):
    manifest = json.loads((snapshot / "manifest.json").read_text())
    commit = subprocess.check_output(
        ["git", "-C", str(upstream), "rev-parse", "HEAD"], text=True
    ).strip()
    subprocess.run(
        ["git", "-C", str(upstream), "diff", "--quiet", "HEAD", "--", "data"],
        check=True,
    )
    if output.exists():
        raise FileExistsError(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temporary:
        release = Path(temporary) / "release"
        csvdir, diffdir = release / "csv", release / "comparison"
        csvdir.mkdir(parents=True)
        diffdir.mkdir()
        path = release / "kpl.sqlite3"
        db = sqlite3.connect(path)
        with readonly(snapshot / "dataset.sqlite3") as original:
            original.backup(db)
        added = []
        inputs = {}
        for review_path in sorted(reviews.glob("*/*.sqlite3")):
            added.extend(merge(db, review_path))
            inputs[str(review_path.relative_to(reviews))] = digest(review_path)
        required = {
            "bp_result_checks",
            "verified_pick_windows",
            "verified_precedence",
            "bp_annotations",
            "game_reviews",
        }
        if not required <= set(added):
            raise ValueError("缺少核验表 " + str(required - set(added)))
        db.execute(ANALYSIS_VIEW)
        db.commit()
        baselines = json.loads((reviews / "review_baselines.json").read_text())
        review_snapshots = set()
        for tab, col in [
            ("game_reviews", "snapshot"),
            ("partial_game_reviews", "snapshot"),
            ("bp_order_reviews", "snapshot_id"),
        ]:
            review_snapshots.update(
                row[0] for row in db.execute(f'SELECT DISTINCT "{col}" FROM "{tab}"')
            )
        sql_digest = digest(snapshot / "dataset.sqlite3")
        if len(review_snapshots) != 1:
            raise ValueError("录像核验表引用了不同的接口快照")
        review_snapshot = review_snapshots.pop()
        if baselines.get(review_snapshot) != {
            "archive_revision": manifest["archive_revision"],
            "dataset_sha256": sql_digest,
        }:
            raise ValueError("录像核验依据与快照数据库或原始归档序号不一致")
        if (
            db.execute("PRAGMA integrity_check").fetchone() != ("ok",)
            or db.execute("PRAGMA foreign_key_check").fetchall()
        ):
            raise ValueError("发布库校验失败")
        counts = {
            name: export(db, name, csvdir)
            for name in list(manifest["row_counts"]) + added + ["analysis_bp_actions"]
        }
        for name, n in manifest["row_counts"].items():
            if counts[name] != n:
                raise ValueError(name + " 输入快照行数不符")
        summary = compare(db, archive, manifest["archive_revision"], upstream, diffdir)
        checks = dict(
            db.execute(
                "SELECT DISTINCT report_url,report_response_sha256 FROM bp_result_checks WHERE report_type='official_match_report'"
            )
        )
        archived = {}
        for receipts in sorted(reviews.glob("*/official_reports/receipts.json")):
            for receipt in json.loads(receipts.read_text()):
                path_part = Path(receipt["path"])
                if path_part.name != receipt["path"]:
                    raise ValueError(path_part)
                source = receipts.parent / path_part
                if digest(source) != receipt["sha256"]:
                    raise ValueError(source)
                archived[receipt["url"]] = receipt["sha256"]
            shutil.copytree(
                receipts.parent,
                release / "evidence" / receipts.parent.parent.name / "official_reports",
            )
        if checks != archived:
            raise ValueError("官方战报与双核对记录不一致")
        db.close()
        shutil.copyfile(snapshot / "coverage.md", release / "coverage.md")
        metadata = {
            "snapshot": review_snapshot,
            "archive_revision": manifest["archive_revision"],
            "snapshot_last_observation_utc": manifest["last_observation_utc"],
            "base_db_sha256": sql_digest,
            "verification_db_sha256": inputs,
            "csv_rows": counts,
            "comparison": summary,
            "upstream_commit": commit,
            "upstream_url": "https://github.com/Fire-Phoenixs/kpl-bp-dataset",
            "upstream_generated_at": json.loads(
                (upstream / "data/stats/summary.json").read_text()
            )["generated_at"],
            "upstream_file_sha256": {
                str(p.relative_to(upstream)): digest(p)
                for p in sorted((upstream / "data").rglob("*"))
                if p.is_file()
            },
            "output_sha256": {
                str(p.relative_to(release)): digest(p)
                for p in sorted(release.rglob("*"))
                if p.is_file()
            },
        }
        (release / "README.md").write_text(report(metadata))
        metadata["output_sha256"]["README.md"] = digest(release / "README.md")
        (release / "manifest.json").write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2) + "\n"
        )
        print(json.dumps(summary, ensure_ascii=False))
        release.rename(output)


def report(m):
    s = m["comparison"]
    c = m["csv_rows"]
    link = m["upstream_url"] + "/tree/" + m["upstream_commit"]
    info = f"""# KPL 数据集发布版

打开 [kpl.sqlite3](kpl.sqlite3) 可按表浏览。[analysis_bp_actions](csv/analysis_bp_actions.csv) 每行代表一个接口动作或录像核实的动作。共有 {c["games"]:,} 局、{c["matches"]:,} 场系列赛、{c["leagues"]} 项赛事。公告内的 {c["hero_changes"]:,} 条英雄改动见 [hero_changes](csv/hero_changes.csv)，含发布时间、生效窗口及版本的去重视图见 [hero_change_history](csv/hero_change_history.csv)。[逐赛事覆盖报告](coverage.md) 列出接口枚举、小局详情、BP 与版本的覆盖。空白表示对应来源没有给出该值。

`bp_actions` 保留腾讯数组原位。分析视图用 `source_order` 标识接口行，只在录像能够定位时填 `verified_order_from/to`。双选共享区间，空 Ban 和取消资格查 `partial_bp_annotations`。局内英雄身份未知的实有禁用保留空英雄。26 局的跨队先后见 `verified_precedence`。巅峰对决需关联 `games.bp_status`，盲选阵容见 `lineups`。覆盖率与传统禁选率仍使用主库原定义。

[双核对表](csv/bp_result_checks.csv) 可筛选 `subject='annotation'` 且英雄非空，得到 18 个具名补注。两次核对分别使用轮次画面和最终禁选结果。`final_lineup_api_url` 佐证 Pick，`official_match_report` 为腾讯官方快讯，`media_match_report` 为媒体。另有 10 局空数组比赛的两处最终画面，见 `game_reviews`。仍未确认身份的 Ban 见 `bp_annotations.identity_status`。

## 与 Fire-Phoenixs 的差异

本地腾讯快照为 `{m["snapshot"]}`，上游生成时间为 {m["upstream_generated_at"]}。采用双方全量唯一 ID，主比较以腾讯原始层为基准。录像标注另列，便于判断双方同时缺少的动作。[上游固定提交]({link})

| 项目 | 本地 | 上游 | 共同 | 仅本地 | 仅上游 |
| --- | ---: | ---: | ---: | ---: | ---: |
"""
    for k, label in [("league", "赛事"), ("match", "系列赛"), ("game", "小局")]:
        row = s["coverage"][k]
        info += f"| {label} | {row['local']:,} | {row['upstream']:,} | {row['shared']:,} | {row['local_only']:,} | {row['upstream_only']:,} |\n"
    sample_note = ""
    if (
        m["snapshot"] == "r11582-29c794b26f91"
        and m["upstream_commit"] == "afc9ac64d38ef46125eea9866896de202fc44c8e"
    ):
        sample_note = """
**收录范围与阵营。** 仅本地收录的 85 局全部来自 2026 年 KPL 年度总决赛，涉及 14 场系列赛。其中 79 局常规 BP 数量完整，6 局为巅峰对决。共有小局的局号、胜方阵营、时长（取整秒）及游戏内双方的击杀、死亡、助攻、经济和推塔均相符。上游导出脚本把系列赛的 team1 和 team2 固定写入蓝红队名字段。双方换边后，按这个字段归属选手、BP 或胜场会归错队。[上游阵营映射代码](https://github.com/Fire-Phoenixs/kpl-bp-dataset/blob/afc9ac64d38ef46125eea9866896de202fc44c8e/scripts/build-kpl-db.mjs#L111-L132)

唯一具名动作归属不同的是 2025 挑战者杯 KSG 对青训破军第七局（`736117264_17_1766136093`）。双方最终阵容均有沈梦溪。两份 BP 各录到八次选用，沈梦溪的单条记录在本地为蓝方、在上游为红方。复盘这局可直接查看双方最终阵容。上游以非空但数量未满统计的 64 局包含本地标记的 38 局常规不完整 BP 和 26 局巅峰对决。共有的巅峰对决中另有 58 局在上游归入空 BP。另有 26 局异常常规局的 28 对跨队先后经过录像核验，上游有 17 对一致、11 对反向。

**录像核对的证据。** 对 38 局不完整 BP 的 49 项补注和 10 项已有 Pick 轮次，对照了轮次画面及最终结果。18 个具名补注中，4 个有官方文字战报点名（大乔、李元芳、蒙犽、元歌），12 个有媒体战报，1 个有腾讯最终阵容佐证（牛魔），1 个只凭官方录像头像（夏洛特）。所有 4 个补注 Pick 也逐个对上了腾讯最终阵容。16 个动作能定位到单手，牛魔、蒙犽各自只能定位在同队两手内。[两次核对明细](csv/bp_result_checks.csv) · [三份官方战报的原始响应和来源](evidence/2026-12-08-partial-bp/official_reports/receipts.json)

**剩余缺口。** 常规局口径中有 1,202 局标为 missing。其中 10 局已从官方录像核实 182 次动作，仍有 16 次 Ban 的英雄身份未知。其余 1,192 局属于 2019 年。正式比赛的精确游戏版本在 11,226 局中均无直接证据。公告中出现的 KIC2023 比赛服名称保存在赛事版本证据表，目录中缺少可关联到该赛事的小局。
"""
    return (
        info
        + f"""
共有小局中，{s["teams_identical"]:,} 局的蓝红队 ID 相同，{s["teams_reversed"]:,} 局互换，{s["teams_other"]:,} 局无法按两队 ID 对齐。胜方阵营差异 {s["winner_camp_diff"]:,} 局。按当局阵营推算的胜队 ID 有 {s["winner_team_conflict"]:,} 局冲突，另有 {s["winner_team_unknown"]:,} 局缺少 ID。

共有小局的原始 BP 对照中，{s["raw_draft_different"]:,} 局有动作或字段差异。仅比较具名动作的阵营、Ban/Pick、英雄 ID 和顺序后，仍有 {s["named_sequence_different"]:,} 局不同。最终十人阵容按阵营、英雄名、选手名及分路组成的多重集合比较，{s["lineup_different"]:,} 局不同。共有小局的完整标记差异 {s["complete_different"]:,} 局。本地完整常规 BP 共 {s["local_complete"]:,} 局，上游标完整 {s["upstream_complete"]:,} 局。上游导出时过滤空英雄名并重新编号，完整标记按十选及八或十禁判断。

其中 {s["order_only"]:,} 局的具名动作和所属阵营相同，顺序有差异。{s["within_same_side_pick_pairs"]:,} 局仅在同一方连续两个 Pick 内换序，{s["within_other_same_side_blocks"]:,} 局仅在其他同方连续动作内换序，{s["across_blocks"]:,} 局跨越动作组。另有 {s["different_named_actions"]:,} 局的具名动作或阵营不同。这是双方序列的比较，录像确认的实际先后有单独证据。
{sample_note}
## 差异明细

- [逐局对照](comparison/game_comparison.csv) 含小局的收录状态、双方队伍、胜方、BP 差异分类及核验后的英雄集合比较。
- [字段差异](comparison/field_differences.csv) 列出共有记录的不同值，[单边记录](comparison/only_one_side.csv) 给出赛事、系列赛和小局 ID。[动作差异](comparison/draft_differences.csv) 列出争议局两方的完整原始序列，每步依次为阵营、动作、原英雄 ID、名称、位置。
- [录像手顺与上游](comparison/verified_order_comparison.csv) 检查单手、双选窗口及跨队先后。上游缺动作时显式标记。空位和处罚另见核验表。
- [英雄统计](comparison/hero_statistics.csv) 比较两份快照各自完整常规局里的选、禁和选用胜场数，按全库、年份、赛事给出不同项及对应分母。[队伍统计](comparison/team_statistics.csv) 比较出场数与胜场数。可比字段和取值口径见[字段覆盖](comparison/field_coverage.csv)。
- [BP 状态交叉表](comparison/bp_status_comparison.csv) 可按赛事查看常规、巅峰和未收录的分布。[派生统计差异](comparison/derived_statistics.csv) 含首抢、时长、选用胜率、禁选率和主要分路。
- [manifest.json](manifest.json) 保存输入哈希、输出行数、上游提交和校验摘要。原始响应可从项目既有归档按来源 URL 和归档序号回溯。

## 离线重建

在项目根目录执行以下命令。本次上游提交已保存在本地 Git bundle，可以完全离线重建。两个临时目录均使用新路径。已有对应提交的本地检出时可直接传入。

```sh
git clone data/raw/kpl/comparison/fire-phoenixs-{m["upstream_commit"][:7]}.bundle /tmp/kpl-upstream
python3 scripts/kpl_release.py --snapshot data/kpl/snapshots/{m["snapshot"]} --reviews data/kpl/verification --archive data/raw/kpl/responses.sqlite3 --upstream /tmp/kpl-upstream --output /tmp/kpl-release-rebuilt
```

上游统计使用的数据文件与哈希均列在清单中。[上游来源说明]({m["upstream_url"]}/blob/{m["upstream_commit"]}/NOTICE)

对照描述这两次快照。空 Ban 的动机、接口外未收录的对局总数、无依据的精确游戏版本保留为未知。
"""
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("snapshot", "reviews", "archive", "upstream", "output"):
        parser.add_argument("--" + key, required=True, type=Path)
    args = parser.parse_args()
    build(
        args.snapshot.resolve(), args.reviews, args.archive, args.upstream, args.output
    )
