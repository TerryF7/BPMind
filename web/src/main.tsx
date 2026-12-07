import { StrictMode, useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import {
  BookOpen, Check, Flag,
  Grid2X2, LayoutDashboard, Monitor, RotateCcw, Route, X,
} from "lucide-react";
import { phaseNames, turns } from "./draft";
import { currentTurns, finishGame, isPeak, newSeries, recordHero, restoreSeries, seriesWinner, teamOnSide, unavailableReason, type BestOf, type Team } from "./series";
import { fetchCatalog, type Catalog, type Hero } from "./catalog";
import { HeroPool } from "./HeroPool";
import { DraftBoard } from "./DraftBoard";
import { GamePicker } from "./GamePicker";
import { PeakBoard } from "./PeakBoard";
import { SeriesControls } from "./SeriesControls";
import "./style.css";

const storageKey = "draftmind:kpl-2026-01:series:v1";
const oldStorageKey = "draftmind:kpl-2026-01:single-game:v1";
const sideName = { blue: "蓝方", red: "红方" };
const kindName = { ban: "禁用", pick: "选择" };
const pageName = { draft: "BP 模拟", heroes: "英雄图鉴" };

function loadSeries() {
  try {
    return restoreSeries(JSON.parse(localStorage.getItem(storageKey) ?? localStorage.getItem(oldStorageKey) ?? "null"));
  } catch {
    return newSeries();
  }
}

function App() {
  const [series, setSeries] = useState(loadSeries);
  const [restartWith, setRestartWith] = useState<{bestOf: BestOf; globalBP: boolean} | null>(null);
  const [tab, setTab] = useState<keyof typeof pageName>("draft");
  const [selected, setSelected] = useState<Hero | null>(null);
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [catalogFailed, setCatalogFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [error, setError] = useState("");
  const [persisted, setPersisted] = useState(true);
  const rules = useRef<HTMLDialogElement>(null);
  const reset = useRef<HTMLDialogElement>(null);
  const { history } = series;
  const schedule = currentTurns(series);
  const current = schedule[history.length];
  const winner = seriesWinner(series);
  const peak = isPeak(series);
  const canUndo = history.length > 0 && !(peak && (history.length === 5 || !current));
  const heroes = new Map(catalog?.heroes.map(h => [h.id, h]));

  useEffect(() => {
    document.title = `DraftMind · ${pageName[tab]}`;
  }, [tab]);

  useEffect(() => {
    const controller = new AbortController();
    fetchCatalog(controller.signal).then(data => {
      if (!controller.signal.aborted) setCatalog(data);
    }).catch(() => {
      if (!controller.signal.aborted) setCatalogFailed(true);
    });
    return () => controller.abort();
  }, [attempt]);

  useEffect(() => {
    try { localStorage.setItem(storageKey, JSON.stringify(series)); setPersisted(true); }
    catch { setPersisted(false); }
  }, [series]);

  function clearSelection() {
    setSelected(null);
    setError("");
  }

  function configure(bestOf: BestOf, globalBP: boolean) {
    if (bestOf === series.bestOf && globalBP === series.globalBP) return;
    const replayed = restoreSeries({ ...series, bestOf, globalBP });
    if (replayed.games.length === series.games.length && replayed.history.length === history.length) {
      setSeries(replayed);
      clearSelection();
    } else {
      setRestartWith({bestOf, globalBP});
      reset.current?.showModal();
    }
  }

  function chooseSide(blueTeam: Team) {
    if (history.length || winner || blueTeam === series.blueTeam) return;
    setSeries({ ...series, blueTeam });
    clearSelection();
  }

  function settle(team: Team) {
    try {
      setSeries(finishGame(series, team));
      clearSelection();
    } catch (e) { setError(e instanceof Error ? e.message : "无法确认本局胜方。"); }
  }

  function record(hero: Hero) {
    try {
      const official = heroes.get(hero.id);
      if (!official || official.scopeNote) throw new Error("该条目不在本局推演候选中。");
      const next = recordHero(series, official);
      setSeries(next);
      clearSelection();
      if (next.history.length === schedule.length) {
        requestAnimationFrame(() => document.getElementById("game-result")?.focus());
      }
    } catch (e) { setError(e instanceof Error ? e.message : "无法记录该行动。"); }
  }

  function undo() {
    if (!canUndo) return;
    setSeries({ ...series, history: history.slice(0, -1) });
    clearSelection();
  }

  function navigate(next: typeof tab) {
    setSelected(null);
    setTab(next);
  }

  const library = catalog ? <HeroPool key={`${tab}-${series.games.length}-${peak ? current?.side : ""}`} catalog={catalog} browse={tab === "heroes"} selected={selected} onSelect={setSelected}
    unavailable={hero => unavailableReason(series, hero)} actionLabel={current ? `确认${kindName[current.kind]}` : undefined}
    turnLabel={current && `${sideName[current.side]} · ${teamOnSide(series.blueTeam, current.side)} 队${current.kind === "ban" ? "禁用" : "选人"}`}
    onConfirm={record} onUndo={canUndo ? undo : undefined}/>
    : <section className="panel catalog-status" aria-live="polite"><Grid2X2 size={24}/>
      <h2>{catalogFailed ? "本地英雄图鉴不可用" : "正在加载英雄图鉴…"}</h2>
      {catalogFailed && <><p>在项目根目录运行 README 中的英雄资料同步命令，再重新加载。</p><button className="quiet" onClick={() => { setCatalogFailed(false); setAttempt(n => n + 1); }}>重新加载</button></>}
      {tab === "draft" && canUndo && <button className="text-button" onClick={undo}>撤销上一手</button>}
    </section>;

  return <>
    <a className="skip" href="#content">跳至工作区</a>
    <header className="topbar"><div className="top-inner">
      <div className="brand"><img src={`${import.meta.env.BASE_URL}mark.svg`} alt="" width="32" height="32" /><span>DraftMind</span></div>
      <nav aria-label="主导航"><button className={tab === "draft" ? "active" : ""} aria-current={tab === "draft" ? "page" : undefined} onClick={() => navigate("draft")}><LayoutDashboard size={15} />{pageName.draft}</button>
        <button className={tab === "heroes" ? "active" : ""} aria-current={tab === "heroes" ? "page" : undefined} onClick={() => navigate("heroes")}><Grid2X2 size={15}/>{pageName.heroes}</button></nav>
      <GamePicker/>
    </div></header>
    <main id="content" className="workspace">
      <div className="page-heading"><div><h1>{pageName[tab]}</h1>
        <p>{["王者荣耀 · 国服", catalog?.season, catalog?.gameVersion].filter(Boolean).join(" · ")}</p></div>
        {tab === "draft" && <div className="page-actions"><button className="quiet" onClick={() => rules.current?.showModal()}><BookOpen size={15} />规则说明</button>
          <button className="quiet" disabled={!history.length && !series.games.length} onClick={() => { setRestartWith(null); reset.current?.showModal(); }}><RotateCcw size={15} />重新开始</button></div>}
      </div>
      {tab === "draft" && <SeriesControls series={series} heroes={heroes} onConfigure={configure} onChooseSide={chooseSide} onFinish={settle}/>}
      {tab === "draft" && !winner && (peak ? <PeakBoard series={series} heroes={heroes}/> :
        <DraftBoard history={history} heroes={heroes} blueTeam={series.blueTeam} preview={selected}/>)}
      {tab === "draft" && !winner && !peak && <section className="panel order-panel" aria-labelledby="order-title">
        <h2 id="order-title"><Route size={17}/>禁选顺序</h2>
        <ol className="order-list" role="list">{phaseNames.map((name, phase) => {
          const steps = turns.filter(t => t.phase === phase);
          const completed = history.filter(a => a.phase === phase).length;
          const active = current?.phase === phase;
          return <li key={name} className={active ? "active" : undefined}>
            <div className="order-title"><strong>{name}</strong><span>{completed} / {steps.length}</span></div>
            <div className="order-sides">{steps.map((t, i) => <span key={i}
              className={`${t.side}${i < completed ? " played" : ""}`}
              aria-current={active && i === completed ? "step" : undefined} title={sideName[t.side]}>
              {sideName[t.side][0]}</span>)}</div>
          </li>;
        })}</ol>
      </section>}
      {tab === "heroes" ? library : !winner && <div className="draft-pool">
        {library}{error && <p className="error" role="alert">{error}</p>}
      </div>}
      <footer><span><Monitor size={13} aria-hidden="true" />{persisted ? "BP 进度已保存到此浏览器" : "当前 BP 进度仅在本页保留"}</span><span>DraftMind</span></footer>
    </main>
    <dialog ref={rules} aria-labelledby="rules-title"><div className="dialog-body"><div className="dialog-head"><h2 id="rules-title"><Flag size={19} />禁选规则</h2><button className="icon-button" aria-label="关闭规则说明" onClick={() => rules.current?.close()}><X size={18} /></button></div>
      <p>采用 2026 年 1 月版 KPL 规则中的普通局手序。双方各禁用 5 次、选择 5 次，共 20 手。</p>
      <ol className="rule-steps">{phaseNames.map((p, i) => <li key={p}><b>{p}</b><span>{turns.filter(t => t.phase === i).map(t => t.side === "blue" ? "蓝" : "红").join(" · ")}</span></li>)}</ol>
      <p>支持 BO1、BO3、BO5 和 BO7。本局第一手前可以交换两队的蓝红方，确认后应用到本局。</p>
      <p>开启全局 BP 后，一支队伍在之前小局选过的英雄，本队不能再选，对手也不能再禁。元流之子的职业形态可分别禁用，选用任一形态会占用整名英雄。</p>
      <p>开启全局 BP 的 BO7 若打成 3 比 3，第七局进入巅峰对决。此前英雄全部开放，双方各盲选五名，可出现镜像阵容。本机按蓝方、红方顺序分别录入，双方锁定后揭晓。</p>
      <a className="source-link" href="https://www.wangyoushe.com/info/Ejzlq" target="_blank" rel="noreferrer">查看赛事规则全文转载 ↗</a></div></dialog>
    <dialog ref={reset} aria-labelledby="reset-title"><div className="dialog-body"><h2 id="reset-title">{restartWith ? "按新设置开始系列赛？" : "重新开始系列赛？"}</h2>
      {restartWith && <p>已有禁选或赛果与新设置冲突。取消可继续当前系列赛。</p>}
      <p>将清空本系列赛已结算的 {series.games.length} 局和当前局的 {history.length} 手记录，以 BO{restartWith?.bestOf ?? series.bestOf} 重新开始。</p>
      <div className="dialog-actions"><button className="quiet" autoFocus onClick={() => reset.current?.close()}>取消</button>
        <button className="primary" onClick={() => { setSeries(newSeries(restartWith?.bestOf ?? series.bestOf, restartWith?.globalBP ?? series.globalBP)); clearSelection(); navigate("draft"); reset.current?.close(); }}>清空并开始<Check size={16} /></button></div></div></dialog>
  </>;
}

createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>);
