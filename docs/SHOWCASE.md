# What tibi-ai does, in pictures

Tibia prints everything that happens in a fight as lines of text in its chat
window, then scrolls them away. tibi-ai reads those lines back out of a screen
recording and turns them into tables and charts: every hit, critical, heal and
item dropped.

It only looks at the video. It never touches the game client.

Everything below comes from one real recording, a two-player hunt of 1 hour
10 minutes, unless it says otherwise.

- [From a frame to a row](#from-a-frame-to-a-row)
- [The web UI](#the-web-ui)
- [The files you get](#the-files-you-get)
- [What it can't tell you](#what-it-cant-tell-you)

## From a frame to a row

**1. Find the two chat panes.** This is one frame of the video. The combat log
comes from the two outlined areas alone, which tibi-ai finds by their borders. The
right-hand tab is named Loot, but it is set to show the Server Log's messages too.

![A full Tibia screenshot, dimmed except for the Local Chat pane on the left and the Server Log pane on the right](images/frame-panes.jpg)

**2. Keep only the new lines.** Most of the text was already there in the frame
before, so it is cut away, along with the stone background. This frame added one
line to Local Chat:

<img src="images/local-chat-lines.png" width="500" alt="01:01:27 Ashiok Planeswalker [531]: exevo mort ora">

and ten to the Server Log:

![Ten Server Log lines, with the hit on a vexclaw for 205 outlined](images/server-log-lines.png)

**3. Read them and put them together.** The two outlined lines become one row of
the damage table (some columns left out):

| frame | game_time | player | creature | amount | source | kill | is_prey | is_exposed | recovery_mana |
|---|---|---|---|---|---|---|---|---|---|
| 8602 | 01:01:27 | you | Vexclaw | 205 | exevo mort ora | True | True | True | 38 |

The Server Log never says which spell caused a hit. That comes from Local Chat,
where *exevo mort ora* (Death Echo) was cast in the same frame. The kill and the
38 mana come from the lines just below the hit, and the vexclaw talon becomes a
row of its own in the loot table.

The whole recording had 67,729 lines like these. All but 931 of them (1.4%)
matched a known message, and those 931 are kept in a file of their own rather
than dropped.

## The web UI

It runs on your own computer and opens in a browser.

### Recordings

Every video in the folder, with its headline numbers once it has been analysed,
or how far along it is if not.

![Recordings page: a grid of videos with damage, damage per second and kills](images/ui-recordings.jpg)

### Overview

One hunt at a glance: total damage, damage per second, kills and loot value,
then the creatures fought, each player's share, and the most valuable drops.

![Overview of one hunt: 13.4M damage, 1,437 kills, 3.1M gp of loot](images/ui-overview.jpg)

### Battle report

The detailed view, opened from the gold button on the overview.

**Kills over time**, per creature. The grey bands are stretches with no kills.
Clicking the chart shows the video at that moment.

![Kills over time for five creatures](images/ui-kills.png)

**Loot**, per creature: how often each item dropped and how much of it. Prices
come from TibiaWiki, and you can type in your own.

![Loot table for the Vexclaw, with drop rates and prices](images/ui-loot.png)

**Damage spread**, per player and spell. Each dot is one hit, and red dots are
criticals.

![Damage per hit for ten spells, as dots over box plots](images/ui-damage-spread.png)

**Critical hits**, per creature and per spell, against the average for the hunt.

![Critical hit rates per creature and per spell](images/ui-crits.png)

**Charms**, per player: how many times each one triggered, and how often it did
when it had the chance. The thin marks are the chances the game gives for each
charm tier, so you can see whether a charm is doing what it should.

![Triggers and trigger rates for four charms: Parry, Zap, Low Blow and Divine Wrath](images/ui-charms.png)

Here Zap was set on Hellflayers. It had 1,859 chances and triggered 186 times,
which is 10.01% against the 10% of its second tier, and it added 146,417 damage.
The **Numbers** button shows this for every charm.

The report also charts how often each spell was cast, damage taken, creature
healing and mana drain.

**Damage browser.** Every hit in `damage.csv`, searchable and sortable, next to the
video frame it was read from. If a number looks wrong, you can check it against
the game.

![Damage browser: a table of hits beside the matching video frame](images/ui-damage-browser.jpg)

### Pipeline

The steps that turn the video into the report. Each can be run again on its own,
and shows its progress while it runs. New recordings go through the first four
by themselves.

![Pipeline steps with their status and buttons](images/ui-pipeline.png)

### Hunt Planner

For before a hunt: pick the creatures you expect and how many of each, and it
ranks the elements by how much damage they do to that mix. Common creatures count
for more. In this prison, 217 Demon Outcasts outweigh 6 Juggernauts, and holy comes
out best. A hunt you have already recorded can fill in the numbers from its kills.

![Hunt Planner ranking holy as the best element against six creatures in uneven numbers](images/ui-hunt-planner.png)

Below that is the **charm planner**. Set the charms you have unlocked once, and it
shows which creature of the mix each one belongs on and what it is expected to add,
going by your latest recordings of those creatures.

One tab is not shown: **Build**, on each recording, holds the character's level,
weapon and perks for that hunt.

## The files you get

The charts are drawn from plain files, so you can open the same data in a
spreadsheet or your own scripts. Each recording gets a folder, and these are the
ones worth opening:

| File | One row or entry per | In this hunt |
|------|----------------------|-------------:|
| `damage.csv` | hit on a creature, above 50 damage | 20,781 |
| `damage_taken.csv` | hit on a player | 13,843 |
| `healing.csv` | time a creature healed itself | 1,180 |
| `mana_drain.csv` | time a player lost mana to a creature | 354 |
| `loot.csv` | kind of item in one creature's loot | 3,349 |
| `battle_log.json` | combat message, sorted by type | 58,460 |
| `spell_log.json` | spell cast | 6,853 |
| `rejected_log.json` | line that matched no known message | 931 |

[USAGE.md](USAGE.md#output-layout) lists the rest.

### `damage.csv`

The main result. Its columns:

| Column | Meaning |
|--------|---------|
| `damage_id` | Hits read from the same frame share a number |
| `frame`, `timestamp` | Where in the video the hit was read |
| `game_time` | The time printed in the chat |
| `player`, `creature`, `amount` | Who hit what, and for how much. `you` is the person recording |
| `critical`, `kill` | Whether it was a critical, and whether it killed |
| `source` | The spell, rune or effect behind the hit. Empty or `(unknown)` if it couldn't be worked out |
| `is_echo` | The second, delayed strike of Death Echo |
| `is_bounty`, `is_prey`, `is_exposed` | Damage bonuses that applied |
| `charms` | Charms the game named on the hit |
| `recovery_hp`, `recovery_mana` | What you got back from the hit |
| `amount_elem_corrected` | The damage with the creature's elemental weakness or resistance taken out |
| `bonus_raw` | The bonus text exactly as the game printed it |
| `skip` | The chat scrolled a full window here, so hits next to this one may be missing |

### The database

Every hunt also goes into one SQLite file, `output/tibiai.db`, so you can ask
questions across all of them. For example, how do the area spells
compare against Vexclaws?

```sql
SELECT source, COUNT(*) AS hits, CAST(AVG(amount) AS INT) AS avg_hit, MAX(amount) AS best
FROM damage
WHERE creature = 'Vexclaw' AND source LIKE 'exevo%' AND skip = 0
GROUP BY source ORDER BY hits DESC LIMIT 5;
```

Across the three hunts so far that had Vexclaws in them:

| source | hits | avg_hit | best |
|--------|-----:|--------:|-----:|
| exevo vis hur | 1,553 | 1,008 | 2,403 |
| exevo mort ora | 1,478 | 458 | 1,497 |
| exevo gran vis lux | 1,346 | 934 | 3,211 |
| exevo gran mas flam | 306 | 1,528 | 3,848 |
| exevo gran flam hur | 122 | 510 | 962 |

## What it can't tell you

- **Where every hit came from.** The game doesn't name the spell in the damage
  line, so it is worked out from the casts around it. In this hunt, 2.5% of the
  recording player's damage has no known source.
- **Very small hits.** Hits of 50 or less are left out unless you ask for them,
  apart from damage reflection, which is always small.
- **Lines that were never on screen.** If a big fight scrolls the chat faster
  than the video captures it, those lines are lost. The places where that may
  have happened are marked.
- **Anything from a rescaled video.** The text has to be recorded at its original
  size, with the chat laid out as [HOWTO.md](HOWTO.md) describes.

To try it on a recording of your own, start with the
[README](../README.md#install).
