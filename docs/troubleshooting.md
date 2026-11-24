# Troubleshooting and tips

Start with `acs doctor`: it checks everything ACS needs and says how to fix what's missing. The same checks are on the Studio's Setup page.

## Tips for films

- **Always give a shot a `location`.** Without one, the keyframe model has
  nothing to ground the background in and tends to produce something
  abstract.
- **The 4-step lightning LoRAs run at cfg 1**, so the text prompt steers
  motion only weakly during video generation, and the model tends to relax
  held poses or expressions over the clip. For "hold this pose/expression"
  shots, keep the duration short (2 seconds) and describe the stillness
  explicitly in the action line, or trim the clip down in Resolve.
- **Say what must *not* change.** e.g. "the door stays open, she is the only
  person in the scene." Leaving this unstated gives the model room to
  invent action (like closing a door) that reveals content you didn't ask
  for.
- **Review more than one frame before approving a video take** — play the
  clip, or at least look at several frames, since the first, middle, and
  last frames can each hide artifacts the others don't show.
- **Spend your retakes on keyframes, not videos.** `--takes N` on
  `acs film keyframes` is cheap (about a minute per extra take); a video
  retake costs the full generation time (see [How long film clips take](films.md#how-long-film-clips-take)). Iterate on the still first.
- **A `previous_shot`-chained shot inherits whatever is in the previous
  clip's last frame** — including any mistakes in it — since that frame
  becomes its starting image.
- **A character sheet generated with no input image may get a checkerboard
  background** instead of the requested solid color. In testing this did
  not leak into downstream keyframes, but keep an eye on it.

### Holding a pose / animating between two keyframes

Set a shot's `end_frame` to condition the video on an end image as well as
the start image, using `end_frame_template` (`wan22_flf_14b_lightning` by
default) instead of `video_template`:

- **`end_frame: hold`** — the clip ends on the same approved keyframe it
  started from. Use this for a "hold this pose/expression" shot instead of
  (or in addition to) shortening the duration: with an end frame pinned down
  as well as the start frame, the 4-step lightning LoRA has much less room to
  relax the pose over the clip, since it's already steering weakly at cfg 1.
- **A second keyframe as the end frame** — run `acs film keyframes <shot_id>`
  again to add another keyframe take to the same shot (e.g. `k002`), then set
  that shot's `end_frame: k002`. The clip animates from the approved keyframe
  to that one, which is a good way to get a specific, controlled amount of
  motion instead of leaving it to the prompt.
- **Identical start and end frames give a near-static clip** — useful for a
  "hold" shot, but if that's not what you want, make sure the second keyframe
  actually differs from the first.
