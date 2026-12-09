import { useId } from "react";
import { Check, ChevronDown } from "lucide-react";

const games = [
  { id: "honor-of-kings", name: "王者荣耀", current: true },
  { id: "dota-2", name: "Dota 2", current: false },
  { id: "league-of-legends", name: "英雄联盟", current: false },
] as const;
const currentGame = games[0];

function GameIcon({ id }: { id: typeof games[number]["id"] }) {
  return <img className="game-icon" src={`${import.meta.env.BASE_URL}game-icons/${id}.png`} alt="" width={24} height={24}/>;
}

export function GamePicker({ season, gameVersion }: { season?: string; gameVersion?: string }) {
  const optionsId = useId();
  const triggerName = `选择游戏，当前为${currentGame.name}`;
  const trigger = <><GameIcon id={currentGame.id}/><span>{currentGame.name}</span><ChevronDown size={14} aria-hidden="true"/></>;
  const options = <ul className="game-options" role="list" aria-label="可选游戏">
    {games.map(game => <li key={game.id} aria-current={game.current ? "true" : undefined}>
      <GameIcon id={game.id}/>
      <div className="game-description"><strong>{game.name}</strong>
        {game.current && <small>{["国服", season, gameVersion].filter(Boolean).join(" · ")}</small>}
      </div>
      {game.current ? <span className="game-current"><Check size={13} aria-hidden="true"/>当前</span> : <span>暂未开放</span>}
    </li>)}
  </ul>;

  if (!("showPopover" in HTMLElement.prototype)) return <details className="game-picker">
    <summary className="game-trigger" aria-label={triggerName}>{trigger}</summary>
    <div className="game-popover">{options}</div>
  </details>;

  return <div className="game-picker">
    <button type="button" className="game-trigger" aria-label={triggerName} popoverTarget={optionsId}>{trigger}</button>
    <div id={optionsId} className="game-popover" popover="auto">{options}</div>
  </div>;
}
