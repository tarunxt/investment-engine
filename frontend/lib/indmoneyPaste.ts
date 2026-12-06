import type { ClipboardEvent } from "react";

const ticker = /^[A-Z][A-Z0-9.-]{0,9}$/;
const price = /\$[\d,.]+/;
const percentage = /([\d,.]+)\s*%/;

export function withIndmoneyDirections(text: string, html: string) {
  if (!html) return text;
  const lines = text.split(/\r?\n/);
  const holdingsStart = lines.findIndex(line => /^\s*current holdings\b/i.test(line));
  if (holdingsStart < 0) return text;

  // The portable text can contain the same arrow glyph for both directions.
  // Read labels from the inert clipboard fragment and match the actual quote.
  const template = document.createElement("template");
  template.innerHTML = html;
  const directions = new Map<string, string>();
  for (const row of template.content.querySelectorAll("tr")) {
    const name = row.cells[0];
    const quote = row.cells[1];
    if (!name || !quote) continue;
    const indicator = quote.querySelector(
      '[aria-label="Decreased" i], [aria-label="Increased" i], img[alt="Decreased" i], img[alt="Increased" i]',
    );
    const direction = indicator?.getAttribute("aria-label") ?? indicator?.getAttribute("alt");
    const symbols = Array.from(name.querySelectorAll("span, p, div"), el => el.textContent?.trim() ?? "");
    const textNodes = document.createNodeIterator(quote, NodeFilter.SHOW_TEXT);
    const parts: string[] = [];
    for (let node = textNodes.nextNode(); node; node = textNodes.nextNode()) {
      parts.push(node.textContent ?? "");
    }
    const quoteText = parts.join(" ");
    const marketPrice = quoteText.match(price)?.[0];
    const change = quoteText.match(percentage)?.[1];
    if (!direction || !marketPrice || !change) continue;
    for (const symbol of symbols.filter(value => ticker.test(value))) {
      directions.set(`${symbol}|${marketPrice}|${change}`, direction);
    }
  }

  let changed = false;
  for (let i = holdingsStart + 1; i + 2 < lines.length; i++) {
    const symbol = lines[i].trim();
    const marketPrice = lines[i + 1].trim();
    const move = lines[i + 2].trim();
    const change = move.match(percentage)?.[1];
    if (!ticker.test(symbol) || !change || !/^[-+−▲▼]?\s*[\d,.]+\s*%$/.test(move)) continue;
    const direction = directions.get(`${symbol}|${marketPrice}|${change}`);
    if (direction) {
      lines[i + 2] = `${direction} ${move}`;
      changed = true;
    }
  }
  return changed ? lines.join("\n") : text;
}

export function pasteIndmoneyWithDirections(
  event: ClipboardEvent<HTMLTextAreaElement>, onChange: (text: string) => void,
) {
  const text = event.clipboardData.getData("text/plain");
  const adjusted = withIndmoneyDirections(text, event.clipboardData.getData("text/html"));
  if (adjusted === text) return;
  event.preventDefault();
  const { value, selectionStart, selectionEnd } = event.currentTarget;
  onChange(value.slice(0, selectionStart) + adjusted + value.slice(selectionEnd));
}
