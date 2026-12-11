"use strict";

const byId = id => document.getElementById(id);
// dir "max": a ceiling (open = slider max); "min": a floor (open = 0).
// ram is our measured peak resident memory; only some re-measured files have it,
// so a RAM ceiling below the board's 8 GB keeps only files whose peak we measured.
const RAM_GB = 8;
const limits = [
  { field: "size", unit: "GB", initial: 4, title: "Weight file", dir: "max" },
  { field: "ram", unit: "GB", initial: RAM_GB, title: "Peak memory", dir: "max", fixedMax: RAM_GB },
  { field: "decode", unit: "tok/s", initial: 10, title: "Generation", dir: "min" },
  { field: "prefill", unit: "tok/s", initial: 0, title: "Prompt", dir: "min" },
  { field: "score", unit: "%", initial: 0, title: "MMLU", dir: "min", fixedMax: 50 },
];
const EXAMPLE = "4 GB for the model and ten tokens per second";
const GOOD_PROMPTS = [
  "2 GB for the model and at least 12 tokens per second",
  "A 4 GB model file, 4 GB of RAM to run it, and 10 tokens per second",
  "At least 40% MMLU and under 3 GB",
];
const isOpen = (lim, value) => lim.dir === "max" ? value >= Number(byId(lim.field).max) : value <= 0;
const params = new URLSearchParams(location.search);
let digest;
let data;
// "/" is the finder (request, limits, one answer); "/variants" is the full ranked table.
const VIEW = location.pathname.startsWith("/variants") ? "variants" : "finder";
document.body.classList.add(`view-${VIEW}`);
for (const link of [document.getElementById(`nav-${VIEW}`)].filter(Boolean)) {
  link.setAttribute("aria-current", "page"); link.classList.add("on");
}
let hasAnswer = VIEW === "variants" || ["rule", "snapshot", "measured", "speeds", ...limits.map(l => l.field)].some(k => params.has(k));
let inspected = params.get("variant");
let allRows = VIEW === "variants";
let measuredDigest = null;
let measured = null;          // parsed measured-<sha>.json
let measuredBy = new Map();   // variant id -> measured row

// Rows the lookup ranks. "published": every variant with the publisher's speeds.
// "measured": only the variants we re-measured, with our speeds; size and MMLU
// stay the published values for the same variant.
function speedSource() {
  return measured && byId("speeds-measured").checked ? "measured" : "published";
}

function activeRows() {
  const ram = row => measuredBy.get(row.variant)?.peak_rss_gb ?? null;
  if (speedSource() === "published") return data.variants.map(row => ({ ...row, ram: ram(row) }));
  return data.variants.filter(row => measuredBy.has(row.variant)).map(row => {
    const m = measuredBy.get(row.variant);
    return { ...row, size: m.file_gb, decode: m.decode, prefill: m.prefill, ram: ram(row) };
  });
}

// MMLU is always shown with one decimal, so 38.0 is never read as a rounded 38.3.
const pc = v => v == null ? v : Number(v).toFixed(1);
function pct(now, before) {
  const delta = 100 * (now - before) / before;
  if (delta === 0) return "0%";
  if (Math.abs(delta) < 0.01) return delta > 0 ? "<0.01% larger" : "<0.01% smaller";
  return (delta > 0 ? "+" : "") + delta.toFixed(Math.abs(delta) < 1 ? 2 : 0) + "%";
}

function node(tag, content, className) {
  const element = document.createElement(tag);
  element.textContent = content;
  if (className) element.className = className;
  return element;
}

async function load(url) {
  const response = await fetch(url);
  if (!response.ok) throw new Error("The requested evidence snapshot is unavailable.");
  return response;
}

function exclusions(row, thresholds) {
  const reasons = [];
  if (row.score == null) reasons.push("Missing MMLU score");
  for (const lim of limits) {
    const { field, title, unit, dir } = lim;
    if (field === "score" && row.score == null) continue;
    if (field === "ram") {
      if (isOpen(lim, thresholds.ram)) continue;
      if (row.ram == null) { reasons.push("Peak memory not measured on our Pi 5"); continue; }
    }
    if (row[field] == null) {
      reasons.push(`Missing ${title.toLowerCase()} measurement`);
    } else if (dir === "max" ? row[field] > thresholds[field] : row[field] < thresholds[field]) {
      reasons.push(`${title} ${row[field]} ${unit} ${dir === "max" ? "exceeds" : "is below"} ${thresholds[field]} ${unit}`);
    }
  }
  return reasons;
}

function ranking(a, b) {
  const diff = (b.score ?? -Infinity) - (a.score ?? -Infinity);
  if (diff) return diff;
  if (a.variant < b.variant) return -1;
  if (a.variant > b.variant) return 1;
  return 0;
}

function initializeLimits() {
  for (const { field, initial, dir, fixedMax } of limits) {
    const input = byId(field);
    const values = data.variants.map(row => row[field]).filter(Number.isFinite);
    input.max = fixedMax ?? Math.max(initial, Math.ceil(Math.max(...values)));
    const encoded = params.get(field);
    const open = dir === "max" ? Number(input.max) : 0;   // the variants page starts with no limits
    const value = encoded === null ? (VIEW === "variants" ? open : initial) : Number(encoded);
    if (encoded === "" || !Number.isFinite(value) || value < 0 || value > Number(input.max)
        || Math.abs(value * 10 - Math.round(value * 10)) > 1e-8) {
      throw new Error(`The bookmarked ${field} limit is outside this snapshot’s supported range.`);
    }
    input.value = value;
    input.addEventListener("input", () => { allRows = VIEW === "variants"; render(); });
  }
  byId("excluded").addEventListener("change", () => { allRows = VIEW === "variants"; render(); });
  if (measured) {
    const mode = params.get("speeds") ?? "published";
    if (!["published", "measured"].includes(mode)) throw new Error("Unknown speed source in the link.");
    byId(mode === "measured" ? "speeds-measured" : "speeds-published").checked = true;
    for (const id of ["speeds-published", "speeds-measured"]) {
      byId(id).addEventListener("change", () => { allRows = VIEW === "variants"; render(); });
    }
  } else if (params.get("speeds") === "measured") {
    throw new Error("The measured evidence for this link is unavailable.");
  }
  byId("show-all").addEventListener("click", () => { allRows = !allRows; render(); });
}

function showWinner(matches, byVariant, rows) {
  const winner = matches.find(row => row.variant === inspected) || matches[0];
  const picker = byId("variant-choice");
  picker.replaceChildren(...matches.map((row, i) => new Option(
    (i === 0 ? "Recommended · " : "") + row.model + " · " + row.quant + " · " + pc(row.score) + "% MMLU", row.variant)));
  if (winner) picker.value = winner.variant;
  inspected = winner && winner !== matches[0] ? winner.variant : null;
  byId("variant-picker").hidden = matches.length < 2;
  const mode = speedSource();
  const fields = [["MMLU accuracy", "score", "%"], ["Weight file", "size", " GB"],
    ["Generation", "decode", " tok/s"], ["Prompt", "prefill", " tok/s"], ["Peak memory", "ram", " GB"]];
  // Where a value comes from: our physical file (verified) or the published logical variant (inherited).
  const ours = field => field === "ram" || (mode === "measured" && field !== "score");
  byId("eligible-count").textContent = mode === "measured"
    ? `${matches.length} of ${rows.length} variants re-measured on our Pi 5 meet these limits`
    : `${matches.length} of ${rows.length} published variants meet these limits`;
  showDrift(winner);
  showFixes(winner, rows);
  byId("selected").textContent = winner ? winner.model : "No qualifying variant";
  byId("winner-evidence").hidden = !winner;
  byId("metrics").hidden = !winner;
  byId("winner-caption").textContent = "";
  byId("metrics").replaceChildren();
  byId("evidence").replaceChildren();
  if (winner) {
    const ties = matches.filter(row => row.score === winner.score).length;
    byId("winner-caption").textContent = winner.quant + (inspected ? " · Selected alternative" : " · Highest eligible MMLU accuracy") +
      (!inspected && ties > 1 ? ` (${ties} variants tied)` : "");
    for (const [label, field, suffix] of fields) {
      if (winner[field] == null) continue;
      const group = node("div", "");
      const value = node("dd", (field === "score" ? pc(winner[field]) : winner[field]) + suffix);
      value.append(node("span", ours(field) ? "our file" : "published", ours(field) ? "src verified" : "src inherited"));
      group.append(node("dt", label), value);
      byId("metrics").append(group);
    }
    const ids = winner.ids;
    byId("evidence").append(
      node("p", `Catalogue variant ID: ${winner.variant}. Original model label: ${winner.source_model}.`),
      node("p", `score_observations #${ids.score} · model_specifications #${ids.size} · inference_measurements #${ids.decode} (generation) and #${ids.prefill} (prompt).`),
      node("p", `Benchmark axis: ${data.axis}. Inference backend: ${data.backend}.`)
    );
    const m = measuredBy.get(winner.variant);
    const verified = fields.filter(([, f]) => winner[f] != null && ours(f)).map(([l]) => l.toLowerCase());
    const inherited = fields.filter(([, f]) => winner[f] != null && !ours(f)).map(([l]) => l.replace("accuracy", "").trim().toLowerCase().replace("mmlu", "MMLU"));
    byId("evidence").prepend(node("p", (verified.length
      ? `Verified on our physical file${m ? ` (SHA-256 ${m.file_sha256.slice(0, 12)}\u2026)` : ""}: ${verified.join(", ")}. `
      : "") + `Inherited from the published logical variant: ${inherited.join(", ")}` +
      (m && m.converted_from_q8_0 ? "; our file is a different physical file of the same variant, and its MMLU was not re-measured." : "."), "provenance-split"));
    if (m) {
      byId("evidence").append(node("p", `Our Pi 5 run: file ${m.file} (${m.file_gb} GB), SHA-256 ${m.file_sha256}` +
        `${m.converted_from_q8_0 ? ", converted from the Q8_0 file with llama-quantize" : ""}. ` +
        `${m.runs} kept runs, peak ${m.max_temp_c} °C, ${m.throttled_runs} throttled. ` +
        `${measured.setup.runtime}; ${measured.setup.command}.`));
    }
  } else {
    byId("winner-caption").textContent = "Nothing fits all of your limits.";
  }
  const ramNote = memoryNote(winner, rows, mode);
  const global = rows[0];
  const reasons = byVariant.get(global.variant);
  const scope = mode === "measured" ? "MMLU leader of the re-measured variants" : "Overall MMLU leader";
  byId("ram-note").textContent = ramNote;
  byId("ram-note").hidden = !ramNote;
  byId("baseline").textContent = (reasons.length
    ? `${scope} ${global.model} ${global.quant} (${pc(global.score)}%) is excluded. ${reasons.join(". ")}.`
    : `The ${scope.charAt(0).toLowerCase() + scope.slice(1)} also meets these limits.`);
}

// With a memory ceiling set: which variant would win on the other limits alone, and
// did our measured peak memory rule it out?
function memoryNote(winner, rows) {
  const ramLimit = limits.find(lim => lim.field === "ram");
  const t = Object.fromEntries(limits.map(({ field }) => [field, Number(byId(field).value)]));
  if (isOpen(ramLimit, t.ram)) return "";
  const loose = { ...t, ram: Number(byId("ram").max) };
  const without = rows.filter(row => exclusions(row, loose).length === 0)[0];
  if (!without || (winner && without.variant === winner.variant)) return "";
  if (without.ram != null && without.ram > t.ram) {
    return `Without the memory limit the answer would be ${without.model} ${without.quant} (${without.size} GB file), ` +
      `but it peaked at ${without.ram} GB of memory on our Pi 5, above your ${t.ram} GB.`;
  }
  if (without.ram == null) {
    return `Without the memory limit the answer would be ${without.model} ${without.quant}, but we have not measured its peak memory.`;
  }
  return "";
}

// What a model-name summary would show for the same limits, and whether that
// row is a real file. The summary keeps each model's smallest file, fastest speeds
// and best MMLU, which can come from different quantizations.
function showIdentity(summary, rows, matches, thresholds) {
  const box = byId("identity");
  box.replaceChildren();
  if (!summary) { box.hidden = true; return; }
  box.hidden = false;
  const files = rows.filter(row => row.model === summary.model);
  const fields = ["size", "decode", "prefill", "score"];
  const real = files.some(row => fields.every(f => row[f] === summary[f]));
  const scoreFiles = files.filter(row => row.score === summary.score);
  const witness = matches.find(row => row.model === summary.model && row.score === summary.score);
  box.append(node("h3", "A model-name summary would say"));
  box.append(node("p", `${summary.model}: ${pc(summary.score)}% MMLU, ${summary.size} GB, ${summary.decode} tok/s generation, ${summary.prefill} tok/s prompt.`, "claim"));
  const verdict = [];
  verdict.push(real ? "One file has all four of these values." : "No single file has all four of these values.");
  if (witness) {
    verdict.push(`The ${pc(summary.score)}% file (${witness.quant}) meets your limits.`);
    box.className = "id-ok";
  } else {
    const lower = text => text.charAt(0).toLowerCase() + text.slice(1);
    const why = scoreFiles.map(row => `${row.quant} (${exclusions(row, thresholds).map(lower).join("; ")})`);
    verdict.push(`The ${pc(summary.score)}% score belongs to ${why.join(" and ")}, ${scoreFiles.length > 1 ? "so none of them fits" : "so that file breaks"} your limits.`);
    box.className = "id-bad";
  }
  box.append(node("p", verdict.join(" ")));
}

// When nothing fits: for each limit you set, the smallest change to that limit
// alone that gives a file, and what the answer would then be. Deterministic.
function showFixes(winner, rows) {
  const box = byId("fixes");
  box.replaceChildren();
  box.hidden = !!winner;
  if (winner) return;
  const t = Object.fromEntries(limits.map(({ field }) => [field, Number(byId(field).value)]));
  const fixes = [];
  for (const lim of limits.filter(l => !isOpen(l, t[l.field]))) {
    const { field, title, unit, dir } = lim;
    const slider = byId(field);
    const loose = { ...t, [field]: dir === "max" ? Number(slider.max) : 0 };
    const cands = rows.filter(row => exclusions(row, loose).length === 0);
    if (!cands.length) continue;
    const values = cands.map(row => row[field]).filter(Number.isFinite);
    if (!values.length) {   // only files without a measured value would fit: drop the limit
      fixes.push({ text: `Remove the ${title.toLowerCase()} limit`, best: cands[0], apply: () => { slider.value = slider.max; } });
      continue;
    }
    const needed = dir === "max" ? Math.ceil(Math.min(...values) * 10) / 10 : Math.floor(Math.max(...values) * 10) / 10;
    const best = cands.find(row => row[field] != null && (dir === "max" ? row[field] <= needed : row[field] >= needed));
    if (!best) continue;
    fixes.push({ text: `${dir === "max" ? "Raise" : "Lower"} ${title === "MMLU" ? title : title.toLowerCase()} to ${needed}${unit === "%" ? "%" : " " + unit}`, best,
      apply: () => { slider.value = needed; } });
  }
  if (speedSource() === "measured") {
    const pub = data.variants.map(row => ({ ...row, ram: measuredBy.get(row.variant)?.peak_rss_gb ?? null }))
      .filter(row => exclusions(row, t).length === 0);
    if (pub.length) fixes.push({ text: "Use the published speeds (all 128 variants)", best: pub[0],
      apply: () => { byId("speeds-published").checked = true; } });
  }
  if (!fixes.length) {
    box.append(node("p", "No single change gives a file. Clear some limits and add them back one at a time."));
    const clear = node("button", "Clear all limits");
    clear.type = "button";
    clear.addEventListener("click", () => {
      for (const lim of limits) byId(lim.field).value = lim.dir === "max" ? byId(lim.field).max : 0;
      render();
    });
    box.append(clear);
    return;
  }
  box.append(node("p", "The smallest single change that gives a file:"));
  const list = node("ul", "");
  for (const fix of fixes) {
    const button = node("button", `${fix.text} \u2192 ${fix.best.model} ${fix.best.quant} (${pc(fix.best.score)}% MMLU)`);
    button.type = "button";
    button.addEventListener("click", () => { fix.apply(); allRows = VIEW === "variants"; render(); });
    const item = node("li", "");
    item.append(button);
    list.append(item);
  }
  box.append(list);
}

// Published vs measured for the selected variant, when we re-measured it.
function showDrift(winner) {
  const box = byId("drift");
  const m = winner && measuredBy.get(winner.variant);
  box.hidden = !m;
  box.replaceChildren();
  if (!m) return;
  const pub = data.variants.find(row => row.variant === winner.variant);
  box.append(node("h3", "Published vs. our Pi 5"));
  const table = node("table", "");
  const head = node("tr", "");
  for (const h of ["", "Published variant", "Our file on our Pi 5", "Change"]) head.append(node("th", h));
  table.append(head);
  for (const [label, field, ours] of [["File GB", "size", "file_gb"], ["Generation tok/s", "decode", "decode"], ["Prompt tok/s", "prefill", "prefill"]]) {
    const tr = node("tr", "");
    const sd = m[ours + "_sd"];
    tr.append(node("th", label), node("td", String(pub[field])),
      node("td", sd == null ? String(m[ours]) : `${m[ours]} ± ${sd}`), node("td", pct(m[ours], pub[field])));
    table.append(tr);
  }
  box.append(table);
  const note = `${m.runs} throughput runs (mean ± SD) on ${measured.setup.measured_on}` +
    (m.peak_rss_gb ? `; separate peak-memory run: ${m.peak_rss_gb} GB` : "") +
    (m.converted_from_q8_0 ? ". Our file was converted from the Q8_0 release." : ".");
  box.append(node("p", note));
}

function showTable(rows, byVariant, includeExcluded) {
  const table = document.createDocumentFragment();
  const shown = allRows ? rows : rows.slice(0, 8);
  byId("table-count").textContent = `${shown.length} of ${rows.length} rows shown`;
  byId("eligibility-column").hidden = !includeExcluded;
  byId("ours-column").hidden = !measured;
  byId("ours-column").innerHTML = speedSource() === "measured" ? "Published<br>generation" : "Our Pi 5<br>generation";
  for (const row of shown) {
    const tr = node("tr", "");
    const model = node("td", "");
    model.append(node("span", row.model, "model"), node("span", row.quant, "quant"));
    tr.append(model);
    for (const field of ["score", "size", "decode", "prefill"]) tr.append(node("td", field === "score" && row[field] != null ? pc(row[field]) : row[field] ?? "Missing"));
    if (measured) {
      const m = measuredBy.get(row.variant);
      const pub = speedSource() === "measured" && m ? data.variants.find(r => r.variant === row.variant) : null;
      tr.append(node("td", !m ? "" : pub ? `published ${pub.decode}` : `${m.decode} (${pct(m.decode, row.decode)})`, "ours"));
    }
    if (includeExcluded) tr.append(node("td", byVariant.get(row.variant).join(". ") || "Eligible"));
    table.append(tr);
  }
  byId("rows").replaceChildren(table);
  byId("show-all").hidden = VIEW === "variants" || rows.length <= 8;
  byId("show-all").textContent = allRows ? "Show first 8 rows" : `Show all ${rows.length} rows`;
}

function render() {
  const thresholds = {};
  const bookmark = new URL(location.pathname, location.origin);
  bookmark.searchParams.set("rule", "1");
  bookmark.searchParams.set("snapshot", digest);
  if (measured) {
    bookmark.searchParams.set("measured", measuredDigest);
    bookmark.searchParams.set("speeds", speedSource());
  }
  const rows = activeRows();
  byId("speeds-note").hidden = speedSource() !== "measured";
  for (const lim of limits) {
    const { field, unit } = lim;
    thresholds[field] = Number(byId(field).value);
    byId(field + "-value").value = isOpen(lim, thresholds[field]) ? "no limit" : `${thresholds[field]} ${unit}`;
    bookmark.searchParams.set(field, thresholds[field]);
  }
  byId("bookmark").href = bookmark;
  const toVariants = new URL(bookmark); toVariants.pathname = "/variants";
  byId("see-variants").href = toVariants;
  if (VIEW === "variants") {
    const set = limits.filter(lim => !isOpen(lim, thresholds[lim.field]))
      .map(({ field, unit, title, dir }) => `${title} ${dir === "max" ? "≤" : "≥"} ${thresholds[field]} ${unit}`);
    const where = speedSource() === "measured" ? "Our Pi 5 speeds. " : "";
    byId("variant-limits").replaceChildren(where + (set.length ? `Limits: ${set.join(", ")}. ` : "No limits, every variant shown. "));
    if (set.length || where) {
      const clear = node("a", "Show all variants"); clear.href = "/variants";
      byId("variant-limits").append(clear);
    }
  }
  if (!hasAnswer) return;
  const reasons = new Map(rows.map(row => [row.variant, exclusions(row, thresholds)]));
  const matches = rows.filter(row => reasons.get(row.variant).length === 0);
  const summaries = new Map();
  for (const row of rows) {
    if (![row.size, row.prefill, row.decode, row.score].every(Number.isFinite)) continue;
    const summary = summaries.get(row.model);
    if (!summary) {
      summaries.set(row.model, { ...row, variant: row.model });
      continue;
    }
    summary.size = Math.min(summary.size, row.size);
    for (const field of ["score", "prefill", "decode"]) summary[field] = Math.max(summary[field], row[field]);
    if (row.ram != null) summary.ram = summary.ram == null ? row.ram : Math.min(summary.ram, row.ram);
  }
  const optimistic = [...summaries.values()].filter(row => !exclusions(row, thresholds).length).sort(ranking)[0];
  showIdentity(optimistic, rows, matches, thresholds);
  showWinner(matches, reasons, rows);
  if (inspected) bookmark.searchParams.set("variant", inspected);
  byId("bookmark").href = bookmark;
  history.replaceState(null, "", bookmark);
  const includeExcluded = byId("excluded").checked;
  showTable(includeExcluded ? rows : matches, reasons, includeExcluded);
}

// Plain-English request -> limits. The server's language model (or its fallback
// rules) only reads the sentence; the answer is still the lookup above.
function revealAnswer() {
  byId("finder").hidden = false;
  const answer = byId("answer");
  answer.focus({preventScroll:true});
  answer.scrollIntoView({block:"start", behavior:matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth"});
}

async function ask(event) {
  event.preventDefault();
  const text = byId("ask-text").value.trim();
  const box = byId("ask-result");
  if (!text || byId("ask-button").disabled) return;
  byId("ask-button").disabled = true;
  byId("limits").inert = byId("addons").inert = true;
  byId("ask-text").readOnly = true;
  byId("request-status").textContent = "Reading your request…";
  byId("ask").setAttribute("aria-busy", "true");
  byId("finder").hidden = true;
  box.hidden = true;
  try {
    const response = await fetch("/pi/parse", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text }) });
    if (!response.ok) throw new Error("The request reader is unavailable on this server.");
    const read = await response.json();
    const chips = [];
    for (const { field, unit, title, dir } of limits) {   // unstated limit = no limit
      const input = byId(field);
      let value = read[field];
      if (value == null) {
        value = dir === "max" ? Number(input.max) : 0;
      } else {
        const clipped = Math.min(value, Number(input.max));
        chips.push(`${title} ${dir === "max" ? "≤" : "≥"} ${value} ${unit}` + (clipped !== value ? ` (slider max ${input.max})` : ""));
        value = clipped;
      }
      input.value = Math.round(value * 10) / 10;
    }
    if (measured) {   // each request is read fresh: no speed source stated means published
      byId(read.speeds === "measured" ? "speeds-measured" : "speeds-published").checked = true;
    }
    chips.push(measured ? `${speedSource() === "measured" ? "Our Pi 5" : "Published"} speeds` : "Published speeds");
    inspected = null;
    hasAnswer = true;
    allRows = VIEW === "variants";
    render();
    const list = node("ul", "", "chips");
    for (const chip of chips) list.append(node("li", chip));
    const who = read.parser === "rules" ? "simple rules" : read.parser;
    const notes = [];
    if (read.task) notes.push(node("p", `“${read.task}”: this snapshot has one accuracy score for Pi variants, MMLU (general knowledge), so the ranking cannot use it. It ranks by MMLU.`, "warn"));
    const none = limits.every(({ field }) => read[field] == null);
    if (none) {
      notes.push(requestHelp());
    } else {
      const tips = [];
      if (read.size == null && read.ram == null) tips.push("no storage or memory limit, so any file size counts");
      if (read.decode == null && read.prefill == null) tips.push("no speed floor, so very slow files count too");
      if (tips.length) notes.push(node("p", `Note: ${tips.join("; ")}. Add one with the chips above.`));
      if (byId("selected").textContent === "No qualifying variant")
        notes.push(node("p", "Nothing fits all of these. Under the answer you can apply the smallest change that gives a file.", "warn"));
    }
    const extra = [read.note, ...(read.assumptions ?? [])].filter(Boolean).join("; ");
    notes.push(node("p", `Read by ${who}${extra ? ` (${extra})` : ""}. The answer comes from the lookup, not the language model; adjust the sliders to correct it.`));
    box.replaceChildren(list, ...notes);
    box.hidden = false;
    byId("request-status").textContent = "";
    revealAnswer();
  } catch (error) {
    byId("request-status").textContent = error instanceof TypeError ? "Connection failed. Retry or use the sliders." : error.message;
    return;
  } finally {
    byId("ask-button").disabled = false;
    byId("ask").removeAttribute("aria-busy");
    byId("ask-text").readOnly = false;
    byId("limits").inert = byId("addons").inert = false;
  }
}

// Shown when a request gives no limit at all: what to say, and prompts that work.
function requestHelp() {
  const help = node("div", "", "help");
  help.append(node("p", "I could not find a limit in that. Give a number for what matters to you: storage (\u201c2 GB for the model\u201d), memory (\u201c4 GB of RAM\u201d), speed (\u201cat least 10 tokens per second\u201d) or accuracy (\u201cat least 35% MMLU\u201d). For example:", "warn"));
  const list = node("ul", "");
  for (const prompt of GOOD_PROMPTS) {
    const button = node("button", prompt);
    button.type = "button";
    button.addEventListener("click", () => { byId("ask-text").value = prompt; byId("ask").requestSubmit(); });
    const item = node("li", "");
    item.append(button);
    list.append(item);
  }
  help.append(list);
  return help;
}

// Plain SHA-256 for pages served over http on a non-localhost address, where
// browsers withhold crypto.subtle. Returns an ArrayBuffer like subtle.digest.
function sha256(buffer) {
  const K = new Uint32Array([0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,0xd807aa98,0x12835b01,0x243185be,0x550c7dc3,0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,0x06ca6351,0x14292967,0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,0x19a4c116,0x1e376c08,0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2]);
  const H = new Uint32Array([0x6a09e667,0xbb67ae85,0x3c6ef372,0xa54ff53a,0x510e527f,0x9b05688c,0x1f83d9ab,0x5be0cd19]);
  const src = new Uint8Array(buffer), n = src.length;
  const total = Math.ceil((n + 9) / 64) * 64;
  const msg = new Uint8Array(total);
  msg.set(src); msg[n] = 0x80;
  const view = new DataView(msg.buffer);
  view.setUint32(total - 8, Math.floor(n / 0x20000000)); view.setUint32(total - 4, (n * 8) >>> 0);
  const W = new Uint32Array(64);
  const rotr = (x, r) => (x >>> r) | (x << (32 - r));
  for (let off = 0; off < total; off += 64) {
    for (let i = 0; i < 16; i++) W[i] = view.getUint32(off + i * 4);
    for (let i = 16; i < 64; i++) {
      const s0 = rotr(W[i-15], 7) ^ rotr(W[i-15], 18) ^ (W[i-15] >>> 3);
      const s1 = rotr(W[i-2], 17) ^ rotr(W[i-2], 19) ^ (W[i-2] >>> 10);
      W[i] = (W[i-16] + s0 + W[i-7] + s1) >>> 0;
    }
    let [a, b, c, d, e, f, g, h] = H;
    for (let i = 0; i < 64; i++) {
      const t1 = (h + (rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25)) + ((e & f) ^ (~e & g)) + K[i] + W[i]) >>> 0;
      const t2 = ((rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22)) + ((a & b) ^ (a & c) ^ (b & c))) >>> 0;
      h = g; g = f; f = e; e = (d + t1) >>> 0; d = c; c = b; b = a; a = (t1 + t2) >>> 0;
    }
    H[0] += a; H[1] += b; H[2] += c; H[3] += d; H[4] += e; H[5] += f; H[6] += g; H[7] += h;
  }
  const out = new DataView(new ArrayBuffer(32));
  H.forEach((v, i) => out.setUint32(i * 4, v));
  return out.buffer;
}

// Fetch <kind>-<digest>.json and check its SHA-256 before parsing.
async function verified(kind, expected, label) {
  if (!/^[a-f0-9]{64}$/.test(expected)) throw new Error(`Invalid ${kind} identifier.`);
  const bytes = await (await load(`${kind}-${expected}.json`)).arrayBuffer();
  const hash = globalThis.crypto?.subtle ? await crypto.subtle.digest("SHA-256", bytes) : sha256(bytes);
  const actual = Array.from(new Uint8Array(hash), value => value.toString(16).padStart(2, "0")).join("");
  if (actual !== expected) throw new Error(`${label} failed its SHA-256 integrity check.`);
  return JSON.parse(new TextDecoder().decode(bytes));
}

async function main() {
  if (params.has("rule") && params.get("rule") !== "1") {
    throw new Error("This ranking rule is unavailable.");
  }
  digest = params.get("snapshot");
  measuredDigest = params.get("measured");
  if (digest === null || measuredDigest === null) {
    // Links made before measured rows existed still open: they get the measured rows
    // only if current.json pins them to the same published snapshot.
    const current = await (await load("current.json")).json();
    if (digest === null) digest = current.snapshot;
    if (measuredDigest === null && current.snapshot === digest) measuredDigest = current.measured ?? null;
  }
  data = await verified("snapshot", digest, "The snapshot");
  if (data.format !== 1) throw new Error("This snapshot uses an unsupported format.");
  data.variants.sort(ranking);
  if (measuredDigest !== null) {
    measured = await verified("measured", measuredDigest, "The measured evidence");
    if (measured.format !== 1 || measured.published_snapshot !== digest) {
      throw new Error("The measured evidence does not belong to this snapshot.");
    }
    measuredBy = new Map(measured.variants.map(row => [row.variant, row]));
    byId("speeds").hidden = false;
    byId("speeds-count").textContent = measured.variants.length;
    byId("ram-count").textContent = measured.variants.filter(row => row.peak_rss_gb != null).length;
    byId("measured-setup").textContent = `Our measurements: ${measured.setup.device}; ${measured.setup.os}; ` +
      `${measured.setup.runtime}; ${measured.setup.command}; ${measured.setup.protocol}; ${measured.setup.cooling}. ` +
      `Measured ${measured.setup.measured_on}. Measured-evidence SHA-256 ${measuredDigest}.`;
  }
  initializeLimits();
  byId("limits").inert = byId("ask").inert = byId("addons").inert = false;
  byId("limits").addEventListener("input", () => { byId("ask-result").hidden = true; });
  byId("limits").addEventListener("submit", event => {
    event.preventDefault();
    inspected = null;
    hasAnswer = true;
    byId("request-status").textContent = "";
    byId("ask-result").hidden = true;
    render();
    revealAnswer();
  });
  byId("variant-choice").addEventListener("change", event => {
    inspected = event.target.value;
    render();
  });
  byId("ask").addEventListener("submit", ask);
  for (const chip of document.querySelectorAll("#addons .chip[data-add]")) {
    chip.addEventListener("click", () => {
      const input = byId("ask-text");
      const text = input.value.trim().replace(/[.,;\s]+$/, "");
      if (!text.toLowerCase().includes(chip.dataset.add.toLowerCase())) input.value = text ? `${text}, ${chip.dataset.add}` : chip.dataset.add;
      byId("ask").requestSubmit();
    });
  }
  byId("reset-example").addEventListener("click", () => { byId("ask-text").value = EXAMPLE; byId("ask").requestSubmit(); });
  const source = data.source;
  const complete = data.variants.filter(row => ["size", "prefill", "decode", "score"].every(k => Number.isFinite(row[k])));
  byId("coverage").textContent = `${data.variants.length} variants across ${new Set(data.variants.map(r => r.model)).size} model IDs have reported Pi throughput. ${complete.length} have both speeds, weight size and MMLU accuracy. A missing required value excludes a variant. This snapshot has no energy measurements for this lookup.`;
  byId("source").textContent = source.publisher;
  byId("source").href = source.url;
  const raw = byId("raw-source");
  const firstScore = data.variants.find(row => row.source_file);
  if (firstScore) {
    const file = firstScore.source_file.split("/").map(encodeURIComponent).join("/");
    raw.href = `${source.url}/blob/${source.revision}/${file}`;
  } else {
    raw.hidden = true;
  }
  byId("source-date").textContent = `Retrieved ${source.retrieved_at.slice(0, 10)} · Source revision ${source.revision}`;
  byId("export-digest").textContent = digest;
  byId("database-digest").textContent = data.database_sha256;
  render();
  byId("status").hidden = true;
  byId("finder").hidden = !hasAnswer;
}

main().catch(error => {
  byId("finder").hidden = true;
  byId("status").textContent = error.message + " ";
  const reset = node("a", "Open the current snapshot with default limits.");
  reset.href = location.pathname;
  byId("status").append(reset);
});
