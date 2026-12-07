import { Ban, Shield, Swords } from "lucide-react";
import type { Hero } from "./catalog";
import { isHeroUsed, phaseNames, turns, type Action } from "./draft";
import { Portrait } from "./HeroPool";
import { teamOnSide, type Team } from "./series";

type Side = Action["side"];
type Kind = Action["kind"];
type BoardProps = {
  history: readonly Action[];
  heroes: Map<string, Hero>;
  blueTeam: Team;
  preview?: Hero | null;
  recapGame?: number;
};

const sides = ["blue", "red"] as const;
const sideNames = { blue: "蓝方", red: "红方" };
const kindNames = { ban: "禁用", pick: "选择" };
const slotTurns = turns.map((turn, index) => ({ ...turn, index }));

function TeamIdentity({ side, team }: { side: Side; team: Team }) {
  return <div className={`board-identity ${side}`}>
    <span className="board-emblem" aria-hidden="true"><Shield size={20} /></span>
    <strong>{sideNames[side]} · {team} 队</strong>
  </div>;
}

function Slots({ side, kind, history, heroes, preview }: Pick<BoardProps, "history" | "heroes" | "preview"> & { side: Side; kind: Kind }) {
  const slots = slotTurns.filter(turn => turn.side === side && turn.kind === kind);
  return <ol className={`board-${kind}-slots`} role="list" aria-label={`${sideNames[side]}${kindNames[kind]}位`}>
    {slots.map(({ index }, position) => {
      const action = history[index];
      const onClock = index === history.length;
      const pending = onClock && !!preview;
      const hero = action ? heroes.get(action.heroId) : pending ? preview : undefined;
      const name = action?.hero ?? hero?.name;
      const number = position + 1;
      const status = pending ? `${name}，待确认` : name ?? (onClock ? "当前手，待操作" : "空位");
      const label = `${sideNames[side]}${kindNames[kind]}位 ${number}，${status}`;
      const state = action ? "filled" : pending ? "preview" : "empty";
      return <li key={index} className={`board-slot ${kind}-slot ${state}${onClock ? " on-clock" : ""}`}
        aria-label={label} aria-current={onClock ? "step" : undefined} title={label}>
        {hero ? <Portrait hero={hero} /> : name ? <span className="portrait portrait-fallback" aria-hidden="true">{name.slice(0, 1)}</span> : (
          <span className="slot-placeholder" aria-hidden="true">
            {kind === "ban" ? <Ban size={14} /> : <Swords size={19} />}
          </span>
        )}
        {!name && kind === "pick" && <span className="slot-number">{String(number).padStart(2, "0")}</span>}
        {pending && <span className="slot-pending">待确认</span>}
      </li>;
    })}
  </ol>;
}

export function DraftBoard({ history, heroes, blueTeam, preview, recapGame }: BoardProps) {
  const recap = recapGame !== undefined;
  const next = recap ? undefined : turns[history.length];
  const candidate = preview && heroes.get(preview.id);
  const validPreview = candidate && next && !candidate.scopeNote && !isHeroUsed(history, candidate)
    ? candidate : undefined;
  const currentNumber = Math.min(history.length + 1, turns.length);
  return <section className="broadcast-board" aria-label={recap ? `第 ${recapGame} 局 BP 回顾` : "BP 对阵栏"}>
    {!recap && <header className="broadcast-head">
      <TeamIdentity side="blue" team={blueTeam} />
      <div className="board-center" aria-live="polite" aria-atomic="true">
        <strong>{next ? `${sideNames[next.side]} · ${phaseNames[next.phase]}` : "BP 已完成"}</strong>
        <small>第 {String(currentNumber).padStart(2, "0")} / {turns.length} 手</small>
      </div>
      <TeamIdentity side="red" team={teamOnSide(blueTeam, "red")} />
    </header>}
    <div className="board-wings">
      {sides.map(side => <section key={side} className={`board-wing ${side}`} aria-label={`${sideNames[side]}禁选`}>
        {recap && <TeamIdentity side={side} team={teamOnSide(blueTeam, side)} />}
        <div className="ban-row">
          <span className="ban-label" aria-hidden="true">BAN</span>
          <Slots side={side} kind="ban" history={history} heroes={heroes} preview={validPreview} />
        </div>
        <Slots side={side} kind="pick" history={history} heroes={heroes} preview={validPreview} />
      </section>)}
    </div>
  </section>;
}
