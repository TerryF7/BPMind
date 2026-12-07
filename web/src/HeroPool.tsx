import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { ArrowRight, BookOpen, Check, ChevronLeft, ChevronRight, Grid2X2, Search, Undo2, X } from "lucide-react";
import { snapshotDate, type Catalog, type Hero } from "./catalog";

export function Portrait({ hero, className = "" }: { hero: Hero; className?: string }) {
  const [failed, setFailed] = useState("");
  return failed === hero.avatar
    ? <span aria-hidden="true" className={`portrait portrait-fallback ${className}`}>{hero.name.slice(0, 1)}</span>
    : <img className={`portrait ${className}`} src={hero.avatar} alt="" loading="lazy" decoding="async" referrerPolicy="no-referrer"
        onError={() => setFailed(hero.avatar)} />;
}

type Props = {
  catalog: Catalog;
  browse?: boolean;
  unavailable?: (hero: Hero) => string | null;
  actionLabel?: string;
  turnLabel?: string;
  onConfirm?: (hero: Hero) => void;
  onUndo?: () => void;
  selected?: Hero | null;
  onSelect?: (hero: Hero | null) => void;
};
const roles = ["全部", "坦克", "战士", "刺客", "法师", "射手", "辅助"];
const targetPageSize = 40;

export function HeroPool({catalog, browse = false, unavailable, actionLabel, turnLabel, onConfirm, onUndo, selected, onSelect}: Props) {
  const [query, setQuery] = useState("");
  const [role, setRole] = useState("全部");
  const [pageOffset, setPageOffset] = useState(0);
  const [columns, setColumns] = useState(1);
  const [detail, setDetail] = useState<Hero | null>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const grid = useRef<HTMLDivElement>(null);
  const searchBox = useRef<HTMLInputElement>(null);
  const pool = browse ? catalog.heroes : catalog.heroes.filter(h => !h.scopeNote);
  const term = query.normalize("NFKC").trim().toLowerCase();
  const matches = pool
    .filter(h => (role === "全部" || h.roles.includes(role)) &&
      [h.name, h.pinyin, h.title, h.id].some(v => v?.normalize("NFKC").toLowerCase().includes(term)))
    .map(hero => ({ hero, reason: browse ? null : unavailable?.(hero) }));
  const ordered = [
    ...matches.filter(({ reason }) => !reason),
    ...matches.filter(({ reason }) => reason),
  ];
  const hasMatches = matches.length > 0;
  const pageSize = browse ? targetPageSize : Math.ceil(targetPageSize / columns) * columns;
  const pages = Math.max(1, Math.ceil(matches.length / pageSize));
  const selectedIndex = selected ? ordered.findIndex(({ hero, reason }) => hero.id === selected.id && !reason) : -1;
  const page = Math.min(Math.floor((selectedIndex >= 0 ? selectedIndex : pageOffset) / pageSize), pages - 1);
  const start = page * pageSize;
  const slice = ordered.slice(start, start + pageSize);
  const choice = ordered[selectedIndex]?.hero;

  useLayoutEffect(() => {
    const element = grid.current;
    if (browse || !hasMatches || !element) return;
    const measureColumns = () => {
      // The resolved auto-fill template lists a length for each column, including empty tracks.
      setColumns(getComputedStyle(element).gridTemplateColumns.trim().split(/\s+/).length);
    };
    measureColumns();
    const observer = new ResizeObserver(measureColumns);
    observer.observe(element);
    return () => observer.disconnect();
  }, [browse, hasMatches]);

  useEffect(() => { if (detail) dialog.current?.showModal(); }, [detail]);
  function changePage(n: number) { setPageOffset(n * pageSize); onSelect?.(null); }
  function confirm() {
    if (!choice || !onConfirm) return;
    onConfirm(choice);
  }
  const pagination = <div className="pagination" role="group" aria-label="英雄分页">
    <span aria-live="polite">{hasMatches ? `${start + 1}–${start + slice.length} / ${matches.length}` : "0 个结果"}</span>
    <div>
      <button aria-label="上一页" disabled={!page} onClick={() => changePage(page - 1)}><ChevronLeft size={15}/></button>
      <span>{page + 1} / {pages}</span>
      <button aria-label="下一页" disabled={page + 1 >= pages} onClick={() => changePage(page + 1)}><ChevronRight size={15}/></button>
    </div>
  </div>;
  return <section className="panel hero-pool" aria-label={browse ? "官方英雄图鉴" : "英雄池"}>
    <header className="panel-heading">
      <h2><Grid2X2 size={18}/>{browse ? "官方英雄图鉴" : "英雄池"}<span className="pool-count">{pool.length}</span></h2>
      {browse ? <span title={`本地采集：${snapshotDate(catalog.fetchedAt)}`}>官网图鉴 · {snapshotDate(catalog.sourceUpdatedAt || catalog.fetchedAt)}</span> :
        <div className="pool-page-actions">
          <button type="button" className="text-button" disabled={!onUndo} onClick={onUndo}><Undo2 size={14}/>撤销上一手</button>
          {pagination}
        </div>}
    </header>
    <div className="pool-controls">
      <label className="hero-search"><Search size={16}/><input ref={searchBox} aria-label="搜索英雄" placeholder="搜索英雄名称或拼音" value={query}
        type="search" onChange={e => { setQuery(e.target.value); changePage(0); }}/>
        {query && <button className="icon-button" aria-label="清空搜索" onClick={() => { setQuery(""); changePage(0); searchBox.current?.focus(); }}><X size={14}/></button>}
      </label>
      <div className="pool-filter-row">
        <div className="role-filters" role="group" aria-label="职业筛选">{roles.map(r => <button key={r} aria-pressed={role === r}
          onClick={() => { setRole(r); changePage(0); }}>{r}</button>)}</div>
        {!browse && turnLabel && <span className="pool-turn">{turnLabel}</span>}
      </div>
    </div>
    {hasMatches ? <div ref={grid} className={`hero-grid ${browse ? "catalog-grid" : "draft-grid"}`} role={browse ? "group" : "radiogroup"} aria-label={browse ? "查看英雄资料" : "选择本手英雄"}>
      {slice.map(({ hero: h, reason }) => {
        const used = !!reason;
        const selected = !browse && choice?.id === h.id;
        const content = <><Portrait hero={h}/><span className="tile-caption">{h.name}</span>
          {reason && <span className="tile-state" aria-hidden="true">
            {reason.split("，").map(part => <span key={part}>{part}</span>)}
          </span>}
          {selected && <span className="tile-check"><Check size={13}/></span>}</>;
        return browse ? <button type="button" key={h.id} className="hero-tile" aria-label={`查看${h.name}资料`} onClick={() => setDetail(h)}>{content}</button>
          : <label key={h.id} className={`hero-tile ${used ? "unavailable" : ""} ${selected ? "selected" : ""}`}>
              <input type="radio" name="draft-hero" disabled={used || !actionLabel} checked={selected}
                aria-label={reason ? `${h.name}，${reason}` : h.name} onChange={() => onSelect?.(h)}/>{content}</label>;
      })}
    </div> : <div className="no-matches"><Search size={22}/><strong>没有匹配的英雄</strong><button className="text-button"
      onClick={() => { setRole("全部"); setQuery(""); changePage(0); searchBox.current?.focus(); }}>清除筛选</button></div>}
    {browse && pagination}
    {!browse && <div className={`selection-tray${choice ? " has-choice" : ""}`}>
      <div className="selection-summary" aria-live="polite">{choice ? <><Portrait hero={choice}/><div><strong>{choice.name}</strong><small>{choice.roles.join(" / ")}</small></div></>
        : <><span className="selection-icon"><Grid2X2 size={18}/></span><span>{actionLabel ? "请选择本手英雄" : "本局 BP 已完成"}</span></>}</div>
      {actionLabel && <button className="primary" disabled={!choice} onClick={confirm}>{actionLabel}<ArrowRight size={15}/></button>}
    </div>}
    <dialog className="hero-dialog" ref={dialog} aria-labelledby="detail-name" onClose={() => setDetail(null)}>
      {detail && <div className="dialog-body"><div className="dialog-head"><span className="detail-eyebrow"><BookOpen size={14}/>英雄资料</span>
        <button className="icon-button" aria-label="关闭英雄资料" onClick={() => dialog.current?.close()}><X size={18}/></button></div>
        <div className="detail-identity"><Portrait hero={detail}/><div><h2 id="detail-name">{detail.name}</h2><p>{detail.title || detail.roles.join(" / ")}</p></div></div>
        <dl className="detail-fields"><dt>官方 ID</dt><dd>{detail.id}</dd><dt>职业</dt><dd>{detail.roles.join(" / ") || "官网未列明"}</dd>
        {!!detail.lanes?.length && <><dt>分路</dt><dd>{detail.lanes.join(" / ")}</dd></>}
        {detail.releasedOn && <><dt>图鉴收录的上线日</dt><dd>{detail.releasedOn}</dd></>}</dl>
        {detail.scopeNote && <p className="scope-note">{detail.scopeNote}</p>}
        {detail.note && <p>{detail.note}</p>}
        <a className="source-link" href={detail.detailUrl || catalog.sourceUrl} target="_blank" rel="noreferrer">查看官方来源 ↗</a>
      </div>}
    </dialog>
  </section>;
}
