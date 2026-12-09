"""从已核验发布库提取有轮次意义的 BP 和可引用的证据。"""

import sqlite3


def prepare(db: sqlite3.Connection) -> None:
    """将只读 src 中的记录写入主库；调用方管理事务及 games 表。"""
    db.execute("""
        CREATE TABLE bp_evidence (
            evidence_id TEXT PRIMARY KEY NOT NULL,
            game_id TEXT NOT NULL REFERENCES games,
            video_url TEXT NOT NULL,
            from_s INTEGER NOT NULL,
            to_s INTEGER NOT NULL CHECK (to_s >= from_s),
            final_video_url TEXT,
            final_check_1_s INTEGER,
            final_check_2_s INTEGER,
            lineup_url TEXT,
            report_type TEXT,
            report_url TEXT,
            report_section TEXT,
            support_url TEXT,
            check_result TEXT,
            UNIQUE (game_id,evidence_id)
        )
    """)
    db.execute("""
        INSERT INTO bp_evidence (
            evidence_id,game_id,video_url,from_s,to_s,final_video_url,
            final_check_1_s,lineup_url,report_type,report_url,report_section,support_url,check_result
        )
        SELECT c.game_id || '/' || c.subject || ':' || c.reference_no,
               c.game_id,c.first_video_url,c.first_from_s,c.first_to_s,c.final_video_url,
               c.final_board_s,c.final_lineup_api_url,c.report_type,c.report_url,c.report_section,
               CASE WHEN a.supporting_url IS NOT c.report_url THEN a.supporting_url END,c.result
        FROM src.bp_result_checks c
        LEFT JOIN src.partial_bp_annotations a
          ON c.subject='annotation' AND a.game_id=c.game_id AND a.annotation_no=c.reference_no
    """)
    db.execute("""
        INSERT INTO bp_evidence (
            evidence_id,game_id,video_url,from_s,to_s,final_video_url,
            final_check_1_s,final_check_2_s,support_url
        )
        SELECT a.game_id || '/empty:' || a.annotation_id,a.game_id,
               r.video_url,a.turn_evidence_s,a.turn_evidence_s,r.video_url,
               r.final_check_1_s,r.final_check_2_s,r.support_url
        FROM src.bp_annotations a JOIN src.game_reviews r USING(game_id)
    """)
    db.execute("""
        INSERT INTO bp_evidence (evidence_id,game_id,video_url,from_s,to_s)
        SELECT game_id || '/precedence',game_id,evidence_url,evidence_from_s,evidence_to_s
        FROM src.bp_order_reviews
    """)
    db.execute("""
        CREATE TABLE bp_actions (
            game_id TEXT NOT NULL REFERENCES games,
            action_id TEXT NOT NULL,
            camp INTEGER NOT NULL CHECK(camp IN (1,2)),
            action TEXT NOT NULL CHECK(action IN ('ban','pick')),
            hero_id TEXT, hero_name TEXT, source_order INTEGER CHECK(source_order>=1),
            verified_order_from INTEGER, verified_order_to INTEGER,
            origin TEXT NOT NULL,
            evidence_id TEXT,
            PRIMARY KEY(game_id,action_id),
            UNIQUE(game_id,source_order),
            FOREIGN KEY(game_id,evidence_id) REFERENCES bp_evidence(game_id,evidence_id),
            CHECK ((verified_order_from IS NULL AND verified_order_to IS NULL)
                OR (verified_order_from IS NOT NULL AND verified_order_to IS NOT NULL
                    AND verified_order_from>=1 AND verified_order_to>=verified_order_from)),
            CHECK ((hero_id IS NULL)=(hero_name IS NULL))
        ) WITHOUT ROWID
    """)
    # 接口序号仅定位原记录，动作先后独立保存。第七局盲选请查最终阵容。
    db.execute("""
        INSERT INTO bp_actions
        SELECT a.game_id,'api:' || a.source_order,a.camp,a.action,a.hero_id,a.hero_name,
               a.source_order,a.verified_order_from,a.verified_order_to,a.origin,
               CASE a.origin
                 WHEN 'identified_placeholder' THEN a.game_id || '/annotation:' || p.annotation_no
                 WHEN 'api_verified_window' THEN a.game_id || '/existing_pick:' || a.source_order
               END
        FROM src.analysis_bp_actions a
        JOIN src.games g USING(game_id)
        LEFT JOIN src.partial_bp_annotations p ON p.game_id=a.game_id
              AND p.source_order=a.source_order AND p.finding='identified_placeholder'
        WHERE a.source_order IS NOT NULL AND g.bp_status<>'blind_pick'
    """)
    db.execute("""
        INSERT INTO bp_actions
        SELECT a.game_id,'partial:' || a.annotation_no,a.camp,a.action,a.hero_id,a.hero_name,
               NULL,a.order_from,a.order_to,'video_missing',a.game_id || '/annotation:' || a.annotation_no
        FROM src.partial_bp_annotations a JOIN src.games g USING(game_id)
        WHERE a.finding='missing_action' AND g.bp_status<>'blind_pick'
    """)
    db.execute("""
        INSERT INTO bp_actions
        SELECT a.game_id,'empty:' || a.annotation_id,a.camp,a.action,a.hero_id,a.hero_name,
               NULL,a.order_from,a.order_to,'video_empty_array',a.game_id || '/empty:' || a.annotation_id
        FROM src.bp_annotations a JOIN src.games g USING(game_id)
        WHERE g.bp_status<>'blind_pick'
    """)
    db.execute("CREATE INDEX bp_actions_by_hero ON bp_actions(hero_id,action)")
    db.execute("""
        CREATE TABLE bp_notes (
            game_id TEXT NOT NULL REFERENCES games, note_id TEXT NOT NULL,
            camp INTEGER NOT NULL CHECK(camp IN (1,2)),
            finding TEXT NOT NULL CHECK(finding IN ('empty_ban_slot','ban_rights_revoked')),
            affected_slots INTEGER NOT NULL, reason TEXT, evidence_id TEXT NOT NULL,
            reason_source_type TEXT, source_order INTEGER,
            PRIMARY KEY (game_id,note_id),
            FOREIGN KEY(game_id,evidence_id) REFERENCES bp_evidence(game_id,evidence_id)
        ) WITHOUT ROWID
    """)
    db.execute("""
        INSERT INTO bp_notes
        SELECT a.game_id,'partial:' || a.annotation_no,a.camp,a.finding,a.affected_slots,
               r.documented_reason,a.game_id || '/annotation:' || a.annotation_no,
               r.reason_source_type,a.source_order
        FROM src.partial_bp_annotations a JOIN src.partial_game_reviews r USING(game_id)
        WHERE a.finding IN ('empty_ban_slot','ban_rights_revoked')
    """)
    db.execute("""
        CREATE TABLE bp_precedence (
            game_id TEXT NOT NULL REFERENCES games, earlier_action_id TEXT NOT NULL,
            later_action_id TEXT NOT NULL, evidence_id TEXT NOT NULL,
            PRIMARY KEY (game_id,earlier_action_id,later_action_id),
            FOREIGN KEY(game_id,earlier_action_id) REFERENCES bp_actions,
            FOREIGN KEY(game_id,later_action_id) REFERENCES bp_actions,
            FOREIGN KEY(game_id,evidence_id) REFERENCES bp_evidence(game_id,evidence_id),
            CHECK(earlier_action_id<>later_action_id)
        ) WITHOUT ROWID
    """)
    db.execute("""
        INSERT INTO bp_precedence
        SELECT game_id,'api:' || earlier_source_order,'api:' || later_source_order,game_id || '/precedence'
        FROM src.verified_precedence
    """)
    # 全量比较保留重数，确保无名 Ban、双选区间及每条已核实证据均能回溯。
    mismatch = db.execute("""
        WITH rows_to_check AS (
            SELECT a.game_id,a.camp,a.action,a.hero_id,a.hero_name,a.source_order,
                   a.verified_order_from,a.verified_order_to,a.origin,1 AS delta
            FROM src.analysis_bp_actions a JOIN src.games g USING(game_id)
            WHERE g.bp_status<>'blind_pick'
            UNION ALL
            SELECT game_id,camp,action,hero_id,hero_name,source_order,
                   verified_order_from,verified_order_to,origin,-1
            FROM main.bp_actions
        )
        SELECT 1 FROM rows_to_check GROUP BY game_id,camp,action,hero_id,hero_name,
               source_order,verified_order_from,verified_order_to,origin
        HAVING SUM(delta)<>0 LIMIT 1
    """).fetchone()
    if mismatch:
        raise ValueError("清洗后的 BP 动作、身份或手次与核验发布库不一致")
    missing_evidence = db.execute("""
        SELECT 1 FROM main.bp_actions a LEFT JOIN bp_evidence e
          ON e.game_id=a.game_id AND e.evidence_id=a.evidence_id
        WHERE a.origin<>'api' AND e.evidence_id IS NULL LIMIT 1
    """).fetchone()
    if missing_evidence:
        raise ValueError("录像核验动作缺少可回溯证据")
