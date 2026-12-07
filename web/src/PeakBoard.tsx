import { EyeOff, Flag, Swords } from "lucide-react";
import type { Hero } from "./catalog";
import type { Action } from "./draft";
import { Portrait } from "./HeroPool";
import type { Series, Side, Team } from "./series";
import "./peak.css";

type Props = {
  series: Pick<Series, "blueTeam" | "history">;
  heroes: Map<string, Hero>;
};

const sideNames = { blue: "蓝方", red: "红方" };
const lineupSize = 5;

function Lineup({ side, team, picks, heroes }: {
  side: Side;
  team: Team;
  picks: readonly Action[];
  heroes: Map<string, Hero>;
}) {
  const heading = `${sideNames[side]} · ${team} 队`;
  return <section className={`peak-lineup ${side}`} aria-label={heading}>
    <div className="peak-team">
      <h3><span className="peak-side-mark" aria-hidden="true" />{heading}</h3>
      <span aria-label={`已选 ${picks.length} 名，共 ${lineupSize} 名`}>{picks.length} / {lineupSize}</span>
    </div>
    <ol className="board-pick-slots" role="list" aria-label={`${heading}的五个选择位`}>
      {Array.from({ length: lineupSize }, (_, index) => {
        const pick = picks[index];
        const hero = pick && heroes.get(pick.heroId);
        const active = picks.length === index;
        const label = `第 ${index + 1} 位，${pick?.hero ?? (active ? "待选择" : "空位")}`;
        return <li key={index} aria-label={label} title={label} aria-current={active ? "step" : undefined}
          className={`board-slot pick-slot${active ? " on-clock" : ""}`}>
          {hero ? <Portrait hero={hero} /> : pick ?
            <span className="portrait portrait-fallback" aria-hidden="true">{pick.hero.slice(0, 1)}</span> :
            <Swords size={17} aria-hidden="true" />}
          {!pick && <span className="slot-number">{String(index + 1).padStart(2, "0")}</span>}
        </li>;
      })}
    </ol>
  </section>;
}

export function PeakBoard({ series, heroes }: Props) {
  const bySide = {
    blue: series.history.filter(action => action.side === "blue" && action.kind === "pick"),
    red: series.history.filter(action => action.side === "red" && action.kind === "pick"),
  };
  const complete = bySide.blue.length === lineupSize && bySide.red.length === lineupSize;
  const activeSide: Side = bySide.blue.length < lineupSize ? "blue" : "red";
  const visible: Side[] = complete ? ["blue", "red"] : [activeSide];
  const teams = { blue: series.blueTeam, red: series.blueTeam === "A" ? "B" : "A" } as const;
  const status = complete ? "双方阵容已揭晓" :
    `${sideNames[activeSide]}录入中 · 已选 ${bySide[activeSide].length} / ${lineupSize}`;

  return <section className="broadcast-board peak-board" aria-label="巅峰对决阵容">
    <header className="peak-head">
      <h2>{complete ? <Flag size={17} aria-hidden="true" /> : <EyeOff size={17} aria-hidden="true" />}
        巅峰对决</h2>
      <span role="status" aria-atomic="true">{status}</span>
    </header>
    <div className={`peak-lineups${complete ? " revealed" : ""}`}>
      {visible.map(side =>
        <Lineup key={side} side={side} team={teams[side]} picks={bySide[side]} heroes={heroes} />)}
    </div>
    {!complete && <p className="peak-instruction">{activeSide === "blue"
      ? "蓝方选满五名后，将设备交给红方。"
      : "红方接手后仅显示红方阵容。选满五名后揭晓双方阵容。"}</p>}
  </section>;
}
