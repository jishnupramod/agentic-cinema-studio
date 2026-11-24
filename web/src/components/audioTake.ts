/** Cache-buster for an audio take's URL: the file plus its length (a re-render at the same path changes the length). */
export function audioVersion(file: string | null, seconds: number | null | undefined): string | null {
  return file ? `${file}:${seconds ?? ""}` : null;
}
