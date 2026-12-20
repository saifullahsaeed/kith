/**
 * The template: an `<x-dc>` element's content, read once into a plain tree the renderer walks on
 * every render.
 *
 * Read from a parsed DOM, never from source text: the page's own `<x-dc>` as the browser parsed
 * it, or an imported file's through `DOMParser`. So attribute names arrive as HTML spells them
 * (`onClick` is `onclick`, SVG's `viewBox` keeps its case), and entities are already decoded.
 *
 * Left out of the tree: comments, `<helmet>` (its children go to `<head>`, see `hoistHelmets`), and
 * `<script>` (the browser already ran any that were in the page; drawing one again would run it
 * twice, or boot the runtime twice when it is `./support.js`).
 */

export interface Attr {
  name: string;
  value: string;
}

export type TNode =
  | { t: "text"; text: string }
  | { t: "el"; tag: string; attrs: Attr[]; children: TNode[] }
  | { t: "if"; value: string; children: TNode[] }
  | { t: "for"; list: string; as: string; children: TNode[] }
  | { t: "import"; name: string; attrs: Attr[]; children: TNode[] };

const TEXT = 3;
const CDATA = 4;
const ELEMENT = 1;

function attrsOf(el: Element): Attr[] {
  return Array.from(el.attributes, (a) => ({ name: a.name, value: a.value }));
}

function children(parent: Node): TNode[] {
  const out: TNode[] = [];
  for (const node of Array.from(parent.childNodes)) {
    const converted = convert(node);
    if (converted) out.push(converted);
  }
  return out;
}

function convert(node: Node): TNode | null {
  if (node.nodeType === TEXT || node.nodeType === CDATA) return { t: "text", text: (node as CharacterData).data };
  if (node.nodeType !== ELEMENT) return null;
  const el = node as Element;
  const tag = el.localName;
  switch (tag) {
    case "script":
    case "helmet":
      return null;
    case "sc-if":
      return { t: "if", value: el.getAttribute("value") ?? "", children: children(el) };
    case "sc-for":
      return { t: "for", list: el.getAttribute("list") ?? "", as: el.getAttribute("as") || "item", children: children(el) };
    case "dc-import":
      return {
        t: "import",
        name: el.getAttribute("name") ?? "",
        attrs: attrsOf(el).filter((a) => a.name !== "name" && !a.name.startsWith("hint-")),
        children: children(el),
      };
    default:
      return { t: "el", tag, attrs: attrsOf(el), children: children(el) };
  }
}

/** The template under an `<x-dc>` element. */
export function parseTemplate(root: Element): TNode[] {
  return children(root);
}

/** A component document's parts: its `<x-dc>` template and its logic script, if it has one. */
export interface ComponentParts {
  root: Element;
  script: HTMLScriptElement | null;
}

/** The parts of a component document, or null for a plain page (one with no `<x-dc>`). */
export function findComponent(doc: Document): ComponentParts | null {
  const root = doc.querySelector("x-dc");
  if (!root) return null;
  const script = doc.querySelector<HTMLScriptElement>('script[data-dc-script], script[type="text/x-dc"]');
  return { root, script };
}

/** The `data-props` a component declares: on its logic script, else on `<x-dc>`. */
export function dataPropsOf(parts: ComponentParts): string | null {
  return parts.script?.getAttribute("data-props") ?? parts.root.getAttribute("data-props");
}

/**
 * Moves every `<helmet>`'s children under `root` into `head`, and the helmets out of the
 * template. Children from another document (an import's) are copied in.
 */
export function hoistHelmets(root: Element, head: HTMLHeadElement): void {
  const into = head.ownerDocument;
  for (const helmet of Array.from(root.querySelectorAll("helmet"))) {
    for (const child of Array.from(helmet.childNodes)) {
      if (child.nodeType !== ELEMENT) continue;
      head.appendChild(child.ownerDocument === into ? child : into.importNode(child, true));
    }
    helmet.remove();
  }
}
