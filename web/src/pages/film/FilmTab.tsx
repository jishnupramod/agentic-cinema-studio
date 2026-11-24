import { TabSlots, type TabContext } from "../../components/ProjectFrame";
import { RunTab } from "../shared/RunTab";
import { CastTab } from "../shared/CastTab";
import { SoundTab } from "../shared/SoundTab";
import FilmPreview from "./FilmPreview";
import FilmShots from "./FilmShots";

/** Dispatches the film project's tabs. */
export function FilmTab(ctx: TabContext) {
  if (ctx.tab === "run") return <RunTab {...ctx} />;
  if (ctx.tab === "shots") return <FilmShots {...ctx} />;
  if (ctx.tab === "cast") return <CastTab tool="film" {...ctx} />;
  if (ctx.tab === "sound") return <SoundTab tool="film" {...ctx} />;
  if (ctx.tab === "preview") return <FilmPreview {...ctx} />;
  return <TabSlots list={null} inspector={<p className="muted">Nothing here yet.</p>} />;
}
