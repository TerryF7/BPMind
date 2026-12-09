"""从腾讯发布快照生成英雄公告的精简表与检索文本。"""

def records(db, statement):
    cursor = db.execute(statement)
    columns = [field[0] for field in cursor.description]
    for row in cursor:
        yield dict(zip(columns, row))


def prepare(db):
    """调用者已将只读发布库挂载为 src，统一管理事务。"""
    db.execute("""
        CREATE TABLE hero_changes (
            doc_id TEXT PRIMARY KEY NOT NULL, announcement_id TEXT NOT NULL,
            hero_key TEXT NOT NULL, hero_id TEXT, hero_name TEXT NOT NULL,
            title TEXT NOT NULL, change_text TEXT NOT NULL, server TEXT NOT NULL,
            published_at TEXT, effective_date TEXT, effective_from TEXT,
            effective_until TEXT, game_version TEXT, parse_status TEXT NOT NULL,
            source_url TEXT NOT NULL,
            UNIQUE (announcement_id, hero_key)
        )
    """)
    db.execute("""
        INSERT INTO hero_changes
        SELECT 'hero-change/' || h.announcement_id || '/' || h.hero_key,
               h.announcement_id, h.hero_key, h.hero_id, h.hero_name,
               h.title, h.change_text, h.server, h.published_at,
               h.effective_date, h.effective_from, h.effective_until,
               h.game_version, a.parse_status, h.source_url
        FROM src.hero_change_history h
        JOIN src.announcements a ON a.announcement_id=h.announcement_id
        ORDER BY h.announcement_id, h.hero_key
    """)
    db.execute("CREATE INDEX changes_by_hero ON hero_changes(hero_name, published_at)")


def documents(db):
    """每名英雄在每篇主公告中输出一条记录，metadata 可直接筛选。"""
    for row in records(db, "SELECT * FROM hero_changes ORDER BY doc_id"):
        server = {"cn_live": "国服正式服", "unconfirmed": "服型未确认"}.get(
            row["server"], row["server"]
        )
        lines = [f"{row['hero_name']}｜{row['title']}", f"适用服务器：{server}"]
        for field, label in (
            ("published_at", "公告发布时间"),
            ("effective_date", "公告列明更新日期"),
            ("effective_from", "计划维护开始"),
            ("effective_until", "计划维护结束"),
            ("game_version", "公告游戏版本"),
        ):
            if row[field]:
                lines.append(f"{label}：{row[field]}")
        if not row["effective_date"] and not row["effective_from"]:
            lines.append("生效时间未确认。")
        lines.append(row["change_text"])
        metadata = {
            k: v
            for k, v in row.items()
            if k not in {"doc_id", "change_text", "source_url"}
        }
        yield {
            "doc_id": row["doc_id"],
            "kind": "hero_change",
            "text": "\n".join(lines),
            "metadata": metadata,
            "sources": [row["source_url"]],
        }
