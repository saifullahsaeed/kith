/**
 * What can be done by saying it — a table, like `shell/layout/keys.ts` is for the keyboard.
 *
 * Words that are spoken go to Kith as a message. A few of them were never for him: "stop" said at
 * a turn that has gone wrong is an instruction to this window, and sending it to him as a steer
 * means waiting for a model to read the word and decide to stop. So what was heard is looked up
 * here first, and only what is not on the table is a message.
 *
 * **The whole utterance or nothing.** "Stop" stops the turn; "stop using tabs in that file" is a
 * sentence for him, and no amount of cleverness about where a command ends inside a sentence is
 * worth one message swallowed by mistake. So a command is matched only when it is everything that
 * was said — bar his name in front and a "please" behind. The one exception is `queue this …`,
 * which exists to carry a sentence and says so in its first two words.
 *
 * **Only what is on the table right now.** "Allow" means something while he is asking to be
 * allowed and is a word for him otherwise; "option two" needs a question with two options. So
 * the match is against a `Situation`, and a phrase whose moment it is not falls through to being
 * a message — except the handful (`stop`, `send it`, `scratch that`) that could never usefully be
 * one, which are answered with a line saying there was nothing to act on.
 *
 * No language understanding. Anything not phrased the way the table has it reaches him as it was
 * said, and he has always been able to act on a sentence.
 */

export type VoiceCommand =
  /** End the turn he is running. */
  | { kind: "stop" }
  /** Stop reading the reply out. */
  | { kind: "quiet" }
  /** Read the last reply out again. */
  | { kind: "repeat" }
  | { kind: "fold" }
  /** Send what is waiting: the words held back in a call, or the draft in the box. */
  | { kind: "send" }
  /** Drop what is waiting. */
  | { kind: "scratch" }
  /** Answer the permission he is waiting on. Never "always" — that is a click. */
  | { kind: "allow" }
  | { kind: "deny" }
  /** Pick one of the answers to his question, counted from 0. */
  | { kind: "option"; index: number }
  /** Leave his question to him. */
  | { kind: "skip" }
  /** Send this after the turn he is on, not into it. */
  | { kind: "after"; text: string }
  | { kind: "voiceOn" }
  | { kind: "voiceOff" }
  /** Something the window does: a new chat, the tab beside this one. */
  | { kind: "window"; action: WindowAction }
  /** A command whose moment this is not: there is nothing for it to act on. */
  | { kind: "nothing"; note: string };

export type WindowAction = "newChat" | "nextTab" | "previousTab" | "closeTab";

export interface Situation {
  /** A turn is running in this chat. */
  running: boolean;
  /** A reply is being read out. */
  speaking: boolean;
  /** Words are waiting to go — held in a call, or a draft in the box. */
  waiting: boolean;
  /** He is asking to be allowed something, and you have been shown or read what — a request
   *  nobody has put in front of you cannot be answered by a word. */
  permission: boolean;
  /** The labels of the answers to the one question he is waiting on; empty when there is none,
   *  or more than one, or it wants several answers at once. */
  options: readonly string[];
  /** A question is open at all, so "skip it" has something to skip. */
  question: boolean;
  /** Voice mode is on. */
  call: boolean;
}

const ORDINALS: Record<string, number> = {
  one: 0, first: 0, "1": 0,
  two: 1, second: 1, "2": 1, to: 1, too: 1,
  three: 2, third: 2, "3": 2,
  four: 3, fourth: 3, "4": 3, for: 3,
  five: 4, fifth: 4, "5": 4,
  six: 5, sixth: 5, "6": 5,
};

const STOP = new Set(["stop", "stop it", "stop that", "stop the turn", "stop working", "cancel", "cancel that", "abort", "halt"]);
const QUIET = new Set(["quiet", "be quiet", "stop talking", "stop reading", "shush", "shh", "enough", "ok stop", "okay stop"]);
const REPEAT = new Set(["repeat", "repeat that", "say that again", "say it again", "read that again", "read it again", "come again"]);
const FOLD = new Set(["fold", "fold it", "fold now", "fold the conversation", "fold the chat"]);
const SEND = new Set(["send", "send it", "send that", "send now", "go ahead and send"]);
const SCRATCH = new Set(["scratch that", "scratch it", "never mind", "nevermind", "discard that", "drop that", "delete that", "forget that", "forget it"]);
// The word itself, never a bare "yes" or "go ahead": those are said to him all the time, about
// other things, and this one lets a command run.
const ALLOW = new Set(["allow", "allow it", "allow that", "yes allow", "yes allow it", "approve", "approve it", "approve that"]);
const DENY = new Set(["deny", "deny it", "deny that", "dont allow", "dont allow it", "do not allow", "do not allow it", "refuse", "refuse it"]);
const SKIP = new Set(["skip", "skip it", "skip that", "you decide", "you choose", "your call", "up to you"]);
const WINDOW: Record<string, WindowAction> = {
  "new chat": "newChat", "new conversation": "newChat", "start a new chat": "newChat", "open a new chat": "newChat",
  "next tab": "nextTab", "next chat": "nextTab",
  "previous tab": "previousTab", "previous chat": "previousTab", "last tab": "previousTab",
  "close tab": "closeTab", "close this tab": "closeTab", "close this chat": "closeTab", "close the tab": "closeTab",
};
const VOICE_ON = new Set(["voice mode", "voice mode on", "start voice mode", "turn on voice mode", "start a call", "call mode", "lets talk"]);
const VOICE_OFF = new Set([
  "voice mode off", "stop voice mode", "turn off voice mode", "exit voice mode", "leave voice mode", "end voice mode",
  "end call", "end the call", "hang up", "stop listening", "goodbye", "bye", "let me type", "keyboard",
]);

/** Words as the table spells them: lower case, no punctuation, single spaces, and without his
 *  name in front or the politeness around it. "Kith, stop it please." → "stop it". */
export function normalise(said: string): string {
  let words = said
    .toLowerCase()
    .replace(/[’']/g, "")
    .replace(/[^\p{L}\p{N}\s]/gu, " ")
    .replace(/\s+/g, " ")
    .trim();
  words = words.replace(/^(?:(?:hey|ok|okay|so|and|now|please)\s+)*(?:(?:kith|keith|kit)\s+)?(?:please\s+)?/, "");
  words = words.replace(/(?:\s+(?:please|now|thanks|thank you|kith|keith))+$/, "");
  return words.trim();
}

const QUEUE = /^(?:queue (?:this|that)|after this(?: turn)?|after (?:that|youre done|you are done|you finish))\b[\s,:.-]*(.+)$/is;

/** What an utterance is asking this window to do, or null when it is a message for him. */
export function matchCommand(said: string, now: Situation): VoiceCommand | null {
  const words = normalise(said);
  if (!words) return null;

  // His question and his permission first: while one is open, a bare "yes" or "two" is its
  // answer, and the same word with nothing open is just a word.
  if (now.permission) {
    if (ALLOW.has(words)) return { kind: "allow" };
    if (DENY.has(words)) return { kind: "deny" };
  }
  if (now.options.length > 0) {
    const index = optionIndex(words, now.options);
    if (index !== null) return { kind: "option", index };
  }
  if (now.question && SKIP.has(words)) return { kind: "skip" };

  if (QUIET.has(words)) return now.speaking ? { kind: "quiet" } : { kind: "nothing", note: "Nothing is being read out." };
  if (STOP.has(words)) {
    // Said over his voice it means the voice. The turn is a second "stop" away.
    if (now.speaking) return { kind: "quiet" };
    return now.running ? { kind: "stop" } : { kind: "nothing", note: "Nothing is running." };
  }
  if (REPEAT.has(words)) return now.call ? { kind: "repeat" } : null;
  if (FOLD.has(words)) return { kind: "fold" };
  if (SEND.has(words)) return now.waiting ? { kind: "send" } : { kind: "nothing", note: "Nothing is waiting to send." };
  if (SCRATCH.has(words)) return now.waiting ? { kind: "scratch" } : { kind: "nothing", note: "Nothing to drop." };
  if (VOICE_OFF.has(words)) return now.call ? { kind: "voiceOff" } : null;
  if (VOICE_ON.has(words)) return now.call ? { kind: "nothing", note: "Voice mode is on." } : { kind: "voiceOn" };

  const action = WINDOW[words];
  if (action) return { kind: "window", action };

  if (now.running) {
    // Matched on what was actually said, so the sentence it carries keeps its capitals and commas.
    const queued = said.trim().replace(/^(?:kith|keith)[\s,]+/i, "").match(QUEUE);
    const text = queued?.[1]?.trim();
    if (text) return { kind: "after", text: text.charAt(0).toUpperCase() + text.slice(1) };
  }
  return null;
}

/** Which answer was named: "option two", "number 2", "the second one", "two", or the label itself. */
function optionIndex(words: string, options: readonly string[]): number | null {
  const label = options.findIndex((one) => normalise(one) === words);
  if (label >= 0) return label;
  const named = words.match(/^(?:the\s+)?(?:option|number|answer|choice)?\s*(\w+)(?:\s+(?:one|option))?$/);
  const index = named ? ORDINALS[named[1] ?? ""] : undefined;
  // "to", "too" and "for" are how a speech model spells a lone "two" and "four"; on their own
  // they are not a choice, only behind "option" or "number".
  if (index === undefined || index >= options.length) return null;
  const bare = !/^(?:the\s+)?(?:option|number|answer|choice)\b/.test(words) && !/\s(?:one|option)$/.test(words);
  if (bare && ["to", "too", "for"].includes(named?.[1] ?? "")) return null;
  return index;
}
