import React from "react";

const KEYWORDS_COMMON = new Set([
  "async",
  "await",
  "break",
  "case",
  "catch",
  "class",
  "const",
  "continue",
  "def",
  "default",
  "del",
  "elif",
  "else",
  "enum",
  "except",
  "export",
  "extends",
  "finally",
  "for",
  "from",
  "function",
  "if",
  "implements",
  "import",
  "in",
  "interface",
  "is",
  "lambda",
  "let",
  "match",
  "new",
  "not",
  "or",
  "and",
  "pass",
  "private",
  "public",
  "raise",
  "readonly",
  "return",
  "static",
  "switch",
  "throw",
  "try",
  "type",
  "typeof",
  "var",
  "void",
  "while",
  "with",
  "yield",
]);

const LITERALS = new Set(["True", "False", "None", "true", "false", "null", "undefined", "self", "this"]);

type TokenStyle = "comment" | "string" | "keyword" | "literal" | "number" | "decorator" | "plain";

const STYLE_CLASS: Record<TokenStyle, string> = {
  comment: "text-[#635e57] italic",
  string: "text-[#8dc7a3]",
  keyword: "text-[#c4a97d]",
  literal: "text-[#df7c85]",
  number: "text-[#df7c85]",
  decorator: "text-[#d6be96]",
  plain: "text-[#ccc8bf]",
};

/**
 * Lightweight zero-dependency syntax highlighter tuned to Givenchy Couture dark palette.
 */
export function highlightCodeLine(line: string, filePath: string): React.ReactNode {
  if (!line) return " ";
  const ext = filePath.split(".").pop()?.toLowerCase() || "";
  const isPython = ext === "py" || ext === "sh" || ext === "yaml" || ext === "yml" || ext === "toml";
  const isCStyle = ["ts", "tsx", "js", "jsx", "css", "json", "go", "rs", "java", "c", "cpp"].includes(ext);

  const tokens: Array<{ text: string; style: TokenStyle }> = [];
  let i = 0;
  const n = line.length;

  const push = (text: string, style: TokenStyle) => {
    if (!text) return;
    const prev = tokens[tokens.length - 1];
    if (prev && prev.style === style) {
      prev.text += text;
    } else {
      tokens.push({ text, style });
    }
  };

  while (i < n) {
    const ch = line[i];

    // Comments
    if (isPython && ch === "#") {
      push(line.slice(i), "comment");
      break;
    }
    if (isCStyle && ch === "/" && line[i + 1] === "/") {
      push(line.slice(i), "comment");
      break;
    }

    // Strings ("...", '...', `...`)
    if (ch === '"' || ch === "'" || ch === "`") {
      const quote = ch;
      let j = i + 1;
      while (j < n) {
        if (line[j] === "\\" && j + 1 < n) {
          j += 2;
          continue;
        }
        if (line[j] === quote) {
          j += 1;
          break;
        }
        j += 1;
      }
      push(line.slice(i, j), "string");
      i = j;
      continue;
    }

    // Decorators (@app.get, @dataclass)
    if (ch === "@" && /[A-Za-z_]/.test(line[i + 1] || "")) {
      let j = i + 1;
      while (j < n && /[A-Za-z0-9_.]/.test(line[j])) j += 1;
      push(line.slice(i, j), "decorator");
      i = j;
      continue;
    }

    // Numbers
    if (/[0-9]/.test(ch) && (i === 0 || !/[A-Za-z0-9_]/.test(line[i - 1]))) {
      let j = i + 1;
      while (j < n && /[0-9._xXa-fA-F]/.test(line[j])) j += 1;
      push(line.slice(i, j), "number");
      i = j;
      continue;
    }

    // Identifiers & keywords
    if (/[A-Za-z_]/.test(ch)) {
      let j = i + 1;
      while (j < n && /[A-Za-z0-9_]/.test(line[j])) j += 1;
      const word = line.slice(i, j);
      if (KEYWORDS_COMMON.has(word)) {
        push(word, "keyword");
      } else if (LITERALS.has(word)) {
        push(word, "literal");
      } else {
        push(word, "plain");
      }
      i = j;
      continue;
    }

    push(ch, "plain");
    i += 1;
  }

  return (
    <>
      {tokens.map((tok, idx) => (
        <span key={idx} className={STYLE_CLASS[tok.style]}>
          {tok.text}
        </span>
      ))}
    </>
  );
}
