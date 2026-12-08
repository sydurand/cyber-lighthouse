/**
 * Markdown / alert rendering.
 *
 * SECURITY: AI analyses and scraped feeds are untrusted input (a stored prompt
 * injection could otherwise turn into a stored XSS). Everything rendered as
 * HTML here goes through markdown-it with html:false, or through escapeHtml.
 * Do not enable raw HTML.
 */

export const escapeHtml = (text) => {
  const div = document.createElement("div");
  div.textContent = text == null ? "" : String(text);
  return div.innerHTML;
};

/** markdown-it options shared by every renderer. */
function markdownIt() {
  if (typeof window.markdownit !== "function") return null;
  try {
    return window.markdownit({
      html: false, // never render raw HTML from AI/scraped content
      linkify: true,
      breaks: true,
      validateLink: (url) => /^(https?:|mailto:)/i.test((url || "").trim()),
    });
  } catch (e) {
    console.error("markdown-it unavailable:", e);
    return null;
  }
}

export const renderMarkdown = (content) => {
  if (!content) return "";

  const md = markdownIt();
  if (md) {
    try {
      return md.render(content);
    } catch (e) {
      console.error("Error rendering markdown:", e);
    }
  }

  let html = escapeHtml(content);
  html = html.replace(/\*\*(.*?)\*\*/g, "<strong>$1</strong>");
  html = html.replace(/\*(.*?)\*/g, "<em>$1</em>");
  html = html.replace(/^### (.*?)$/gm, "<h3>$1</h3>");
  html = html.replace(/^## (.*?)$/gm, "<h2>$1</h2>");
  html = html.replace(/^# (.*?)$/gm, "<h1>$1</h1>");
  html = html.replace(/\n/g, "<br>");
  return html;
};

/** Basic markdown rendering without markdown-it (fallback used by renderReport). */
function renderReportFallback(content) {
  let html = String(content)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");

  html = html.replace(/^# (.*$)/gm, "<h1>$1</h1>");
  html = html.replace(/^## (.*$)/gm, "<h2>$1</h2>");
  html = html.replace(/^### (.*$)/gm, "<h3>$1</h3>");
  html = html.replace(/^#### (.*$)/gm, "<h4>$1</h4>");
  html = html.replace(/\*\*(.*?)\*\*/g, "<strong>$1</strong>");
  html = html.replace(/\*(.*?)\*/g, "<em>$1</em>");
  html = html.replace(/`([^`]+)`/g, "<code>$1</code>");
  html = html.replace(/^---$/gm, "<hr>");
  html = html.replace(/^\*\*\*$/gm, "<hr>");

  // Indented "- " lists become nested <ul>, markdown-it style
  const lines = html.split("\n");
  const result = [];
  const listStack = [];
  let inList = false;

  const closeAllLists = () => {
    while (listStack.length > 0) {
      result.push("</ul>");
      listStack.pop();
    }
    inList = false;
  };

  const getIndentLevel = (line) => {
    const match = line.match(/^(\s*)- /);
    if (!match) return -1;
    return Math.floor(match[1].length / 2); // each 2 spaces = 1 level
  };

  for (const line of lines) {
    if (!line.trim()) {
      closeAllLists();
      result.push("");
      continue;
    }
    if (line.match(/^<(h[1-6])/)) {
      closeAllLists();
      result.push(line);
      continue;
    }

    const level = getIndentLevel(line);
    if (level >= 0) {
      const contentItem = line.replace(/^\s*- /, "");
      if (!inList) {
        result.push("<ul>");
        listStack.push(0);
        inList = true;
      }
      if (level > listStack[listStack.length - 1]) {
        result.push("<ul>");
        listStack.push(level);
      } else {
        while (listStack.length > 0 && level < listStack[listStack.length - 1]) {
          result.push("</ul>");
          listStack.pop();
        }
      }
      result.push(`<li>${contentItem}</li>`);
    } else {
      closeAllLists();
      result.push(`<p>${line}</p>`);
    }
  }

  closeAllLists();
  return result.join("\n");
}

/** Daily synthesis report. */
export const renderReport = (content) => {
  if (!content) return "";
  const md = markdownIt();
  if (md) {
    try {
      return md.render(content);
    } catch (e) {
      console.error("Error rendering report with markdown-it:", e);
    }
  }
  return renderReportFallback(content);
};

/**
 * Alert analysis: the AI answers in a structured "🚨 ALERT / 💥 IMPACT / 🏷️ TAGS"
 * format, and pending analyses carry a ⏳ marker. Both get a dedicated,
 * escaped rendering; anything else falls back to plain markdown.
 */
export const renderAlertAnalysis = (content) => {
  if (!content) return "";

  if (content.includes("⏳ Analysis")) {
    let html = escapeHtml(content);
    html = html.replace(
      /⏳ (Analysis pending|Analysis delayed|Rate limited)/g,
      '<div class="pending-analysis">' +
        '<i class="fas fa-hourglass-half"></i>' +
        "<span>$1</span></div>"
    );
    html = html.replace(
      /\*\*Title\*\*: (.+)/g,
      '<p class="mt-2"><span class="text-slate-500">Title:</span> $1</p>'
    );
    html = html.replace(
      /\*\*Content preview\*\*: (.+)/g,
      '<p class="mt-1 text-slate-500">$1</p>'
    );
    return html;
  }

  if (content.includes("🚨") && content.includes("💥")) {
    let html = escapeHtml(content);
    html = html.replace(
      /🚨\s*\*\*ALERT\*\*:\s*/g,
      '<div class="analysis-block analysis-alert">' +
        '<div class="analysis-label">Alert</div>' +
        '<p class="analysis-body">'
    );
    html = html.replace(
      /\n💥\s*\*\*IMPACT\*\*:\s*/g,
      '</p></div><div class="analysis-block analysis-impact">' +
        '<div class="analysis-label">Impact</div>' +
        '<p class="analysis-body">'
    );
    // Tags are already shown as chips above the analysis
    html = html.replace(/\n🏷️\s*\*\*TAGS\*\*:\s*.+$/gm, "");
    html = html.replace(/<\/p><\/div>$/g, "</p></div>");
    if (!html.endsWith("</div>")) html += "</p></div>";
    return html;
  }

  return renderMarkdown(content);
};
