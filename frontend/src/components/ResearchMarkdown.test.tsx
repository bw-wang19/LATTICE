import { expect, test } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { ResearchMarkdown } from "./ResearchMarkdown";

function html(text: string) {
  return renderToStaticMarkup(<ResearchMarkdown>{text}</ResearchMarkdown>);
}

test("renders math in lists, tables and prose", () => {
  const list = html(
    String.raw`- **专才自身准确率**：10/16 任务 $\ge 0.80$，误差 \(x^2\)`,
  );
  expect(list).toContain("<li>");
  expect(list).toContain("≥");
  expect(list.match(/class="katex"/g)).toHaveLength(2);
  expect(html("|列|\n|---|\n|$x_i$|")).toContain('<td><span class="katex">');
});

test.each([String.raw`\[x^2\]`, "$$x^2$$", "$$\nx^2\n$$", "\\[\nx^2\n\\]"])(
  "renders a display equation %s",
  (text) => {
    expect(html(text)).toContain('class="katex-display"');
  },
);

test("leaves code and prices intact and handles incomplete or malformed math", () => {
  const text =
    "`$x$` 和 `\\(y\\)`\n\n```py\n$z$ \\[y\\]\n```\n\n    \\(z\\)\n\n$10 and $20";
  const output = html(text);
  expect(output).not.toContain("katex");
  expect(output).toContain("$10 and $20");
  expect(output).toContain("<code>\\(y\\)</code>");
  expect(output).toContain("$z$ \\[y\\]");
  expect(html("还在输出 $x")).toContain("$x");
  expect(html(String.raw`$\frac{1$`)).toContain("katex-error");
  expect(html(String.raw`$\href{javascript:alert(1)}{click}$`)).not.toContain(
    "href=",
  );
});
