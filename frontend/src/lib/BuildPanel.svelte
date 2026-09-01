<script lang="ts">
  import { api, type BuildConfig } from './api'

  export let name: string

  const DEFAULTS: BuildConfig = {
    vocation: 'knight',
    level: null,
    skill: null,
    magic_level: null,
    weapon: '',
    crit_chance: 10,
    crit_damage: 50,
    perks: [],
    bounty_bonus: 0,
    prey_bonus: 0,
    proficiency_locked: false,
  }

  const VOCATIONS = ['knight', 'paladin', 'sorcerer', 'druid', 'monk']

  const PERKS: { id: string; label: string; desc: string }[] = [
    { id: 'low_blow',     label: 'Low Blow',     desc: '+10% critical hit chance' },
    { id: 'savage_blow',  label: 'Savage Blow',  desc: '+25% critical hit extra damage' },
    { id: 'overpower',    label: 'Overpower',    desc: 'Extra damage on regular attacks' },
    { id: 'overflux',     label: 'Overflux',     desc: 'Bonus magic damage' },
    { id: 'wound',        label: 'Wound',        desc: 'Physical charm damage' },
    { id: 'zap',          label: 'Zap',          desc: 'Energy charm damage' },
    { id: 'enflame',      label: 'Enflame',      desc: 'Fire charm damage' },
    { id: 'freeze',       label: 'Freeze',       desc: 'Ice charm damage' },
    { id: 'poison',       label: 'Poison',       desc: 'Earth charm damage' },
    { id: 'divine_wrath', label: 'Divine Wrath', desc: 'Holy charm damage' },
    { id: 'curse',        label: 'Curse',        desc: 'Death charm damage' },
  ]

  // Weapons grouped by fighting style — shown as filterable list
  const WEAPONS: string[] = [
    // Clubs
    'Gnarlbone Club of the Mighty', 'Gnarlbone Club', 'Warmaster\'s Club', 'Cobra Club',
    'Icy Morningstar', 'Umbral Master Club', 'Umbral Club', 'Club of the Fury',
    'Hammer of Destruction', 'Hell Hammer', 'Cranial Basher',
    // Swords
    'Falcon Longsword', 'Cobra Sword', 'Umbral Master Sword', 'Umbral Sword',
    'Blade of Destruction', 'Hellbound Sword', 'Prismatic Sword', 'Titan Axe',
    // Axes
    'Falcon Battleaxe', 'Cobra Axe', 'Umbral Master Axe', 'Umbral Axe',
    'Rune Axe', 'Vile Axe', 'Demonwing Axe', 'Massive Earth Spike',
    // Bows
    'Falcon Bow', 'Umbral Master Bow', 'Umbral Bow', 'Sanguine Bow', 'Crude Umbral Bow',
    // Crossbows
    'Falcon Crossbow', 'Cobra Crossbow', 'Umbral Master Crossbow', 'Umbral Crossbow',
    'Gnarlbone Crossbow', 'Deepling Crossbow',
    // Wands
    'Wand of Starstruck', 'Cobra Wand', 'Umbral Master Wand', 'Umbral Wand',
    'Wand of Destruction', 'Wand of Inferno', 'Wand of Vortex',
    // Rods
    'Cobra Rod', 'Umbral Master Rod', 'Umbral Rod', 'Umbral Rod of Mayhem',
    'Rod of Destruction', 'Hailstorm Rod', 'Springsprout Rod',
    // Fists
    'Fists', 'Pair of Iron Fists', 'Pair of Monk Fists', 'Fists of Enlightenment',
  ]

  let build: BuildConfig = { ...DEFAULTS }
  let dirty = false
  let saving = false
  let error = ''
  let weaponQuery = ''
  let weaponOpen = false
  let loaded = false

  $: filteredWeapons = weaponQuery.length >= 1
    ? WEAPONS.filter(w => w.toLowerCase().includes(weaponQuery.toLowerCase()))
    : WEAPONS

  async function load() {
    try {
      const data = await api.build(name)
      build = { ...DEFAULTS, ...data }
      weaponQuery = build.weapon ?? ''
      loaded = true
    } catch {
      build = { ...DEFAULTS }
      loaded = true
    }
    dirty = false
  }

  async function save() {
    saving = true
    error = ''
    try {
      await api.putBuild(name, build)
      dirty = false
    } catch (e: unknown) {
      error = String(e)
    }
    saving = false
  }

  function mark() { dirty = true }

  function togglePerk(id: string) {
    if (build.perks.includes(id)) {
      build.perks = build.perks.filter(p => p !== id)
    } else {
      build.perks = [...build.perks, id]
    }
    dirty = true
  }

  function selectWeapon(w: string) {
    build.weapon = w
    weaponQuery = w
    weaponOpen = false
    dirty = true
  }

  function onWeaponInput() {
    build.weapon = weaponQuery
    weaponOpen = true
    dirty = true
  }

  function onWeaponBlur() {
    setTimeout(() => { weaponOpen = false }, 150)
  }

  load()
</script>

{#if loaded}
<div class="build-panel">
  <div class="build-header">
    <span class="build-title">Character Build</span>
    {#if dirty}
      <button class="btn btn-save" on:click={save} disabled={saving}>
        {saving ? 'Saving…' : 'Save'}
      </button>
    {/if}
  </div>

  {#if error}
    <p class="build-error">{error}</p>
  {/if}

  <!-- Row 1: Character stats -->
  <div class="build-grid stats-grid">
    <label class="field">
      <span class="field-label">Vocation</span>
      <select bind:value={build.vocation} on:change={mark}>
        {#each VOCATIONS as v}
          <option value={v}>{v}</option>
        {/each}
      </select>
    </label>
    <label class="field">
      <span class="field-label">Level</span>
      <input type="number" min="1" bind:value={build.level} on:input={mark} placeholder="—" />
    </label>
    <label class="field">
      <span class="field-label">Skill</span>
      <input type="number" min="0" bind:value={build.skill} on:input={mark} placeholder="—" />
    </label>
    <label class="field">
      <span class="field-label">Magic Level</span>
      <input type="number" min="0" bind:value={build.magic_level} on:input={mark} placeholder="—" />
    </label>
  </div>

  <!-- Row 2: Weapon -->
  <div class="field weapon-field">
    <span class="field-label">Weapon</span>
    <div class="weapon-combo">
      <input
        class="weapon-input"
        type="text"
        placeholder="Search weapons…"
        bind:value={weaponQuery}
        on:input={onWeaponInput}
        on:focus={() => { weaponOpen = true }}
        on:blur={onWeaponBlur}
      />
      {#if weaponOpen && filteredWeapons.length > 0}
        <ul class="weapon-dropdown">
          {#each filteredWeapons.slice(0, 12) as w}
            <li>
              <button type="button" on:mousedown={() => selectWeapon(w)}>{w}</button>
            </li>
          {/each}
        </ul>
      {/if}
    </div>
  </div>

  <!-- Row 3: Combat stats -->
  <div class="build-grid combat-grid">
    <label class="field">
      <span class="field-label">Crit Chance %</span>
      <input type="number" min="0" max="100" step="0.1" bind:value={build.crit_chance} on:input={mark} />
    </label>
    <label class="field">
      <span class="field-label">Crit Damage %</span>
      <input type="number" min="0" step="1" bind:value={build.crit_damage} on:input={mark} />
    </label>
    <label class="field">
      <span class="field-label">Bounty Bonus %</span>
      <input type="number" min="0" max="100" step="1" bind:value={build.bounty_bonus} on:input={mark} />
    </label>
    <label class="field">
      <span class="field-label">Prey Bonus %</span>
      <input type="number" min="0" max="100" step="1" bind:value={build.prey_bonus} on:input={mark} />
    </label>
  </div>

  <!-- Row 4: Perks -->
  <div class="perks-section">
    <span class="field-label">Perks</span>
    <div class="perks-grid">
      {#each PERKS as perk}
        <button
          class="perk-chip"
          class:active={build.perks.includes(perk.id)}
          title={perk.desc}
          on:click={() => togglePerk(perk.id)}
          type="button"
        >{perk.label}</button>
      {/each}
    </div>
  </div>
</div>
{/if}

<style>
  .build-panel {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 1rem 1.25rem;
    display: flex;
    flex-direction: column;
    gap: 0.85rem;
  }

  .build-header {
    display: flex;
    align-items: center;
    gap: 0.75rem;
  }
  .build-title {
    font-size: 0.88rem;
    font-weight: 600;
    color: var(--text);
    flex: 1;
    letter-spacing: 0.01em;
  }
  .build-error { font-size: 0.78rem; color: var(--red); margin: 0; }

  /* Grids */
  .build-grid {
    display: grid;
    gap: 0.65rem;
  }
  .stats-grid  { grid-template-columns: repeat(4, 1fr); }
  .combat-grid { grid-template-columns: repeat(4, 1fr); }

  /* Field */
  .field {
    display: flex;
    flex-direction: column;
    gap: 0.3rem;
  }
  .field-label {
    font-size: 0.72rem;
    font-weight: 500;
    color: var(--text3);
    text-transform: uppercase;
    letter-spacing: 0.04em;
  }
  .field select,
  .field input[type="number"] {
    background: var(--surface2);
    border: 1px solid var(--border);
    border-radius: 5px;
    color: var(--text);
    font-size: 0.82rem;
    padding: 0.28rem 0.5rem;
    width: 100%;
    box-sizing: border-box;
  }
  .field select:focus,
  .field input:focus { outline: 2px solid var(--blue); outline-offset: -1px; }

  /* Weapon combo */
  .weapon-field { position: relative; }
  .weapon-combo { position: relative; }
  .weapon-input {
    background: var(--surface2);
    border: 1px solid var(--border);
    border-radius: 5px;
    color: var(--text);
    font-size: 0.82rem;
    padding: 0.28rem 0.5rem;
    width: 100%;
    box-sizing: border-box;
  }
  .weapon-input:focus { outline: 2px solid var(--blue); outline-offset: -1px; }
  .weapon-dropdown {
    position: absolute;
    top: calc(100% + 2px);
    left: 0;
    right: 0;
    z-index: 50;
    background: var(--surface2);
    border: 1px solid var(--border2);
    border-radius: 5px;
    margin: 0;
    padding: 0.2rem 0;
    list-style: none;
    max-height: 200px;
    overflow-y: auto;
    box-shadow: 0 4px 12px rgba(0,0,0,0.35);
  }
  .weapon-dropdown li button {
    display: block;
    width: 100%;
    text-align: left;
    background: none;
    border: none;
    color: var(--text);
    font-size: 0.81rem;
    padding: 0.28rem 0.65rem;
    cursor: pointer;
  }
  .weapon-dropdown li button:hover { background: var(--border); }

  /* Perks */
  .perks-section { display: flex; flex-direction: column; gap: 0.4rem; }
  .perks-grid {
    display: flex;
    flex-wrap: wrap;
    gap: 0.4rem;
  }
  .perk-chip {
    background: var(--surface2);
    border: 1px solid var(--border2);
    border-radius: 20px;
    color: var(--text2);
    cursor: pointer;
    font-size: 0.78rem;
    font-weight: 500;
    padding: 0.22rem 0.7rem;
    transition: background 0.12s, color 0.12s, border-color 0.12s;
    white-space: nowrap;
  }
  .perk-chip:hover { background: var(--border); color: var(--text); }
  .perk-chip.active {
    background: color-mix(in srgb, var(--blue) 18%, transparent);
    border-color: var(--blue);
    color: var(--blue);
  }

  /* Save button */
  .btn { border: none; border-radius: 5px; padding: 0.22rem 0.65rem;
         font-size: 0.78rem; cursor: pointer; font-weight: 500; }
  .btn-save { background: var(--blue); color: #fff; }
  .btn-save:hover { opacity: 0.88; }
  .btn-save:disabled { opacity: 0.55; cursor: default; }
</style>
