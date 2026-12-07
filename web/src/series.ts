import { actionUsesHero, turns, validateHero, type Action, type Hero, type Side, type Turn } from "./draft.ts";

export type { Side };
export type Team = "A" | "B";
export const seriesFormats = [1, 3, 5, 7] as const;
export type BestOf = typeof seriesFormats[number];
export type Series = {
  bestOf: BestOf;
  globalBP: boolean;
  blueTeam: Team;
  nextBlueTeam?: Team;
  history: Action[];
  games: { blueTeam: Team; history: Action[]; winner: Team }[];
};

// In a blind decider each lineup is private. The order is for local entry only.
const peakTurns: readonly Turn[] = (["blue", "red"] as const).flatMap(side =>
  Array.from({ length: 5 }, () => ({ side, kind: "pick" as const, phase: 0 })),
);

function isBestOf(value: unknown): value is BestOf {
  return seriesFormats.some(format => format === value);
}

function isTeam(value: unknown): value is Team {
  return value === "A" || value === "B";
}

function otherTeam(team: Team): Team {
  return team === "A" ? "B" : "A";
}

export function teamOnSide(blueTeam: Team, side: Side): Team {
  return side === "blue" ? blueTeam : otherTeam(blueTeam);
}

export function newSeries(bestOf: BestOf = 3, globalBP = true): Series {
  if (!isBestOf(bestOf) || typeof globalBP !== "boolean") throw new Error("系列赛配置无效。");
  return { bestOf, globalBP, blueTeam: "A", history: [], games: [] };
}

export function getScore(series: Series): Record<Team, number> {
  const score = { A: 0, B: 0 };
  for (const game of series.games) score[game.winner]++;
  return score;
}

export function seriesWinner(series: Series): Team | null {
  const score = getScore(series);
  if (score.A > series.bestOf / 2) return "A";
  if (score.B > series.bestOf / 2) return "B";
  return null;
}

export function canChooseNextSide(series: Series): boolean {
  return series.games.length + 1 < series.bestOf && !seriesWinner(series);
}

export function isPeak(series: Series): boolean {
  if (series.bestOf !== 7 || !series.globalBP || series.games.length !== 6) return false;
  const score = getScore(series);
  return score.A === 3 && score.B === 3;
}

export function currentTurns(series: Series): readonly Turn[] {
  if (seriesWinner(series)) return [];
  return isPeak(series) ? peakTurns : turns;
}

export function unavailableReason(series: Series, hero: Hero): string | null {
  const turn = currentTurns(series)[series.history.length];
  if (!turn) return null;
  const peak = isPeak(series);
  const used = series.history.find(action =>
    (!peak || action.side === turn.side) && actionUsesHero(action, hero),
  );
  if (used) return used.kind === "ban" ? "本局已禁" : "本局已选";
  if (!series.globalBP || peak) return null;

  // A pick consumes a hero for its own team across games. A ban targets
  // the opponent's available picks, including the shared Yuanliu pick identity.
  const ownTeam = teamOnSide(series.blueTeam, turn.side);
  const restrictedTeam = turn.kind === "pick" ? ownTeam : otherTeam(ownTeam);
  const usedBefore = series.games.some(game =>
    game.history.some(action => action.kind === "pick" &&
      teamOnSide(game.blueTeam, action.side) === restrictedTeam && actionUsesHero(action, hero)),
  );
  if (!usedBefore) return null;
  return turn.kind === "pick" ? "己方用过，不可选" : "对手用过不用禁";
}

export function recordHero(series: Series, hero: Hero): Series {
  if (seriesWinner(series)) throw new Error("系列赛已结束。");
  const turn = currentTurns(series)[series.history.length];
  if (!turn) throw new Error("本局 BP 已完成，请先记录胜方。");
  validateHero(hero);
  const reason = unavailableReason(series, hero);
  if (reason) throw new Error(reason);
  const action = { ...turn, heroId: hero.id, hero: hero.name.trim() };
  return { ...series, history: [...series.history, action] };
}

export function finishGame(series: Series, winner: Team): Series {
  if (seriesWinner(series)) throw new Error("系列赛已结束。");
  if (!isTeam(winner)) throw new Error("请选择获胜队伍。");
  if (series.history.length !== currentTurns(series).length) throw new Error("请先完成本局 BP。");
  const game = { blueTeam: series.blueTeam, history: series.history, winner };
  const { nextBlueTeam, ...current } = series;
  const updated: Series = { ...current, games: [...series.games, game], history: [] };
  return nextBlueTeam && !seriesWinner(updated) ? { ...updated, blueTeam: nextBlueTeam } : updated;
}

function isObject(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function replayHistory(series: Series, entries: unknown): Series {
  const order = currentTurns(series);
  if (!Array.isArray(entries) || entries.length > order.length) throw new Error("无效的行动记录。");
  for (const [index, entry] of entries.entries()) {
    const turn = order[index];
    if (!isObject(entry) || entry.side !== turn.side || entry.kind !== turn.kind ||
        entry.phase !== turn.phase || typeof entry.hero !== "string" || typeof entry.heroId !== "string") {
      throw new Error("无效的行动记录。");
    }
    series = recordHero(series, { id: entry.heroId, name: entry.hero });
  }
  return series;
}

export function restoreSeries(value: unknown): Series {
  try {
    // Previous versions stored just the active ordinary game's action array.
    if (Array.isArray(value)) return replayHistory(newSeries(), value);
    if (!isObject(value) || !isBestOf(value.bestOf) || typeof value.globalBP !== "boolean" ||
        !isTeam(value.blueTeam) || !Array.isArray(value.games) || value.games.length > value.bestOf) {
      return newSeries();
    }
    let series = newSeries(value.bestOf, value.globalBP);
    for (const game of value.games) {
      if (!isObject(game) || !isTeam(game.blueTeam) || !isTeam(game.winner)) return newSeries();
      series = replayHistory({ ...series, blueTeam: game.blueTeam }, game.history);
      series = finishGame(series, game.winner);
    }
    if (seriesWinner(series) && value.blueTeam !== series.blueTeam) return newSeries();
    const restored = replayHistory({ ...series, blueTeam: value.blueTeam }, value.history);
    return isTeam(value.nextBlueTeam) && canChooseNextSide(restored)
      ? { ...restored, nextBlueTeam: value.nextBlueTeam } : restored;
  } catch {
    // Discard an inconsistent save as a unit so later games cannot inherit a false score or pool.
    return newSeries();
  }
}
