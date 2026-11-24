import { describe, expect, it } from "vitest";
import { STAGE_INFO } from "./StageInspector";

describe("STAGE_INFO", () => {
  it("names the voice runtime, not a fixed VoiceStudio, for the voice stages", () => {
    expect(STAGE_INFO.film.voices.services).toEqual(["Voice runtime"]);
    expect(STAGE_INFO.film.dialogue.services).toContain("Voice runtime");
    expect(STAGE_INFO.story.cast.services).toContain("Voice runtime");
    expect(STAGE_INFO.story.voice.services).toEqual(["Voice runtime"]);
    expect(JSON.stringify(STAGE_INFO)).not.toContain("VoiceStudio");
  });
});
