"""
Generate a character-specific battle-analysis dashboard from damage.csv.

Usage:
    python battle_analysis.py <video_path> [--output-dir output/<video>/]

Writes a single self-contained (no-CDN) dashboard to
output/<video>/battle_analysis/summary.html:

  * a character selector (one view per player)
  * per-character stat tiles, damage attribution, and critical-hit rates
  * per-character distribution boxplots (box + Tukey whiskers + every
    individual hit, rendered as SVG) for damage per source, damage per
    cast (average/total), targets per cast, damage per creature, and
    elemental-corrected damage per creature
  * a global loot section

All data is embedded as JSON and rendered client-side with vanilla JS,
styled to match the tibi-ai combat-log look (warm paper/ink, monospace
data, spell=blue / rune=amber / unknown=gray, light + dark themes).
"""

import argparse
import json
from pathlib import Path

import numpy as np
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


# ---------------------------------------------------------------------------
# Boxplot payloads (box + Tukey whiskers + raw points)
# ---------------------------------------------------------------------------

def _num(x: float):
    """Compact JSON number: int when whole, else 1-dp float."""
    xf = float(x)
    return int(round(xf)) if xf == int(xf) else round(xf, 1)


def _box_group(name: str, type_: str, values: list[float]) -> dict:
    """Compute box statistics (Tukey 1.5·IQR whiskers) plus the raw points."""
    v = np.asarray(values, dtype=float)
    q1, med, q3 = (float(x) for x in np.percentile(v, [25, 50, 75]))
    iqr = q3 - q1
    lo_fence, hi_fence = q1 - 1.5 * iqr, q3 + 1.5 * iqr
    in_lo = v[v >= lo_fence]
    in_hi = v[v <= hi_fence]
    whislo = float(in_lo.min()) if in_lo.size else float(v.min())
    whishi = float(in_hi.max()) if in_hi.size else float(v.max())
    return {
        "name": name, "type": type_,
        "q1": _num(q1), "med": _num(med), "q3": _num(q3),
        "whislo": _num(whislo), "whishi": _num(whishi),
        "min": _num(v.min()), "max": _num(v.max()),
        "mean": _num(v.mean()), "std": _num(v.std(ddof=1) if v.size > 1 else 0.0),
        "n": int(v.size),
        "points": [_num(x) for x in v],
    }


def _make_groups(frame: pd.DataFrame, cat_col: str, val_col: str, kind: str,
                 words_lookup: dict | None = None) -> list[dict]:
    """Group `frame` by cat_col and build one box_group per category, sorted by
    mean desc. kind='creature' colours groups as creatures; otherwise spell/rune."""
    groups = []
    for cat, g in frame.groupby(cat_col):
        vals = g[val_col].dropna().tolist()
        if not vals:
            continue
        t = "creature" if kind == "creature" else _source_type(cat, (words_lookup or {}).get(cat))
        groups.append(_box_group(str(cat), t, vals))
    groups.sort(key=lambda x: -x["mean"])
    return groups


def _per_cast(filt: pd.DataFrame) -> pd.DataFrame:
    """One row per cast (damage_id): mean/total/target-count + its source."""
    return (filt.groupby("damage_id")
            .agg(avg=("amount", "mean"), total=("amount", "sum"),
                 targets=("amount", "count"), source=("source", "first"))
            .reset_index())


# ---------------------------------------------------------------------------
# Rate bars (crit)
# ---------------------------------------------------------------------------

def _rate_items(data: pd.DataFrame, by: str, kind: str,
                words_lookup: dict | None = None) -> list[dict]:
    grp = data.groupby(by)["critical"].agg(rate="mean", count="count").reset_index()
    grp = grp.sort_values("rate", ascending=False)
    items = []
    for _, r in grp.iterrows():
        name = r[by]
        t = "creature" if kind == "creature" else _source_type(name, (words_lookup or {}).get(name))
        items.append({"name": str(name), "type": t,
                      "rate": round(float(r["rate"]), 4), "count": int(r["count"])})
    return items


def _attribution_items(df: pd.DataFrame) -> list[dict]:
    """# of damage instances per source (all hits), unattributed as 'unknown'."""
    tmp = df.copy()
    tmp["src"] = tmp["source"].where(~tmp["source"].apply(_is_unknown), other="unknown")
    words_map = tmp.drop_duplicates("src").set_index("src")["source_words"].to_dict()
    items = []
    for src, grp in tmp.groupby("src"):
        t = "unknown" if src == "unknown" else _source_type(src, words_map.get(src))
        items.append({"name": src, "type": t, "count": int(len(grp))})
    return sorted(items, key=lambda x: -x["count"])


# ---------------------------------------------------------------------------
# Per-player payload
# ---------------------------------------------------------------------------

def build_player_payload(df: pd.DataFrame) -> dict:
    """Build tiles + bar widgets + boxplot widgets for one player's damage rows."""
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
    cast = _per_cast(filt) if len(filt) else filt.assign(avg=[], total=[], targets=[])

    tiles = [
        {"k": "damage instances", "v": f"{hits:,}"},
        {"k": "total damage",     "v": f"{total_damage:,}"},
        {"k": "attributed",       "v": f"{attributed_pct * 100:.1f}%"},
        {"k": "casts",            "v": f"{casts:,}"},
        {"k": "crit rate",        "v": f"{crit_rate * 100:.1f}%"},
        {"k": "sources used",     "v": f"{filt['source'].nunique()}"},
    ]

    # Compact bar widgets (rates / counts)
    bar_widgets = [
        {
            "kind": "count", "title": "Damage attribution",
            "note": "Every damage instance tagged with its most likely source. "
                    "Runes are only attributable for the main character.",
            "items": _attribution_items(df),
        },
        {
            "kind": "rate", "title": "Crit rate per source",
            "note": "Share of sourced hits that critically hit.",
            "items": _rate_items(filt, "source", "source", words_lookup),
        },
        {
            "kind": "rate", "title": "Crit rate per creature",
            "note": "Share of sourced hits against each creature that critically hit.",
            "items": _rate_items(filt, "creature", "creature"),
        },
    ]

    # Distribution boxplots (box + Tukey whiskers + all points)
    box_widgets = []
    if len(filt):
        elem = filt[filt.get("amount_elem_corrected").notna()] if "amount_elem_corrected" in filt else filt.iloc[0:0]
        specs = [
            ("Damage per source · all instances", "damage",
             "Distribution of every individual hit, per spell/rune. "
             "Box = quartiles, whiskers = 1.5·IQR, dots = each hit.",
             _make_groups(filt, "source", "amount", "source", words_lookup)),
            ("Damage per source · per cast (average)", "avg damage / cast",
             "Each dot is one cast, valued at its mean damage across all targets hit.",
             _make_groups(cast, "source", "avg", "source", words_lookup)),
            ("Damage per source · per cast (total)", "total damage / cast",
             "Each dot is one cast, valued at its total damage across all targets hit.",
             _make_groups(cast, "source", "total", "source", words_lookup)),
            ("Targets hit per cast", "targets / cast",
             "Each dot is one cast, valued at the number of creatures it hit.",
             _make_groups(cast, "source", "targets", "source", words_lookup)),
            ("Damage per creature · all instances", "damage",
             "Distribution of every individual hit, per target creature.",
             _make_groups(filt, "creature", "amount", "creature")),
            ("Elemental-corrected damage per creature", "corrected damage",
             "Each hit divided by the creature's resistance to the spell's element, "
             "so creatures are comparable regardless of resistance. Hits with unknown "
             "element/resistance are excluded.",
             _make_groups(elem, "creature", "amount_elem_corrected", "creature") if len(elem) else []),
        ]
        for title, unit, note, groups in specs:
            if groups:
                box_widgets.append({"kind": "box", "title": title, "unit": unit,
                                    "note": note, "groups": groups})

    return {"tiles": tiles, "barWidgets": bar_widgets, "boxWidgets": box_widgets}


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
  .card .cnote{font-size:12.5px;color:var(--ink-faint);margin:0 0 16px;max-width:60ch;}
  .box-stack{display:flex;flex-direction:column;gap:20px;margin-top:20px;}

  .chart{display:grid;grid-template-columns:max-content 1fr max-content;gap:7px 12px;align-items:center;}
  .row-label{font-family:var(--mono);font-size:12.5px;text-align:right;color:var(--ink);
    white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:190px;}
  .track{position:relative;height:18px;background:var(--track);border-radius:5px;}
  .fill{position:absolute;left:0;top:0;bottom:0;border-radius:5px;min-width:3px;transition:filter .12s ease;}
  .fill.spell{background:var(--spell);} .fill.rune{background:var(--rune);}
  .fill.unknown{background:var(--unknown);} .fill.creature{background:var(--creature);}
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

  /* boxplot svg */
  .boxscroll{overflow-x:auto;margin-top:4px;}
  svg.box{display:block;}
  svg.box text{font-family:var(--mono);fill:var(--ink-faint);}
  .gridline{stroke:var(--rule);stroke-width:1;}
  .axis-title{fill:var(--ink-soft);}
  .wh{stroke:var(--ink-soft);stroke-width:1.5;opacity:.7;}
  .bx{stroke-width:1.5;fill-opacity:.14;}
  .bx.spell{stroke:var(--spell);fill:var(--spell);}
  .bx.rune{stroke:var(--rune);fill:var(--rune);}
  .bx.creature{stroke:var(--creature);fill:var(--creature);}
  .med{stroke:var(--ink);stroke-width:2;}
  .pt{fill-opacity:.30;pointer-events:none;}
  .pt.spell{fill:var(--spell);} .pt.rune{fill:var(--rune);} .pt.creature{fill:var(--creature);}
  .hovbox{fill:transparent;}
  .hovbox:hover{fill:var(--ink);fill-opacity:.04;}
  .xlab{fill:var(--ink);}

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
    font-family:var(--mono);font-size:12px;padding:8px 10px;border-radius:8px;max-width:280px;
    box-shadow:0 6px 22px rgba(0,0,0,.28);transition:opacity .1s ease;line-height:1.5;}
  #tt .muted{opacity:.7;}
  #tt table{font-size:11.5px;margin-top:4px;}
  #tt td{border:0;padding:1px 0;color:var(--paper);white-space:nowrap;}
  #tt td:last-child{text-align:right;padding-left:14px;}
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
  <div class="grid" id="barWidgets"></div>

  <div id="boxTitle"></div>
  <div class="box-stack" id="boxWidgets"></div>

  <div id="loot"></div>
</div>
<div id="tt"></div>

<script>
const DATA = /*__DATA__*/null;

const TYPE_LABEL = {spell:"Spell", rune:"Rune", unknown:"Unknown", creature:"Creature"};
const tt = document.getElementById("tt");
function showTip(html, e){
  tt.innerHTML = html; tt.style.opacity = "1";
  const w = tt.offsetWidth || 240;
  tt.style.left = Math.min(e.clientX + 14, window.innerWidth - w - 12) + "px";
  tt.style.top = Math.min(e.clientY + 16, window.innerHeight - tt.offsetHeight - 8) + "px";
}
function hideTip(){ tt.style.opacity = "0"; }
const fmt = n => n.toLocaleString();
const round = n => Math.round(n).toLocaleString();

// ---- compact bar widgets ---------------------------------------------------
function bar(fillType, widthPct){
  return `<div class="track"><div class="fill ${fillType}" style="width:${widthPct}%"></div></div>`;
}
function barRow(label, barHTML, valHTML, tip){
  return `<div class="row" data-tip="${encodeURIComponent(tip)}">`
    + `<div class="row-label" title="${label}">${label}</div>${barHTML}`
    + `<div class="row-val">${valHTML}</div></div>`;
}
function renderBarWidget(w){
  const items = w.items;
  let rowsHTML;
  if (w.kind === "count"){
    const total = items.reduce((s,i)=>s+i.count,0);
    const scale = Math.max(...items.map(i=>i.count));
    rowsHTML = items.map(i=>{
      const pct = total ? (i.count/total*100) : 0;
      const tip = `<b>${i.name}</b> <span class="muted">· ${TYPE_LABEL[i.type]}</span><br>`
        + `${fmt(i.count)} hits <span class="muted">· ${pct.toFixed(1)}% of total</span>`;
      return barRow(i.name, bar(i.type, i.count/scale*100),
        `${fmt(i.count)}<span class="sub">${pct.toFixed(1)}%</span>`, tip);
    }).join("");
  } else { // rate
    const scale = Math.max(...items.map(i=>i.rate), 0.0001);
    rowsHTML = items.map(i=>{
      const tip = `<b>${i.name}</b><br>${(i.rate*100).toFixed(1)}% crit `
        + `<span class="muted">· n=${fmt(i.count)}</span>`;
      return barRow(i.name, bar(i.type, i.rate/scale*100),
        `${(i.rate*100).toFixed(1)}%<span class="sub">n=${fmt(i.count)}</span>`, tip);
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
  card.querySelectorAll(".row").forEach(r=>{
    const tip = decodeURIComponent(r.dataset.tip);
    r.querySelectorAll(".row-label,.track,.row-val").forEach(el=>{
      el.addEventListener("mousemove", e=>showTip(tip, e));
      el.addEventListener("mouseleave", hideTip);
    });
  });
  return card;
}

// ---- boxplot widgets (SVG) -------------------------------------------------
function niceMax(m){
  if (m <= 0) return 1;
  const p = Math.pow(10, Math.floor(Math.log10(m)));
  const n = m / p;
  const step = n <= 1 ? 1 : n <= 2 ? 2 : n <= 2.5 ? 2.5 : n <= 5 ? 5 : 10;
  return step * p;
}
function jitter(i){ const x = Math.sin((i + 1) * 12.9898) * 43758.5453; return (x - Math.floor(x)) * 2 - 1; }

function renderBoxWidget(w){
  const g = w.groups;
  const mL = 56, mR = 14, mT = 14, mB = 104, plotH = 300, catW = 92, bw = 40, jitW = 15;
  const width = mL + g.length * catW + mR;
  const height = mT + plotH + mB;
  const yMax = niceMax(Math.max(...g.map(x => x.max), 1));
  const Y = v => mT + plotH - (v / yMax) * plotH;

  let svg = `<svg class="box" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}">`;
  // gridlines + y ticks
  const nT = 4;
  for (let k = 0; k <= nT; k++){
    const val = yMax * k / nT, y = Y(val);
    svg += `<line class="gridline" x1="${mL}" y1="${y}" x2="${width - mR}" y2="${y}"/>`;
    svg += `<text x="${mL - 8}" y="${y + 3}" text-anchor="end" font-size="10">${round(val)}</text>`;
  }
  svg += `<text class="axis-title" transform="translate(15 ${mT + plotH / 2}) rotate(-90)" `
    + `text-anchor="middle" font-size="10.5">${w.unit}</text>`;

  const tips = [];
  g.forEach((grp, gi) => {
    const cx = mL + catW * gi + catW / 2;
    // points
    let idx = 0;
    for (const v of grp.points){
      const px = cx + jitter(gi * 7919 + idx) * jitW;
      svg += `<circle class="pt ${grp.type}" cx="${px.toFixed(1)}" cy="${Y(v).toFixed(1)}" r="1.7"/>`;
      idx++;
    }
    // whiskers
    svg += `<line class="wh" x1="${cx}" y1="${Y(grp.q3)}" x2="${cx}" y2="${Y(grp.whishi)}"/>`;
    svg += `<line class="wh" x1="${cx}" y1="${Y(grp.q1)}" x2="${cx}" y2="${Y(grp.whislo)}"/>`;
    svg += `<line class="wh" x1="${cx - 10}" y1="${Y(grp.whishi)}" x2="${cx + 10}" y2="${Y(grp.whishi)}"/>`;
    svg += `<line class="wh" x1="${cx - 10}" y1="${Y(grp.whislo)}" x2="${cx + 10}" y2="${Y(grp.whislo)}"/>`;
    // box + median
    const yTop = Y(grp.q3), h = Math.max(Y(grp.q1) - Y(grp.q3), 1);
    svg += `<rect class="bx ${grp.type}" x="${cx - bw / 2}" y="${yTop}" width="${bw}" height="${h}" rx="2"/>`;
    svg += `<line class="med" x1="${cx - bw / 2}" y1="${Y(grp.med)}" x2="${cx + bw / 2}" y2="${Y(grp.med)}"/>`;
    // x label
    svg += `<text class="xlab" transform="translate(${cx} ${mT + plotH + 14}) rotate(-32)" `
      + `text-anchor="end" font-size="11">${grp.name}</text>`;
    // hover column
    const tip = `<b>${grp.name}</b> <span class="muted">· ${TYPE_LABEL[grp.type]} · n=${fmt(grp.n)}</span>`
      + `<table><tr><td>max</td><td>${fmt(grp.max)}</td></tr>`
      + `<tr><td>upper whisker</td><td>${fmt(grp.whishi)}</td></tr>`
      + `<tr><td>Q3</td><td>${fmt(grp.q3)}</td></tr>`
      + `<tr><td>median</td><td>${fmt(grp.med)}</td></tr>`
      + `<tr><td>Q1</td><td>${fmt(grp.q1)}</td></tr>`
      + `<tr><td>lower whisker</td><td>${fmt(grp.whislo)}</td></tr>`
      + `<tr><td>min</td><td>${fmt(grp.min)}</td></tr>`
      + `<tr><td>mean ± std</td><td>${fmt(grp.mean)} ± ${fmt(grp.std)}</td></tr></table>`;
    tips.push(tip);
    svg += `<rect class="hovbox" data-gi="${gi}" x="${cx - catW / 2}" y="${mT}" width="${catW}" height="${plotH}"/>`;
  });
  svg += `</svg>`;

  const card = document.createElement("div");
  card.className = "card";
  card.innerHTML = `<h2>${w.title}</h2><p class="cnote">${w.note}</p>`
    + `<div class="boxscroll">${svg}</div>`;
  card.querySelectorAll(".hovbox").forEach(rect=>{
    const tip = tips[+rect.dataset.gi];
    rect.addEventListener("mousemove", e=>showTip(tip, e));
    rect.addEventListener("mouseleave", hideTip);
  });
  return card;
}

// ---- player + loot ---------------------------------------------------------
function renderPlayer(name){
  const p = DATA.perPlayer[name];
  document.getElementById("tiles").innerHTML =
    p.tiles.map(t=>`<div class="tile"><div class="n">${t.v}</div><div class="k">${t.k}</div></div>`).join("");

  const barHost = document.getElementById("barWidgets");
  barHost.innerHTML = "";
  p.barWidgets.forEach(w => barHost.appendChild(renderBarWidget(w)));

  const boxHost = document.getElementById("boxWidgets");
  boxHost.innerHTML = "";
  document.getElementById("boxTitle").innerHTML =
    p.boxWidgets.length ? `<div class="section-title">Distributions · box + every hit</div>` : "";
  p.boxWidgets.forEach(w => boxHost.appendChild(renderBoxWidget(w)));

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

// ---- theme + init ----------------------------------------------------------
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
