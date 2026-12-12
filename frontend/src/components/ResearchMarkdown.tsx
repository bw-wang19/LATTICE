import { memo } from "react";
import ReactMarkdown, { type Options } from "react-markdown";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import rehypeKatex from "rehype-katex";
import { fromMarkdown } from "mdast-util-from-markdown";
import { visit } from "unist-util-visit";
import type { Root } from "mdast";
import "katex/dist/katex.min.css";
import "./math.css";

// Markdown consumes escaped parentheses and brackets before remark-math can
// see them. Only normalize prose, leaving fenced, indented and inline code intact.
function normalizeProse(text: string) {
  return text.replace(
    /\\[\\$]|\\\(([\s\S]*?)\\\)|\\\[([\s\S]*?)\\\]|\$\$[\s\S]*?\$\$|\$(?=\d)/g,
    (match, inline, display, offset: number) => {
      if (inline !== undefined) return "$" + inline + "$";
      if (display !== undefined) return "$$" + display + "$$";
      if (match === "$") {
        // Two prices such as "$10 and $20" must not form one TeX expression.
        const tail = text.slice(offset + 1);
        if (
          /^\d+(?:[.,]\d+)*(?:[ \t]+[^\d\s$+*/=^_\\-]|[，。；]|$)/u.test(tail)
        )
          return "\\$";
      }
      return match;
    },
  );
}

function normalize(text: string) {
  if (!/\\[([]|\$\d/.test(text)) return text;
  let output = "";
  let cursor = 0;
  visit(fromMarkdown(text), ["code", "inlineCode"], (node) => {
    const start = node.position?.start.offset;
    const end = node.position?.end.offset;
    if (start == null || end == null) return;
    output +=
      normalizeProse(text.slice(cursor, start)) + text.slice(start, end);
    cursor = end;
  });
  return output + normalizeProse(text.slice(cursor));
}

// remark-math classifies $$...$$ on one line as inline math.
function displayMath() {
  return (tree: Root, file: { value: unknown }) => {
    visit(tree, "inlineMath", (node) => {
      if (
        node.data &&
        String(file.value).startsWith("$$", node.position?.start.offset)
      )
        node.data.hProperties = { className: ["math-display"] };
    });
  };
}

type Props = Pick<Options, "components" | "disallowedElements"> & {
  children: string;
};

export const ResearchMarkdown = memo(function ResearchMarkdown({
  children,
  ...props
}: Props) {
  return (
    <ReactMarkdown
      {...props}
      skipHtml
      remarkPlugins={[remarkGfm, remarkMath, displayMath]}
      rehypePlugins={[
        [
          rehypeKatex,
          { trust: false, maxSize: 20, maxExpand: 500, errorColor: "#e3ac89" },
        ],
      ]}
    >
      {normalize(children)}
    </ReactMarkdown>
  );
});
