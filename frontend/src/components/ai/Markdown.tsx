/**
 * Minimal dependency-free markdown renderer for assistant replies.
 *
 * Supports the subset the platform's answers actually produce: paragraphs,
 * bullet/numbered lists, fenced code blocks, inline code, **bold**,
 * headings and pipe tables. Anything else renders as plain text — this
 * renderer never invents formatting or executes anything.
 */
import type { ReactNode } from "react";

function renderInline(text: string, keyPrefix: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  // Split on inline code first (``…``), then bold (**…**) within segments.
  const codeSplit = text.split(/(`[^`]+`)/g);
  codeSplit.forEach((part, i) => {
    if (part.startsWith("`") && part.endsWith("`") && part.length > 2) {
      nodes.push(
        <code key={`${keyPrefix}-c${i}`} className="md-code">
          {part.slice(1, -1)}
        </code>,
      );
      return;
    }
    const boldSplit = part.split(/(\*\*[^*]+\*\*)/g);
    boldSplit.forEach((seg, j) => {
      if (seg.startsWith("**") && seg.endsWith("**") && seg.length > 4) {
        nodes.push(<strong key={`${keyPrefix}-b${i}-${j}`}>{seg.slice(2, -2)}</strong>);
      } else if (seg) {
        nodes.push(seg);
      }
    });
  });
  return nodes;
}

function renderTable(lines: string[], key: string): ReactNode {
  const rows = lines.map((l) =>
    l
      .trim()
      .replace(/^\|/, "")
      .replace(/\|$/, "")
      .split("|")
      .map((c) => c.trim()),
  );
  const [head, ...body] = rows;
  return (
    <div key={key} className="md-table-wrap">
      <table className="table md-table">
        <thead>
          <tr>
            {head.map((c, i) => (
              <th key={i}>{renderInline(c, `${key}-h${i}`)}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {body.map((r, ri) => (
            <tr key={ri}>
              {r.map((c, ci) => (
                <td key={ci}>{renderInline(c, `${key}-r${ri}c${ci}`)}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function Markdown({ text }: { text: string }) {
  const lines = text.split("\n");
  const blocks: ReactNode[] = [];
  let i = 0;
  let key = 0;

  while (i < lines.length) {
    const line = lines[i];

    // Fenced code block
    if (line.trim().startsWith("```")) {
      const code: string[] = [];
      i++;
      while (i < lines.length && !lines[i].trim().startsWith("```")) {
        code.push(lines[i]);
        i++;
      }
      i++; // closing fence
      blocks.push(
        <pre key={`k${key++}`} className="md-pre">
          <code>{code.join("\n")}</code>
        </pre>,
      );
      continue;
    }

    // Table (a header row, a separator row, then body rows)
    if (
      line.includes("|") &&
      i + 1 < lines.length &&
      /^\s*\|?[\s:|-]+\|[\s:|-]*$/.test(lines[i + 1])
    ) {
      const tableLines: string[] = [line, lines[i + 1]];
      i += 2;
      while (i < lines.length && lines[i].includes("|")) {
        tableLines.push(lines[i]);
        i++;
      }
      blocks.push(renderTable(tableLines, `k${key++}`));
      continue;
    }

    // Headings
    const heading = /^(#{1,4})\s+(.*)$/.exec(line);
    if (heading) {
      const level = heading[1].length;
      const content = renderInline(heading[2], `k${key}`);
      blocks.push(
        level <= 2 ? (
          <h4 key={`k${key++}`} className="md-h">
            {content}
          </h4>
        ) : (
          <h5 key={`k${key++}`} className="md-h">
            {content}
          </h5>
        ),
      );
      i++;
      continue;
    }

    // Bullet list
    if (/^\s*[-*]\s+/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*[-*]\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*[-*]\s+/, ""));
        i++;
      }
      blocks.push(
        <ul key={`k${key++}`} className="md-list">
          {items.map((it, li) => (
            <li key={li}>{renderInline(it, `k${key}-${li}`)}</li>
          ))}
        </ul>,
      );
      continue;
    }

    // Numbered list
    if (/^\s*\d+[.)]\s+/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*\d+[.)]\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*\d+[.)]\s+/, ""));
        i++;
      }
      blocks.push(
        <ol key={`k${key++}`} className="md-list">
          {items.map((it, li) => (
            <li key={li}>{renderInline(it, `k${key}-${li}`)}</li>
          ))}
        </ol>,
      );
      continue;
    }

    // Paragraph (blank lines separate)
    if (line.trim() === "") {
      i++;
      continue;
    }
    const para: string[] = [];
    while (i < lines.length && lines[i].trim() !== "" && !/^\s*[-*]\s+/.test(lines[i]) && !/^```/.test(lines[i].trim()) && !/^#{1,4}\s/.test(lines[i])) {
      para.push(lines[i]);
      i++;
    }
    blocks.push(
      <p key={`k${key++}`} className="md-p">
        {renderInline(para.join(" "), `k${key}`)}
      </p>,
    );
  }

  return <div className="markdown">{blocks}</div>;
}
