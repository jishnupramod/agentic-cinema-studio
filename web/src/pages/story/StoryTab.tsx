import { TabSlots, type TabContext } from "../../components/ProjectFrame";
import { RunTab } from "../shared/RunTab";
import { CastTab } from "../shared/CastTab";
import { SoundTab } from "../shared/SoundTab";
import StoryBeats from "./StoryBeats";
import StoryPublish from "./StoryPublish";
import StoryMusic from "./StoryMusic";
import StoryRender from "./StoryRender";

/** Dispatches the story project's tabs; the shared cast and sound tabs serve both tools. */
export function StoryTab(ctx: TabContext) {
  if (ctx.tab === "run") return <RunTab {...ctx} />;
  if (ctx.tab === "beats") return <StoryBeats {...ctx} />;
  if (ctx.tab === "cast") return <CastTab tool="story" {...ctx} />;
  if (ctx.tab === "sound") return <SoundTab tool="story" {...ctx} />;
  if (ctx.tab === "music") return <StoryMusic {...ctx} />;
  if (ctx.tab === "render") return <StoryRender {...ctx} />;
  if (ctx.tab === "publish") return <StoryPublish {...ctx} />;
  return <TabSlots list={null} inspector={<p className="muted">Nothing here yet.</p>} />;
}
