#!/bin/sh
# Makes the page's video from a finished story: a web-sized copy of the video that starts playing before it has all
# downloaded, its captions as WebVTT, and the poster frame. The results go in site/media/, which isn't committed.
#
#   sh make-media.sh "$HOME/Movies/Agentic Cinema Studio/stories/ai-in-film-making/export"
#
# Cloudflare serves files up to 25 MiB; the video is kept to 20 MiB or less.
set -eu

here="$(cd "$(dirname "$0")" && pwd)"
export_dir="${1:-}"
out="${ACS_SITE_MEDIA_OUT:-$here/media}"
limit=20971520

if [ -z "$export_dir" ] || [ ! -f "$export_dir/story.mp4" ]; then
  echo "Give the story's export folder, the one holding story.mp4 and captions.srt." >&2
  exit 1
fi
if [ ! -f "$export_dir/captions.srt" ]; then
  echo "No captions.srt in $export_dir; export the story with captions first." >&2
  exit 1
fi

mkdir -p "$out"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

# Two passes at a set bitrate keep the size predictable; the audio is copied as it is (already AAC).
ffmpeg -v error -y -i "$export_dir/story.mp4" -c:v libx264 -preset slow -b:v 2200k -pix_fmt yuv420p \
  -pass 1 -passlogfile "$work/pass" -an -f mp4 /dev/null
ffmpeg -v error -y -i "$export_dir/story.mp4" -c:v libx264 -preset slow -b:v 2200k -pix_fmt yuv420p \
  -pass 2 -passlogfile "$work/pass" -c:a copy -movflags +faststart "$work/story.mp4"

size="$(wc -c < "$work/story.mp4" | tr -d ' ')"
if [ "$size" -gt "$limit" ]; then
  echo "The video came out at $size bytes, over the 20 MiB limit; lower -b:v in make-media.sh." >&2
  exit 1
fi

ffmpeg -v error -y -i "$export_dir/captions.srt" "$work/story.vtt"
mv "$work/story.mp4" "$work/story.vtt" "$out/"
cp "$here/../docs/images/thumbnail.jpg" "$out/poster.jpg"
echo "Made $out/story.mp4 ($size bytes), story.vtt and poster.jpg."
