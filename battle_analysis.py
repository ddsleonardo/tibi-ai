"""
Generate a character-specific battle-analysis dashboard from damage.csv.

Usage:
    python battle_analysis.py <video_path> [--output-dir output/<video>/]

Writes a single self-contained (no-CDN) dashboard to
output/<video>/battle_analysis/summary.html:

  * a character selector (one view per player)
  * per-character stat tiles, damage attribution, damage per source,
    damage per creature, and critical-hit rates
  * a global loot section

All data is embedded as JSON and rendered client-side with vanilla JS,
styled to match the tibi-ai combat-log look (warm paper/ink, monospace
data, spell=blue / rune=amber / unknown=gray, light + dark themes).
"""

import argparse
import json
from pathlib import Path

import pandas as pd

DAMAGE_RUNES = {
    "great fireball", "avalanche", "stone shower",
    "thunderstorm", "sudden death",
}


# ---------------------------------------------------------------------------
# Spell name mapping
# ---------------------------------------------------------------------------

def _load_spell_name_map(spells_path: Path) -> dict[str, str]:
    """Return {words: name} from spells.json. Empty dict if file missing."""
    if not spells_path.exists():
        return {}
    with open(spells_path) as f:
        spells = json.load(f)
    return {s["words"]: s["name"] for s in spells if s.get("words") and s.get("name")}


def _apply_spell_names(df: pd.DataFrame, spell_name_map: dict[str, str]) -> pd.DataFrame:
    """Replace spell words in the source column with their proper spell names."""
    if not spell_name_map:
        return df
    df = df.copy()

    def _map(s):
        if not isinstance(s, str):
            return s
        if s in spell_name_map:
            return spell_name_map[s]
        if s.lower() in DAMAGE_RUNES:
            return s.title()
        return s

    df["source"] = df["source"].apply(_map)
    return df


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _duration_str(start: str, end: str) -> str:
    """Convert two HH:MM:SS game_time strings to a duration string."""
    def to_sec(t: str) -> int:
        parts = t.split(":")
        if len(parts) == 3:
            return int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2])
        return int(parts[0]) * 60 + int(parts[1])
    delta = to_sec(end) - to_sec(start)
    if delta < 0:
        delta += 86400
    h, rem = divmod(delta, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}h {m}m {s}s"
    return f"{m}m {s}s"


def _is_unknown(name) -> bool:
    """True for the unattributed bucket (NaN, empty, or the '(unknown)' literal)."""
    if not isinstance(name, str):
        return True
    n = name.strip()
    return n == "" or n == "(unknown)"


def _source_type(name, words) -> str:
    """Classify a source as 'rune' or 'spell' (runes named in DAMAGE_RUNES)."""
    for v in (words, name):
        if isinstance(v, str) and v.strip().lower() in DAMAGE_RUNES:
            return "rune"
    return "spell"


def _filter_damage(df: pd.DataFrame) -> pd.DataFrame:
    """Rows suitable for damage-distribution analysis: sourced (known spell/rune),
    non-kill, no charm procs."""
    mask = (
        ~df["source"].apply(_is_unknown) &
        ~df["kill"].astype(bool) &
        df["charms"].isna()
    )
    return df[mask].copy()


def _agg_amount(data: pd.DataFrame, by: str) -> pd.DataFrame:
    stats = (data.groupby(by)["amount"]
             .agg(count="count", mean="mean", std="std", min="min", max="max", median="median")
             .reset_index()
             .sort_values("mean", ascending=False))
    stats["std"] = stats["std"].fillna(0.0)
    return stats


# ---------------------------------------------------------------------------
# Per-player payload
# ---------------------------------------------------------------------------

def _attribution_items(df: pd.DataFrame) -> list[dict]:
    """# of damage instances per source (all hits), bucketing unattributed as
    'unknown'. Returns items sorted by count desc."""
    tmp = df.copy()
    tmp["src"] = tmp["source"].where(~tmp["source"].apply(_is_unknown), other="unknown")
    words_map = tmp.drop_duplicates("src").set_index("src")["source_words"].to_dict()
    items = []
    for src, grp in tmp.groupby("src"):
        if src == "unknown":
            t = "unknown"
        else:
            t = _source_type(src, words_map.get(src))
        items.append({"name": src, "type": t, "count": int(len(grp))})
    return sorted(items, key=lambda x: -x["count"])


def _dist_items(stats: pd.DataFrame, key: str, kind: str,
                words_lookup: dict | None = None) -> list[dict]:
    items = []
    for _, r in stats.iterrows():
        name = r[key]
        if kind == "creature":
            t = "creature"
        else:
            t = _source_type(name, (words_lookup or {}).get(name))
        items.append({
            "name": str(name), "type": t,
            "mean": round(float(r["mean"]), 1),
            "std": round(float(r["std"]), 1),
            "min": int(r["min"]), "max": int(r["max"]),
            "count": int(r["count"]),
        })
    return items


def _rate_items(data: pd.DataFrame, by: str, kind: str,
                words_lookup: dict | None = None) -> list[dict]:
    grp = data.groupby(by)["critical"].agg(rate="mean", count="count").reset_index()
    grp = grp.sort_values("rate", ascending=False)
    items = []
    for _, r in grp.iterrows():
        name = r[by]
        if kind == "creature":
            t = "creature"
        else:
            t = _source_type(name, (words_lookup or {}).get(name))
        items.append({"name": str(name), "type": t,
                      "rate": round(float(r["rate"]), 4), "count": int(r["count"])})
    return items


def build_player_payload(df: pd.DataFrame) -> dict:
    """Build the full widget payload for one player's damage rows."""
    df = df.copy()
    df["critical"] = df["critical"].astype(bool)
    words_lookup = df.drop_duplicates("source").set_index("source")["source_words"].to_dict()

    hits = len(df)
    known = df[~df["source"].apply(_is_unknown)]
    total_damage = int(df["amount"].sum())
    casts = int(df["damage_id"].nunique())
    attributed_pct = (len(known) / hits) if hits else 0.0

    filt = _filter_damage(df)
    crit_rate = float(filt["critical"].mean()) if len(filt) else 0.0

    tiles = [
        {"k": "damage instances", "v": f"{hits:,}"},
        {"k": "total damage",     "v": f"{total_damage:,}"},
        {"k": "attributed",       "v": f"{attributed_pct * 100:.1f}%"},
        {"k": "casts",            "v": f"{casts:,}"},
        {"k": "crit rate",        "v": f"{crit_rate * 100:.1f}%"},
        {"k": "sources used",     "v": f"{filt['source'].nunique()}"},
    ]

    widgets = [
        {
            "kind": "count", "title": "Damage attribution",
            "note": "Every damage instance tagged with its most likely source. "
                    "Runes are only attributable for the main character.",
            "items": _attribution_items(df),
        },
        {
            "kind": "dist", "title": "Damage per source", "unit": "dmg / hit",
            "note": "Mean ± std of individual hits, per spell/rune. "
                    "Sourced, non-kill, non-charm hits.",
            "items": _dist_items(_agg_amount(filt, "source"), "source", "source", words_lookup),
        },
        {
            "kind": "rate", "title": "Crit rate per source",
            "note": "Share of sourced hits that critically hit.",
            "items": _rate_items(filt, "source", "source", words_lookup),
        },
        {
            "kind": "dist", "title": "Damage per creature", "unit": "dmg / hit",
            "note": "Mean ± std of individual hits, per target creature.",
            "items": _dist_items(_agg_amount(filt, "creature"), "creature", "creature"),
        },
        {
            "kind": "rate", "title": "Crit rate per creature",
            "note": "Share of sourced hits against each creature that critically hit.",
            "items": _rate_items(filt, "creature", "creature"),
        },
    ]
    # Drop empty widgets (e.g. a player with no sourced hits).
    widgets = [w for w in widgets if w["items"]]
    return {"tiles": tiles, "widgets": widgets}


# ---------------------------------------------------------------------------
# Loot (global)
# ---------------------------------------------------------------------------

def build_loot_payload(loot_df: pd.DataFrame | None) -> list[dict]:
    if loot_df is None or loot_df.empty:
        return []
    out = []
    kills_per_creature = loot_df.drop_duplicates("loot_id")["creature"].value_counts()
    for creature, kills in kills_per_creature.items():
        rows = loot_df[loot_df["creature"] == creature]
        agg = (rows.groupby("item")
               .agg(drops=("loot_id", "nunique"), avg_count=("count", "mean"),
                    total=("count", "sum"))
               .reset_index())
        agg["drop_rate"] = agg["drops"] / kills
        agg = agg.sort_values(["drop_rate", "total"], ascending=False)
        items = [{
            "item": r["item"], "drops": int(r["drops"]),
            "drop_rate": round(float(r["drop_rate"]) * 100, 1),
            "avg_count": round(float(r["avg_count"]), 2),
            "total": int(r["total"]),
        } for _, r in agg.iterrows()]
        out.append({"creature": creature, "kills": int(kills), "items": items})
    return out


# ---------------------------------------------------------------------------
# Dashboard assembly
# ---------------------------------------------------------------------------

def build_dashboard(payload: dict) -> str:
    data_json = json.dumps(payload, ensure_ascii=False)
    return _DASHBOARD_TEMPLATE.replace("/*__DATA__*/null", data_json)


_DASHBOARD_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Battle Analysis</title>
<style>
  :root {
    --paper:#f4f2ec; --surface:#fbfaf6; --ink:#17150f; --ink-soft:#57544a;
    --ink-faint:#8f8b7e; --rule:#e2dfd4; --track:#eae7dd;
    --spell:#2a78d6; --rune:#eb6834; --unknown:#a9a496; --creature:#1baf7a;
    --shadow:0 1px 2px rgba(20,18,10,.05),0 4px 18px rgba(20,18,10,.05);
    --mono:ui-monospace,"SF Mono","SFMono-Regular","DejaVu Sans Mono",Menlo,Consolas,monospace;
    --sans:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;
  }
  @media (prefers-color-scheme:dark){:root{
    --paper:#14140f; --surface:#1d1c16; --ink:#f3f1e8; --ink-soft:#b3af9f;
    --ink-faint:#7c786b; --rule:#2c2b23; --track:#26251d;
    --spell:#3987e5; --rune:#ef7a4b; --unknown:#6f6b5d; --creature:#199e70;
    --shadow:0 1px 2px rgba(0,0,0,.3),0 4px 20px rgba(0,0,0,.35);
  }}
  :root[data-theme="light"]{
    --paper:#f4f2ec; --surface:#fbfaf6; --ink:#17150f; --ink-soft:#57544a;
    --ink-faint:#8f8b7e; --rule:#e2dfd4; --track:#eae7dd;
    --spell:#2a78d6; --rune:#eb6834; --unknown:#a9a496; --creature:#1baf7a;
    --shadow:0 1px 2px rgba(20,18,10,.05),0 4px 18px rgba(20,18,10,.05);
  }
  :root[data-theme="dark"]{
    --paper:#14140f; --surface:#1d1c16; --ink:#f3f1e8; --ink-soft:#b3af9f;
    --ink-faint:#7c786b; --rule:#2c2b23; --track:#26251d;
    --spell:#3987e5; --rune:#ef7a4b; --unknown:#6f6b5d; --creature:#199e70;
    --shadow:0 1px 2px rgba(0,0,0,.3),0 4px 20px rgba(0,0,0,.35);
  }
  *{box-sizing:border-box;}
  body{margin:0;background:var(--paper);color:var(--ink);font-family:var(--sans);
    line-height:1.5;-webkit-font-smoothing:antialiased;}
  .wrap{max-width:1080px;margin:0 auto;padding:40px 24px 80px;}

  .topbar{display:flex;align-items:flex-start;justify-content:space-between;gap:16px;flex-wrap:wrap;}
  .eyebrow{font-family:var(--mono);font-size:12px;letter-spacing:.12em;text-transform:uppercase;
    color:var(--ink-faint);margin:0 0 10px;}
  h1{font-size:clamp(24px,3.4vw,34px);line-height:1.1;margin:0 0 8px;letter-spacing:-.02em;
    font-weight:650;text-wrap:balance;}
  .meta{font-family:var(--mono);font-size:13px;color:var(--ink-soft);margin:0;}
  .theme-btn{font-family:var(--mono);font-size:12px;color:var(--ink-soft);background:var(--surface);
    border:1px solid var(--rule);border-radius:8px;padding:7px 12px;cursor:pointer;white-space:nowrap;}
  .theme-btn:hover{color:var(--ink);}

  .tabs{display:flex;gap:6px;flex-wrap:wrap;margin:28px 0 24px;padding:5px;background:var(--track);
    border-radius:12px;width:fit-content;max-width:100%;}
  .tab{font-family:var(--sans);font-size:14.5px;font-weight:550;color:var(--ink-soft);
    background:transparent;border:0;border-radius:8px;padding:9px 18px;cursor:pointer;white-space:nowrap;}
  .tab[aria-selected="true"]{background:var(--surface);color:var(--ink);box-shadow:var(--shadow);}

  .tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin-bottom:26px;}
  .tile{background:var(--surface);border:1px solid var(--rule);border-radius:12px;padding:16px 18px;
    box-shadow:var(--shadow);}
  .tile .n{font-family:var(--mono);font-size:26px;font-weight:600;font-variant-numeric:tabular-nums;
    letter-spacing:-.01em;line-height:1.1;}
  .tile .k{font-size:11.5px;color:var(--ink-faint);text-transform:uppercase;letter-spacing:.06em;margin-top:6px;}

  .grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(440px,1fr));gap:20px;}
  @media (max-width:520px){.grid{grid-template-columns:1fr;}}
  .card{background:var(--surface);border:1px solid var(--rule);border-radius:14px;
    padding:20px 22px 22px;box-shadow:var(--shadow);}
  .card h2{font-size:16.5px;margin:0 0 3px;letter-spacing:-.01em;font-weight:640;}
  .card .cnote{font-size:12.5px;color:var(--ink-faint);margin:0 0 16px;max-width:52ch;}

  .chart{display:grid;grid-template-columns:max-content 1fr max-content;gap:7px 12px;align-items:center;}
  .row-label{font-family:var(--mono);font-size:12.5px;text-align:right;color:var(--ink);
    white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:190px;}
  .track{position:relative;height:18px;background:var(--track);border-radius:5px;}
  .fill{position:absolute;left:0;top:0;bottom:0;border-radius:5px;min-width:3px;transition:filter .12s ease;}
  .fill.spell{background:var(--spell);} .fill.rune{background:var(--rune);}
  .fill.unknown{background:var(--unknown);} .fill.creature{background:var(--creature);}
  .whisker{position:absolute;top:50%;height:1.5px;background:var(--ink-soft);opacity:.7;transform:translateY(-50%);}
  .whisker::before,.whisker::after{content:"";position:absolute;top:-3px;height:7px;width:1.5px;background:var(--ink-soft);}
  .whisker::before{left:0;} .whisker::after{right:0;}
  .track:hover .fill{filter:brightness(1.08) saturate(1.05);}
  .row-val{font-family:var(--mono);font-size:12.5px;font-variant-numeric:tabular-nums;
    color:var(--ink-soft);text-align:right;white-space:nowrap;}
  .row-val .sub{color:var(--ink-faint);font-size:10.5px;margin-left:6px;}
  .row{display:contents;}

  .legend{display:flex;gap:16px;flex-wrap:wrap;margin-top:18px;padding-top:14px;
    border-top:1px solid var(--rule);font-size:12.5px;color:var(--ink-soft);}
  .legend span{display:inline-flex;align-items:center;gap:6px;}
  .sw{width:11px;height:11px;border-radius:3px;}
  .sw.spell{background:var(--spell);} .sw.rune{background:var(--rune);}
  .sw.unknown{background:var(--unknown);} .sw.creature{background:var(--creature);}

  .section-title{font-family:var(--mono);font-size:12px;letter-spacing:.12em;text-transform:uppercase;
    color:var(--ink-faint);margin:44px 0 16px;padding-bottom:8px;border-bottom:1px solid var(--rule);}
  .loot-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:18px;}
  table{border-collapse:collapse;width:100%;font-family:var(--mono);font-size:12px;}
  th,td{text-align:left;padding:5px 8px;border-bottom:1px solid var(--rule);white-space:nowrap;}
  th{color:var(--ink-faint);text-transform:uppercase;letter-spacing:.05em;font-size:10.5px;font-weight:600;}
  td{color:var(--ink-soft);font-variant-numeric:tabular-nums;}
  td:first-child{color:var(--ink);}
  .loot-card .kills{color:var(--ink-faint);font-weight:400;font-size:12px;font-family:var(--mono);}
  .tbl-scroll{overflow-x:auto;}

  #tt{position:fixed;z-index:50;pointer-events:none;opacity:0;background:var(--ink);color:var(--paper);
    font-family:var(--mono);font-size:12px;padding:8px 10px;border-radius:8px;max-width:250px;
    box-shadow:0 6px 22px rgba(0,0,0,.28);transition:opacity .1s ease;}
  #tt .muted{opacity:.7;}
</style>
</head>
<body>
<div class="wrap">
  <div class="topbar">
    <div>
      <p class="eyebrow" id="eyebrow">tibi-ai · battle analysis</p>
      <h1 id="title">Battle Analysis</h1>
      <p class="meta" id="meta"></p>
    </div>
    <button class="theme-btn" id="themeBtn" type="button">theme</button>
  </div>

  <div class="tabs" id="tabs" role="tablist"></div>
  <div class="tiles" id="tiles"></div>
  <div class="grid" id="widgets"></div>

  <div id="loot"></div>
</div>
<div id="tt"></div>

<script>
const DATA = /*__DATA__*/null;

const TYPE_LABEL = {spell:"Spell", rune:"Rune", unknown:"Unknown", creature:"Creature"};
const tt = document.getElementById("tt");
function showTip(html, e){
  tt.innerHTML = html; tt.style.opacity = "1";
  tt.style.left = Math.min(e.clientX + 14, window.innerWidth - 260) + "px";
  tt.style.top = (e.clientY + 16) + "px";
}
function hideTip(){ tt.style.opacity = "0"; }
const fmt = n => n.toLocaleString();
const round = n => Math.round(n).toLocaleString();

function bar(fillType, widthPct, whisker){
  let w = whisker
    ? `<div class="whisker" style="left:${whisker[0]}%;width:${Math.max(whisker[1]-whisker[0],0.3)}%"></div>`
    : "";
  return `<div class="track"><div class="fill ${fillType}" style="width:${widthPct}%"></div>${w}</div>`;
}

function row(label, barHTML, valHTML, tip){
  return `<div class="row" data-tip="${encodeURIComponent(tip)}">`
    + `<div class="row-label" title="${label}">${label}</div>`
    + barHTML
    + `<div class="row-val">${valHTML}</div></div>`;
}

function renderWidget(w){
  const items = w.items;
  let rowsHTML;
  if (w.kind === "count"){
    const total = items.reduce((s,i)=>s+i.count,0);
    const scale = Math.max(...items.map(i=>i.count));
    rowsHTML = items.map(i=>{
      const pct = total ? (i.count/total*100) : 0;
      const tip = `<b>${i.name}</b> <span class="muted">· ${TYPE_LABEL[i.type]}</span><br>`
        + `${fmt(i.count)} hits <span class="muted">· ${pct.toFixed(1)}% of total</span>`;
      return row(i.name, bar(i.type, i.count/scale*100),
        `${fmt(i.count)}<span class="sub">${pct.toFixed(1)}%</span>`, tip);
    }).join("");
  } else if (w.kind === "rate"){
    const scale = Math.max(...items.map(i=>i.rate), 0.0001);
    rowsHTML = items.map(i=>{
      const tip = `<b>${i.name}</b><br>${(i.rate*100).toFixed(1)}% crit `
        + `<span class="muted">· n=${fmt(i.count)}</span>`;
      return row(i.name, bar(i.type, i.rate/scale*100),
        `${(i.rate*100).toFixed(1)}%<span class="sub">n=${fmt(i.count)}</span>`, tip);
    }).join("");
  } else { // dist: mean +/- std
    const scale = Math.max(...items.map(i=>i.mean + i.std), 1);
    rowsHTML = items.map(i=>{
      const lo = Math.max(0, i.mean - i.std), hi = i.mean + i.std;
      const tip = `<b>${i.name}</b> <span class="muted">· ${TYPE_LABEL[i.type]}</span><br>`
        + `mean ${round(i.mean)} ± ${round(i.std)}<br>`
        + `<span class="muted">min ${fmt(i.min)} · max ${fmt(i.max)} · n=${fmt(i.count)}</span>`;
      return row(i.name,
        bar(i.type, i.mean/scale*100, [lo/scale*100, hi/scale*100]),
        `${round(i.mean)}<span class="sub">n=${fmt(i.count)}</span>`, tip);
    }).join("");
  }

  const types = [...new Set(items.map(i=>i.type))];
  const legend = types.length > 1
    ? `<div class="legend">${types.map(t=>`<span><i class="sw ${t}"></i>${TYPE_LABEL[t]}</span>`).join("")}</div>`
    : "";

  const card = document.createElement("div");
  card.className = "card";
  card.innerHTML = `<h2>${w.title}</h2><p class="cnote">${w.note}</p>`
    + `<div class="chart">${rowsHTML}</div>${legend}`;
  bindRows(card);
  return card;
}

function bindRows(root){
  root.querySelectorAll(".row").forEach(r=>{
    const tip = decodeURIComponent(r.dataset.tip);
    r.querySelectorAll(".row-label,.track,.row-val").forEach(el=>{
      el.addEventListener("mousemove", e=>showTip(tip, e));
      el.addEventListener("mouseleave", hideTip);
    });
  });
}

function renderPlayer(name){
  const p = DATA.perPlayer[name];
  document.getElementById("tiles").innerHTML =
    p.tiles.map(t=>`<div class="tile"><div class="n">${t.v}</div><div class="k">${t.k}</div></div>`).join("");
  const host = document.getElementById("widgets");
  host.innerHTML = "";
  p.widgets.forEach(w => host.appendChild(renderWidget(w)));
  document.querySelectorAll(".tab").forEach(b =>
    b.setAttribute("aria-selected", String(b.dataset.player === name)));
}

function renderLoot(){
  if (!DATA.loot || !DATA.loot.length) return;
  const cards = DATA.loot.map(c=>{
    const rows = c.items.map(it=>`<tr><td>${it.item}</td><td>${it.drops}</td>`
      + `<td>${it.drop_rate}%</td><td>${it.avg_count}</td><td>${fmt(it.total)}</td></tr>`).join("");
    return `<div class="card loot-card"><h2>${c.creature} <span class="kills">${c.kills} kills</span></h2>`
      + `<div class="tbl-scroll"><table><thead><tr><th>item</th><th>drops</th><th>rate</th>`
      + `<th>avg</th><th>total</th></tr></thead><tbody>${rows}</tbody></table></div></div>`;
  }).join("");
  document.getElementById("loot").innerHTML =
    `<div class="section-title">Loot · all kills</div><div class="loot-grid">${cards}</div>`;
}

// Theme toggle (auto by default; click cycles auto -> light -> dark -> auto)
const themeBtn = document.getElementById("themeBtn");
function applyTheme(mode){
  if (mode === "auto") document.documentElement.removeAttribute("data-theme");
  else document.documentElement.setAttribute("data-theme", mode);
  themeBtn.textContent = "theme: " + mode;
}
let themeMode = "auto";
themeBtn.addEventListener("click", ()=>{
  themeMode = themeMode === "auto" ? "light" : themeMode === "light" ? "dark" : "auto";
  applyTheme(themeMode);
});

function init(){
  document.getElementById("title").textContent = DATA.meta.title;
  document.getElementById("eyebrow").textContent = "tibi-ai · battle analysis · " + DATA.meta.video;
  document.getElementById("meta").textContent =
    `${DATA.meta.t_start} → ${DATA.meta.t_end}  (${DATA.meta.duration})`;
  applyTheme("auto");

  const tabs = document.getElementById("tabs");
  DATA.players.forEach(name=>{
    const b = document.createElement("button");
    b.className = "tab"; b.dataset.player = name; b.textContent = name;
    b.setAttribute("role", "tab");
    b.addEventListener("click", ()=>renderPlayer(name));
    tabs.appendChild(b);
  });
  renderPlayer(DATA.players[0]);
  renderLoot();
}
init();
</script>
</body>
</html>"""


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def _player_display_map(output_dir: Path) -> dict[str, str]:
    """Map raw damage.csv player values to display names ('you' -> real name)."""
    mapping: dict[str, str] = {}
    em_path = output_dir / "entity_map.json"
    if em_path.exists():
        with open(em_path) as f:
            em = json.load(f)
        you = em.get("_you")
        if you:
            mapping["you"] = str(you).title()
    return mapping


def main():
    parser = argparse.ArgumentParser(description="Character-specific battle-analysis dashboard")
    parser.add_argument("video", help="Path to the video file")
    parser.add_argument("--output-dir", default=None)
    args = parser.parse_args()

    video_name = Path(args.video).stem
    output_dir = Path(args.output_dir) if args.output_dir else Path("output") / video_name
    analysis_dir = output_dir / "battle_analysis"
    analysis_dir.mkdir(parents=True, exist_ok=True)

    csv_path = output_dir / "damage.csv"
    if not csv_path.exists():
        print(f"ERROR: {csv_path} not found. Run damage_summary.py first.")
        return
    df = pd.read_csv(csv_path)
    print(f"Loaded {len(df)} rows from damage.csv")

    spells_path = Path(__file__).parent / "spells.json"
    spell_name_map = _load_spell_name_map(spells_path)
    df["source_words"] = df["source"]
    df = _apply_spell_names(df, spell_name_map)
    if spell_name_map:
        print("Applied spell names from spells.json")

    # Display names + player ordering (main character first).
    disp = _player_display_map(output_dir)
    raw_order = list(df["player"].dropna().unique())
    raw_order.sort(key=lambda p: (p != "you", p))  # 'you' first, then alphabetical
    players = [disp.get(p, p) for p in raw_order]

    per_player = {}
    for raw in raw_order:
        name = disp.get(raw, raw)
        sub = df[df["player"] == raw].copy()
        per_player[name] = build_player_payload(sub)
        print(f"  {name}: {len(sub)} hits")

    loot_csv_path = output_dir / "loot.csv"
    loot_df = pd.read_csv(loot_csv_path) if loot_csv_path.exists() else None
    if loot_df is not None:
        print(f"Loaded {len(loot_df)} rows from loot.csv")
    else:
        print("No loot.csv found — Loot section will be skipped.")

    game_times = df["game_time"].dropna()
    t_start = str(game_times.iloc[0]) if not game_times.empty else "?"
    t_end = str(game_times.iloc[-1]) if not game_times.empty else "?"
    duration = _duration_str(t_start, t_end) if t_start != "?" else "?"

    payload = {
        "meta": {
            "title": f"Hunt Analysis — {video_name}",
            "video": video_name,
            "t_start": t_start, "t_end": t_end, "duration": duration,
        },
        "players": players,
        "perPlayer": per_player,
        "loot": build_loot_payload(loot_df),
    }

    print("Building dashboard...")
    html = build_dashboard(payload)
    out_path = analysis_dir / "summary.html"
    out_path.write_text(html)
    print(f"Done → {out_path}  ({len(html) // 1024} KB)")


if __name__ == "__main__":
    main()
