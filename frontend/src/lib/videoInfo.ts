import type { VideoRecord } from './api'

const PARTY_WORDS = /^(solo|duo|trio|team)$/i

/** When the recording started, read from its filename; null if not in there. */
export function recordedAt(name: string): { date: Date; hasTime: boolean } | null {
  const m = name.match(/(\d{4})-(\d\d)-(\d\d)(?:_(\d\d)-(\d\d)-(\d\d))?/)
  if (!m) return null
  const [y, mo, d, h, mi, s] = m.slice(1).map((v) => Number(v ?? 0))
  return { date: new Date(y, mo - 1, d, h, mi, s), hasTime: m[4] !== undefined }
}

const DAY  = new Intl.DateTimeFormat('en-GB', { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' })
const TIME = new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit' })
const MONTH = new Intl.DateTimeFormat('en-GB', { month: 'long', year: 'numeric' })

export function dateLabel(name: string): string {
  const at = recordedAt(name)
  if (!at) return ''
  return DAY.format(at.date) + (at.hasTime ? `, ${TIME.format(at.date)}` : '')
}

export function monthLabel(name: string): string {
  const at = recordedAt(name)
  return at ? MONTH.format(at.date) : 'No date'
}

/** The place hunted, else the words in the filename, else the date. */
export function videoTitle(v: Pick<VideoRecord, 'name' | 'dungeon'>): string {
  if (v.dungeon) return v.dungeon
  const words = v.name
    .replace(/\.\w+$/, '')
    .replace(/\d{4}-\d\d-\d\d(_\d\d-\d\d-\d\d)?/, '')
    .split(/[\s_-]+/)
    .filter((w) => w && !PARTY_WORDS.test(w) && !/^\d+$/.test(w))
  if (words.length) return words.map((w) => w[0].toUpperCase() + w.slice(1)).join(' ')
  return dateLabel(v.name) || v.name
}

/** 4321 → "1:12:01" */
export function clock(seconds: number): string {
  const h = Math.floor(seconds / 3600), m = Math.floor(seconds / 60) % 60, s = Math.floor(seconds % 60)
  const two = (n: number) => String(n).padStart(2, '0')
  return h ? `${h}:${two(m)}:${two(s)}` : `${m}:${two(s)}`
}

const COMPACT = new Intl.NumberFormat('en', { notation: 'compact', maximumFractionDigits: 1 })
export const compact = (n: number) => COMPACT.format(n < 1000 ? Math.round(n) : n)

export const fileSize = (bytes: number) =>
  bytes >= 1e9 ? `${(bytes / 1e9).toFixed(1)} GB` : `${Math.round(bytes / 1e6)} MB`
