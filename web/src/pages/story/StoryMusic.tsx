import type { TabContext } from "../../components/ProjectFrame";
import { SoundTab } from "../shared/SoundTab";

/** A story's music cues: the sound tab over the music plan. */
export default function StoryMusic(ctx: TabContext) {
  return <SoundTab tool="story" plan="music" {...ctx} />;
}
