import { say } from './moves'

// The coach's voice: the browser's own speech (free, on the laptop). On unless the student turns it off; the choice is
// kept in this browser.

const KEY = 'chesslab.voice'
export const voiceOn = () => { try { return localStorage.getItem(KEY) !== 'off' } catch { return true } }
export function setVoice(on: boolean) {
  try { localStorage.setItem(KEY, on ? 'on' : 'off') } catch { /* not kept */ }
  if (!on) stop()
}

// SAN in a sentence: "Nf3 (knight to f3)" reads as "knight to f3", and a bare "Nf3" as "knight to f3" too. Only what is
// clearly a move: a piece letter, a capture, castling or a promotion. A plain square ("the knight on c3") stays a square.
const SAN = /\b(?:O-O-O|O-O|[KQRBN][a-h]?[1-8]?x?[a-h][1-8]|[a-h]x[a-h][1-8](?:=[QRBN])?|[a-h][18]=[QRBN])[+#]?/g
export function spoken(text: string) {
  return text
    .replace(/\*\*/g, '')
    .replace(/\b\d+\.(?:\.\.|…)?\s*(?=[KQRBNa-hO])/g, '')  // move numbers: "15. Na4" -> "Na4"
    .replace(new RegExp(`(${SAN.source})\\s*\\(([^)]*)\\)`, 'g'), '$2')
    .replace(SAN, (m) => say(m))
}

let chosen: SpeechSynthesisVoice | null | undefined
function voice() {
  if (chosen !== undefined) return chosen
  const all = speechSynthesis.getVoices().filter((v) => v.lang.startsWith('en'))
  if (!all.length) return null  // not loaded yet: the default voice for now
  const pick = (test: (v: SpeechSynthesisVoice) => boolean) => all.find(test)
  chosen = pick((v) => /premium|enhanced/i.test(v.name) && v.lang === 'en-US') ?? pick((v) => /^(Samantha|Ava|Zoe|Allison)/.test(v.name))
    ?? pick((v) => v.lang === 'en-US' && v.localService) ?? all[0]
  return chosen
}
if (typeof speechSynthesis !== 'undefined') speechSynthesis.addEventListener?.('voiceschanged', () => { chosen = undefined })

let saying: Promise<void> = Promise.resolve()
/** Say this out loud: cutting off whatever was being said, or with `after`, once that's finished. Resolves when it's
 * done (or skipped). */
export function speak(text: string, after = false): Promise<void> {
  if (typeof speechSynthesis === 'undefined' || !voiceOn() || !text.trim()) return Promise.resolve()
  if (after) return (saying = saying.then(() => say_(text)))
  speechSynthesis.cancel()
  return (saying = say_(text))
}
function say_(text: string): Promise<void> {
  if (!voiceOn()) return Promise.resolve()
  return new Promise((done) => {
    const line = new SpeechSynthesisUtterance(spoken(text))
    const v = voice(); if (v) line.voice = v
    line.rate = 1.02
    line.onend = () => done(); line.onerror = () => done()
    speechSynthesis.speak(line)
  })
}
export function stop() { if (typeof speechSynthesis !== 'undefined') speechSynthesis.cancel() }
