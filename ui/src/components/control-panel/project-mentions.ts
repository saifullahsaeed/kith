/** Which project a piece of his writing is about, read out of the text itself, and his markdown
 * cut down to plain text for a one-line row.
 *
 * Nothing in the database links a memory or a reminder to a project — each is one column of
 * text. But the link is there to be read: he names the project he is writing about ("the
 * Ironline sign-in"). These are pure so the guesses can be tested against his real sentences. */

/** The part of a project's name he actually says: "Ironline Haulage — operations portal" is
 *  "Ironline Haulage" in a sentence, "Asterion (working codename)" is "Asterion". */
export function spokenName(name: string): string {
  return name.split(/\s+[—–-]\s+|\s*\(|:\s/)[0]!.trim();
}

const escape = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

type Named = { id: number; name: string; status?: string; updated_at?: string; directory?: string | null };

/** Words that open a project's name without being its name. */
const GENERIC = new Set(["Project", "Projects", "Test", "New", "Mission"]);

/**
 * A function giving the projects a text mentions, in the order it mentions them — the patterns
 * compiled once, for running over many texts.
 *
 * Matched on the full name and on its spoken head, case-sensitively and on word boundaries.
 * Case matters because a project called "placeholder" must not claim every text that uses the
 * word, so a name with no capital letter in it is never matched by name at all. "project #35"
 * matches by id. So does the first word alone — "the Ironline sign-in" — when it is the project's
 * own coined word: only one project starts with it, and its folder does too (`ironline-haulage`).
 * That second test is what keeps "Microsoft" (a vendor he mentions, and the first word of one
 * project) from tagging every line about SSO.
 *
 * A match inside a longer one is dropped: a line about "Sadeef AI connector runtime" is about
 * that project, not also about "Sadeef AI". Two rows with the same name (the board has a
 * duplicate or two) are one mention — the active one, else the newest.
 */
export function projectMatcher<P extends Named>(projects: readonly P[]): (text: string) => P[] {
  const patterns: { project: P; pattern: RegExp }[] = [];
  const firstWord = (project: P) => spokenName(project.name).split(/\s+/)[0] ?? "";
  const openers = new Map<string, number>();
  for (const project of projects) openers.set(firstWord(project), (openers.get(firstWord(project)) ?? 0) + 1);
  for (const project of projects) {
    const names = new Set([project.name.trim(), spokenName(project.name)]);
    const first = firstWord(project);
    const folder = (project.directory ?? "").split("/").filter(Boolean).pop()?.toLowerCase() ?? "";
    if (
      first !== spokenName(project.name) &&
      first.length >= 5 &&
      openers.get(first) === 1 &&
      !GENERIC.has(first) &&
      folder.startsWith(first.toLowerCase())
    ) {
      names.add(first);
    }
    for (const name of names) {
      if (name.length < 4 || !/[A-Z]/.test(name)) continue;
      patterns.push({ project, pattern: new RegExp(`(?<![\\w])${escape(name)}(?![\\w])`, "g") });
    }
  }
  const byId = new Map(projects.map((p) => [p.id, p]));
  const rank = (p: P) => (p.status === "active" ? 1 : 0);

  return (text) => {
    type Hit = { project: P; start: number; end: number };
    const hits: Hit[] = [];
    for (const { project, pattern } of patterns) {
      for (const match of text.matchAll(pattern)) {
        hits.push({ project, start: match.index, end: match.index + match[0].length });
      }
    }
    for (const match of text.matchAll(/\bproject\s+#?(\d+)\b/gi)) {
      const project = byId.get(Number(match[1]));
      if (project) hits.push({ project, start: match.index, end: match.index + match[0].length });
    }
    const kept = hits.filter(
      (hit) =>
        !hits.some(
          (other) =>
            other !== hit &&
            other.start <= hit.start &&
            other.end >= hit.end &&
            other.end - other.start > hit.end - hit.start,
        ),
    );
    kept.sort((a, b) => a.start - b.start);

    const chosen = new Map<string, P>();
    for (const { project } of kept) {
      const seen = chosen.get(project.name);
      if (
        !seen ||
        rank(project) > rank(seen) ||
        (rank(project) === rank(seen) && (project.updated_at ?? "") > (seen.updated_at ?? ""))
      ) {
        chosen.set(project.name, project);
      }
    }
    return [...chosen.values()];
  };
}

/** Markdown down to one line of plain text. */
export function plain(text: string): string {
  return text
    .replace(/```[\s\S]*?```/g, " ")
    .replace(/[*_`#>]+/g, "")
    .replace(/\[([^\]]+)\]\([^)]+\)/g, "$1")
    .replace(/\s+/g, " ")
    .trim();
}

/** The first sentence of some markdown (cut at a word near `max` when it runs on), and the rest. */
export function sentence(text: string, max = 110): [string, string] {
  const flat = plain(text);
  const end = flat.search(/[.!?](\s|$)/);
  if (end > 12 && end < max) return [flat.slice(0, end + 1), flat.slice(end + 1).trim()];
  if (flat.length <= max) return [flat, ""];
  const cut = flat.slice(0, max);
  const space = cut.lastIndexOf(" ");
  const head = (space > max * 0.6 ? cut.slice(0, space) : cut).trimEnd();
  return [`${head}…`, flat.slice(head.length).trim()];
}
