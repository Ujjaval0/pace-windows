'use strict'

const $ = id => document.getElementById(id)
const CONFIG = window.PACE_CONFIG || { mode: 'reader', port: Number(location.port) || 0 }
const copy = $('copy')
const stage = $('stage')
const main = document.querySelector('main')
const area = document.querySelector('#editor textarea')
const review = $('review')

const demo = `[SMILE] Welcome to Pace — your first take starts right here.

Read these words out loud at your **natural pace**. As you speak, the screen follows your voice automatically.

Try slowing down. [PAUSE 2s] Notice how the prompter waits while you breathe, and never rushes ahead.

Everything runs **completely offline** on your PC. Your voice and scripts never leave your device.

---

Need to jump around? Click **any word** to start there right away, or try a voice command:

Say “Prompter, up” to go back one line. Then say “Prompter, down” to move forward.

Say “Prompter, pause” to take a moment, or “Prompter, restart” to jump back to the top.

---

No mic today? Turn on **Auto** to scroll smoothly on its own. You can also drag in a Word doc, PDF, Markdown, or subtitle file anytime.

[PAUSE 1s] When you’re ready for your own words, click **Script** to write, paste, or save to your library.

Happy recording!`

let script = safeGetStorage('paceScript') || demo
let scriptVersion = 1
let lastSentScriptVersion = 0
let size = Number(safeGetStorage('paceSize')) || Math.round(Math.max(28, Math.min(innerWidth * 0.055, innerHeight * 0.10, 68)))

let paragraphs = []
let pos = 0
let words = []
let wordNode = []
let nodeFirstWord = []
let nodeCharRange = []
let spokenWordTotal = 0
let nodes = []
let lines = []
let line = 0
let cursorWordPos = 0
let confirmedWordPos = 0
let missCount = 0

let activeScriptId = safeGetStorage('paceActiveScriptId') || ''
let activeScriptTitle = safeGetStorage('paceActiveScriptTitle') || ''
let activeScriptFolder = safeGetStorage('paceActiveScriptFolder') || ''
let libScripts = []
let libFolders = []
let currentLibFolder = ''
let writeReturnToLib = false
let libAvailable = true
let libPendingDeleteId = ''
let libPendingDeleteFolder = false
let writeStatusTimer = null
let targetMin = readNonNegFloat('paceTargetMin', 0, 120, 0)
let takeTimerStartedAt = 0
let takeTimerElapsedMs = 0
let takeTimerInterval = null
let rollingPaceSamples = []
let paceLastPartialWords = 0
let keybindCaptureAction = ''
let modelPacks = []
let activeModelId = 'en'
let modelPendingRemoveId = ''

const DEFAULT_KEYBINDS = {
  toggleMic: 'Space',
  toggleAuto: 'P',
  lineUp: 'ArrowUp',
  lineDown: 'ArrowDown',
  paraUp: '',
  paraDown: '',
  restart: '',
  toggleReadAll: 'R',
  toggleCamera: 'C',
  toggleMirror: 'H',
  toggleVertical: 'V',
  togglePin: 'T',
  wpmDown: '[',
  wpmUp: ']',
  openScript: 'S',
  focusMode: '',
}

const KEYBIND_LABELS = [
  ['toggleMic', 'Mic / Auto stop'],
  ['toggleAuto', 'Auto-scroll'],
  ['lineUp', 'Line up'],
  ['lineDown', 'Line down'],
  ['paraUp', 'Paragraph up'],
  ['paraDown', 'Paragraph down'],
  ['restart', 'Back to top'],
  ['toggleReadAll', 'Read all'],
  ['toggleCamera', 'Camera preview'],
  ['toggleMirror', 'Mirror horizontally'],
  ['toggleVertical', 'Flip vertically'],
  ['togglePin', 'Always on top'],
  ['wpmDown', 'Speed −10 WPM'],
  ['wpmUp', 'Speed +10 WPM'],
  ['openScript', 'Script editor'],
  ['focusMode', 'Focus mode'],
]

function loadKeybinds() {
  const out = Object.assign({}, DEFAULT_KEYBINDS)
  try {
    const raw = safeGetStorage('paceKeybinds')
    if (!raw) return out
    const parsed = JSON.parse(raw)
    if (parsed && typeof parsed === 'object') {
      for (const [k] of KEYBIND_LABELS) {
        if (typeof parsed[k] === 'string' && parsed[k].length <= 24) {
          out[k] = parsed[k]
        }
      }
    }
  } catch {}
  return out
}

let keybinds = loadKeybinds()

function saveKeybinds() {
  safeSetStorage('paceKeybinds', JSON.stringify(keybinds))
}

function normalizeKeyFromEvent(e) {
  const key = e.key || ''
  if (!key || ['Shift', 'Control', 'Alt', 'Meta', 'Dead', 'Unidentified'].includes(key)) return ''
  if (e.code === 'Space' || key === ' ') return 'Space'
  if (key.length === 1) return key.toUpperCase()
  return key
}

function formatKeyLabel(k) {
  if (!k) return 'Unbound'
  const map = {
    Space: 'Space',
    ArrowUp: '↑',
    ArrowDown: '↓',
    ArrowLeft: '←',
    ArrowRight: '→',
    PageUp: 'PgUp',
    PageDown: 'PgDn',
  }
  return Object.hasOwn(map, k) ? map[k] : k
}

function renderShortcutsGrid() {
  const grid = $('shortcutsGrid')
  if (!grid) return
  const rows = [
    ['Start / Stop', [keybinds.toggleMic]],
    ['Auto-scroll', [keybinds.toggleAuto]],
    ['Line', [keybinds.lineUp, keybinds.lineDown]],
    ['Script', [keybinds.openScript]],
    ['Use script', ['Ctrl+Enter']],
    ['Exit focus', ['Esc']],
  ]
  grid.replaceChildren()
  for (const [label, keys] of rows) {
    const row = document.createElement('div')
    row.className = 'kbd-row'
    const nameEl = document.createElement('span')
    nameEl.textContent = label
    const keysWrap = document.createElement('span')
    keysWrap.className = 'kbd-keys'
    for (const k of keys) {
      if (!k) continue
      const kbd = document.createElement('kbd')
      kbd.textContent = formatKeyLabel(k)
      keysWrap.append(kbd)
    }
    if (!keysWrap.childNodes.length) {
      const kbd = document.createElement('kbd')
      kbd.textContent = '—'
      keysWrap.append(kbd)
    }
    row.append(nameEl, keysWrap)
    grid.append(row)
  }
}

function renderKeybindList() {
  const list = $('keybindList')
  if (!list) return
  list.replaceChildren()
  for (const [action, label] of KEYBIND_LABELS) {
    const row = document.createElement('div')
    row.className = 'keybind-item'
    const nameEl = document.createElement('span')
    nameEl.textContent = label
    const btn = document.createElement('button')
    btn.type = 'button'
    btn.className = 'keybind-btn' + (keybindCaptureAction === action ? ' capturing' : '')
    btn.dataset.bindAction = action
    btn.textContent = keybindCaptureAction === action ? 'Press key…' : formatKeyLabel(keybinds[action])
    btn.setAttribute('aria-label', `Bind key for ${label}`)
    btn.onclick = () => {
      keybindCaptureAction = keybindCaptureAction === action ? '' : action
      renderKeybindList()
    }
    row.append(nameEl, btn)
    list.append(row)
  }
}

function assignKeybind(action, normKey) {
  let clearedLabel = ''
  for (const [other, label] of KEYBIND_LABELS) {
    if (other !== action && keybinds[other] === normKey) {
      keybinds[other] = ''
      clearedLabel = label
    }
  }
  keybinds[action] = normKey
  keybindCaptureAction = ''
  saveKeybinds()
  renderKeybindList()
  renderShortcutsGrid()
  const myLabel = KEYBIND_LABELS.find(([a]) => a === action)?.[1] || action
  if (clearedLabel) note(`Bound ${formatKeyLabel(normKey)} to ${myLabel} (cleared ${clearedLabel})`)
  else note(`Bound ${formatKeyLabel(normKey)} to ${myLabel}`)
}

function executeKeybindAction(action) {
  switch (action) {
    case 'toggleMic':
      if (autoRaf !== null) stopAutoScroll()
      else if (session) stop()
      else start()
      return true
    case 'toggleAuto':
      toggleAutoScroll()
      return true
    case 'lineUp':
      move(-1)
      return true
    case 'lineDown':
      move(1)
      return true
    case 'paraUp':
      command('up', 1, 'paragraph')
      return true
    case 'paraDown':
      command('down', 1, 'paragraph')
      return true
    case 'restart':
      command('restart')
      return true
    case 'toggleReadAll':
      applyReadAll(!readAllMode)
      return true
    case 'toggleCamera':
      toggleCamera()
      return true
    case 'toggleMirror':
      toggleOrientation('mirror')
      note(isMirrored ? 'Mirrored horizontally' : 'Normal orientation')
      return true
    case 'toggleVertical':
      toggleOrientation('vertical')
      note(isVertical ? 'Flipped vertically' : 'Normal orientation')
      return true
    case 'togglePin':
      applyOnTop(!isOnTop)
      return true
    case 'wpmDown':
      setWpm(wpm - 10)
      note(`Speed · ${wpm} WPM`)
      return true
    case 'wpmUp':
      setWpm(wpm + 10)
      note(`Speed · ${wpm} WPM`)
      return true
    case 'openScript':
      $('edit').click()
      return true
    case 'focusMode':
      main.classList.toggle('focus')
      return true
    default:
      return false
  }
}

function initKeybindUI() {
  renderShortcutsGrid()
  renderKeybindList()
  if ($('resetKeybinds')) {
    $('resetKeybinds').onclick = () => {
      keybinds = Object.assign({}, DEFAULT_KEYBINDS)
      keybindCaptureAction = ''
      saveKeybinds()
      renderKeybindList()
      renderShortcutsGrid()
      note('Keybinds reset to defaults')
    }
  }
}

function extractSpokenPreviewTokens(text) {
  const out = []
  for (const rawLine of String(text || '').replace(/\r\n?/g, '\n').split('\n')) {
    const trimmed = rawLine.trim()
    if (!trimmed || DIVIDER_RE.test(trimmed)) continue
    const rest = rawLine.replace(SPEAKER_RE, '')
    CUE_TOKEN_RE.lastIndex = 0
    let m
    while ((m = CUE_TOKEN_RE.exec(rest)) !== null) {
      const token = m[0]
      if (token.startsWith('[') && token.endsWith(']')) continue
      if (m[1] !== undefined) {
        const inner = m[1]
        const trail = m[2] || ''
        const parts = inner.match(/\S+/g) || []
        parts.forEach((p, idx) => {
          out.push(idx === parts.length - 1 ? p + trail : p)
        })
        continue
      }
      out.push(token)
    }
  }
  return out
}

function setModelsNotice(msg, isWarn = false) {
  const el = $('modelsNotice')
  if (!el) return
  el.textContent = msg || ''
  el.hidden = !msg
  el.classList.toggle('warn', !!isWarn)
}

function renderLanguagePacks() {
  const list = $('langPackList')
  if (!list) return
  list.replaceChildren()
  if (!modelPacks.length) return
  const visible = modelPacks.filter(pack => pack.bundled || pack.installed || pack.id === activeModelId)
  for (const pack of visible) {
    const li = document.createElement('li')
    const isActive = pack.id === activeModelId
    const isBundled = !!pack.bundled
    const isInstalled = isBundled || !!pack.installed
    const isPinned = !!pack.sha256Pinned
    li.className = 'pack-item' + (isActive ? ' active' : '')

    const head = document.createElement('div')
    head.className = 'pack-head'
    const title = document.createElement('span')
    title.className = 'pack-title'
    title.textContent = pack.name || pack.label || pack.id
    head.append(title)

    const meta = document.createElement('div')
    meta.className = 'pack-meta'
    const packLabel = pack.label || pack.language
    if (packLabel) {
      const langSpan = document.createElement('span')
      langSpan.textContent = packLabel
      meta.append(langSpan)
    }
    const sizeMb = pack.sizeMb ?? pack.sizeMB
    if (pack.sizeLabel || sizeMb) {
      const sizeSpan = document.createElement('span')
      sizeSpan.textContent = pack.sizeLabel || `~${sizeMb} MB`
      meta.append(sizeSpan)
    }
    if (isActive) {
      const b = document.createElement('span')
      b.className = 'pack-badge active'
      b.textContent = 'Active'
      meta.append(b)
    }
    if (isBundled) {
      const b = document.createElement('span')
      b.className = 'pack-badge installed'
      b.textContent = 'Bundled'
      meta.append(b)
    } else if (isInstalled) {
      const b = document.createElement('span')
      b.className = 'pack-badge installed'
      b.textContent = 'Installed'
      meta.append(b)
    } else if (!isPinned) {
      const b = document.createElement('span')
      b.className = 'pack-badge manual'
      b.textContent = 'Manual install'
      meta.append(b)
    } else {
      const b = document.createElement('span')
      b.className = 'pack-badge'
      b.textContent = 'Not installed'
      meta.append(b)
    }

    const actions = document.createElement('div')
    actions.className = 'pack-actions'
    if (isInstalled && !isActive) {
      const useBtn = document.createElement('button')
      useBtn.type = 'button'
      useBtn.className = 'small'
      useBtn.textContent = 'Use'
      useBtn.onclick = () => selectModelPack(pack.id)
      actions.append(useBtn)
    }
    if (!isInstalled) {
      const instBtn = document.createElement('button')
      instBtn.type = 'button'
      instBtn.className = 'small'
      instBtn.textContent = 'Install'
      const canInstall = isPinned && pack.available !== false
      instBtn.disabled = !canInstall
      instBtn.title = canInstall
        ? 'Download and verify SHA-256 locally'
        : 'SHA-256 pin required — manual install supported'
      instBtn.onclick = () => installModelPack(pack.id)
      actions.append(instBtn)
    }
    if (!isBundled && isInstalled) {
      if (modelPendingRemoveId === pack.id) {
        const confirmBtn = document.createElement('button')
        confirmBtn.type = 'button'
        confirmBtn.className = 'small danger'
        confirmBtn.textContent = 'Confirm remove'
        confirmBtn.onclick = () => removeModelPack(pack.id)
        const cancelBtn = document.createElement('button')
        cancelBtn.type = 'button'
        cancelBtn.className = 'small'
        cancelBtn.textContent = 'Cancel'
        cancelBtn.onclick = () => { modelPendingRemoveId = ''; renderLanguagePacks() }
        actions.append(confirmBtn, cancelBtn)
      } else {
        const rmBtn = document.createElement('button')
        rmBtn.type = 'button'
        rmBtn.className = 'small danger'
        rmBtn.textContent = 'Remove'
        rmBtn.onclick = () => { modelPendingRemoveId = pack.id; renderLanguagePacks() }
        actions.append(rmBtn)
      }
    }

    li.append(head, meta)
    if (actions.childNodes.length) li.append(actions)
    list.append(li)
  }
}

async function loadModels() {
  if (CONFIG.mode === 'lan') return
  try {
    const data = await apiJson('/api/models')
    activeModelId = data?.activeId || 'en'
    modelPacks = Array.isArray(data?.packs) ? data.packs : []
    setModelsNotice('')
    renderLanguagePacks()
  } catch {
    modelPacks = []
    renderLanguagePacks()
    setModelsNotice('Language packs unavailable in this session.', false)
  }
}

async function selectModelPack(id) {
  try {
    const data = await apiJson('/api/models/select', {
      method: 'POST',
      body: JSON.stringify({ id }),
    })
    activeModelId = data?.activeId || id
    renderLanguagePacks()
    if (data?.restartRequired) {
      setModelsNotice('Restart Pace to apply the selected language pack.')
      note('Restart Pace to apply')
    } else {
      note('Language pack selected')
    }
  } catch (err) {
    setModelsNotice(err?.message || 'Could not select language pack.', true)
  }
}

async function installModelPack(id) {
  try {
    setModelsNotice('Installing and verifying SHA-256…')
    await apiJson('/api/models/install', {
      method: 'POST',
      body: JSON.stringify({ id }),
    })
    await loadModels()
    note('Language pack installed')
  } catch (err) {
    setModelsNotice(err?.message || 'Install unavailable.', true)
  }
}

async function removeModelPack(id) {
  try {
    await apiJson('/api/models/' + encodeURIComponent(id), { method: 'DELETE' })
    modelPendingRemoveId = ''
    await loadModels()
    note('Language pack removed')
  } catch (err) {
    modelPendingRemoveId = ''
    setModelsNotice(err?.message || 'Could not remove language pack.', true)
  }
}

function readNonNegFloat(key, min, max, fallback) {
  const raw = safeGetStorage(key)
  if (raw === null || String(raw).trim() === '') return fallback
  const v = Number(raw)
  if (!Number.isFinite(v)) return fallback
  return Math.max(min, Math.min(max, v))
}

function cleanPastedText(raw) {
  return String(raw || '')
    .replace(/^\uFEFF/, '')
    .replace(/\r\n?/g, '\n')
    .replace(/\n{3,}/g, '\n\n')
}

const SPEAKER_RE = /^(\s*)([A-Z][A-Z0-9 _-]{1,22}:)(?=\s|$)/
const DIVIDER_RE = /^(?:-{3,}|\*{3,})$/
const CUE_TOKEN_RE = /\[[^\]\n]{1,60}\]|\*\*([^*\n]+?)\*\*(\S*)|\S+/g

function countSpokenWords(text) {
  let count = 0
  for (const rawLine of String(text || '').replace(/\r\n?/g, '\n').split('\n')) {
    const trimmed = rawLine.trim()
    if (!trimmed || DIVIDER_RE.test(trimmed)) continue
    const withoutSpeaker = rawLine.replace(SPEAKER_RE, '')
    const withoutCues = withoutSpeaker.replace(/\[[^\]\n]{1,60}\]/g, ' ')
    const withoutBold = withoutCues.replace(/\*\*/g, '')
    const toks = withoutBold.match(/\S+/g) || []
    for (const tok of toks) {
      if (/[a-zA-Z0-9]/.test(tok)) count++
    }
  }
  return count
}

function bytesToBase64(bytes) {
  let bin = ''
  const chunk = 0x8000
  for (let i = 0; i < bytes.length; i += chunk) {
    bin += String.fromCharCode(...bytes.subarray(i, i + chunk))
  }
  return btoa(bin)
}

let paused = false
let session = null
let noteTimer = null
let cast = null
let activePairTab = 'display'
let sessionData = null
let connectedDevices = []

function safeGetStorage(key) {
  try { return localStorage.getItem(key) } catch { return null }
}
function safeSetStorage(key, value) {
  try { localStorage.setItem(key, String(value)) } catch {}
}

const THEMES = {
  paper: { bg: '#f6f4ef', text: '#18181b', dark: false, cursorFill: '#d92d20', cursorStroke: '#ffffff' },
  cobalt: { bg: '#0f141c', text: '#f1f5f9', dark: true, cursorFill: '#60a5fa', cursorStroke: '#0f141c' },
}
let currentTheme = THEMES[safeGetStorage('paceTheme')] ? safeGetStorage('paceTheme') : 'paper'
let currentWidth = ['lens', 'studio', 'wide'].includes(safeGetStorage('paceWidth')) ? safeGetStorage('paceWidth') : 'wide'
let readAllMode = safeGetStorage('paceReadAll') === 'true'
let isMirrored = false
let isVertical = false
let camStream = null
let camSelfie = safeGetStorage('paceCamSelfie') !== 'false'
let camLayout = ['side', 'top', 'pip'].includes(safeGetStorage('paceCamLayout')) ? safeGetStorage('paceCamLayout') : 'side'
let isOnTop = safeGetStorage('paceOnTop') === 'true'
let overlayOpacity = readClampedInt('paceOpacity', 35, 100, 100)
let eyelinePct = readClampedInt('paceEyeline', 15, 60, 35)
let recCountdownEnabled = safeGetStorage('paceRecCountdown') !== 'false'
let wpm = Math.max(80, Math.min(260, Number(safeGetStorage('paceWpm')) || 150))
let autoRaf = null
let autoLastTs = 0
let autoScrollPos = 0
let autoPausedByVoice = false
let inAutoTick = false

function clampInt(val, min, max, fallback) {
  if (!Number.isFinite(val)) return fallback
  return Math.max(min, Math.min(max, Math.round(val)))
}

function readClampedInt(key, min, max, fallback) {
  const raw = safeGetStorage(key)
  if (raw === null || String(raw).trim() === '') return fallback
  return clampInt(Number(raw), min, max, fallback)
}

function hasDesktopWindowApi() {
  return typeof window.pywebview?.api?.set_on_top === 'function'
}

function updatePinTooltip() {
  const btn = $('pinBtn')
  if (!btn) return
  btn.title = hasDesktopWindowApi() ? 'Always on top (T)' : 'Always on top (desktop app)'
}

function applyOnTop(next, silent = false) {
  isOnTop = !!next
  safeSetStorage('paceOnTop', String(isOnTop))
  if ($('pinBtn')) $('pinBtn').setAttribute('aria-pressed', String(isOnTop))
  updatePinTooltip()
  if (hasDesktopWindowApi()) {
    try {
      const res = window.pywebview?.api?.set_on_top?.(isOnTop)
      if (res && typeof res.catch === 'function') res.catch(() => {})
    } catch {}
    if (!silent) note(isOnTop ? 'Always on top · On' : 'Always on top · Off')
  } else if (!silent) {
    note('Always on top (desktop app)')
  }
}

function applyOpacity(pct, persist = true) {
  overlayOpacity = clampInt(Number(pct), 35, 100, 100)
  if (persist) safeSetStorage('paceOpacity', overlayOpacity)
  if ($('opacitySlider')) $('opacitySlider').value = String(overlayOpacity)
  if ($('opacityVal')) $('opacityVal').textContent = overlayOpacity + '%'
  try {
    const res = window.pywebview?.api?.set_opacity?.(overlayOpacity / 100)
    if (res && typeof res.catch === 'function') res.catch(() => {})
  } catch {}
}

async function syncDesktopWindowState() {
  updatePinTooltip()
  const hasSavedTop = safeGetStorage('paceOnTop') !== null
  const hasSavedOpacity = safeGetStorage('paceOpacity') !== null
  if (hasSavedTop && hasDesktopWindowApi()) {
    applyOnTop(isOnTop, true)
  }
  if (hasSavedOpacity && typeof window.pywebview?.api?.set_opacity === 'function') {
    applyOpacity(overlayOpacity, false)
  }
  if ((!hasSavedTop || !hasSavedOpacity) && typeof window.pywebview?.api?.get_window_state === 'function') {
    try {
      const st = await window.pywebview.api.get_window_state()
      if (!hasSavedTop && typeof st?.onTop === 'boolean') {
        isOnTop = st.onTop
        if ($('pinBtn')) $('pinBtn').setAttribute('aria-pressed', String(isOnTop))
      }
      if (!hasSavedOpacity && Number.isFinite(st?.opacity)) {
        overlayOpacity = clampInt(st.opacity * 100, 35, 100, 100)
        if ($('opacitySlider')) $('opacitySlider').value = String(overlayOpacity)
        if ($('opacityVal')) $('opacityVal').textContent = overlayOpacity + '%'
      }
    } catch {}
  }
}

function applyEyeline(pct) {
  eyelinePct = clampInt(Number(pct), 15, 60, 35)
  safeSetStorage('paceEyeline', eyelinePct)
  document.documentElement.style.setProperty('--eyeline', eyelinePct + '%')
  if ($('eyelineSlider')) $('eyelineSlider').value = String(eyelinePct)
  if ($('eyelineVal')) $('eyelineVal').textContent = eyelinePct + '%'
  if (nodes.length) requestAnimationFrame(layout)
}

function makeArrowCursor(fill, stroke) {
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32" viewBox="0 0 28 28"><path d="M4 2l19 11.8-8.2 1.7-3.9 8.1L4 2z" fill="${fill}" stroke="${stroke}" stroke-width="2" stroke-linejoin="round"/></svg>`
  return `url("data:image/svg+xml,${encodeURIComponent(svg)}") 4 2, pointer`
}

function applyTheme(name) {
  const key = THEMES[name] ? name : 'paper'
  currentTheme = key
  const t = THEMES[key]
  document.documentElement.dataset.theme = key
  const metaTheme = document.querySelector('meta[name="theme-color"]')
  if (metaTheme) metaTheme.setAttribute('content', t.bg)
  safeSetStorage('paceTheme', key)
  for (const btn of document.querySelectorAll('[data-theme-choice]')) {
    btn.setAttribute('aria-pressed', String(btn.dataset.themeChoice === key))
  }
  if (stage) {
    stage.style.cursor = makeArrowCursor(t.cursorFill, t.cursorStroke)
  }
  try {
    window.pywebview?.api?.set_theme?.(t.bg, t.dark, t.text)
  } catch {}
}

function applyWidth(w) {
  const key = ['lens', 'studio', 'wide'].includes(w) ? w : 'wide'
  currentWidth = key
  document.documentElement.dataset.width = key
  safeSetStorage('paceWidth', key)
  for (const btn of document.querySelectorAll('[data-width]')) {
    btn.setAttribute('aria-pressed', String(btn.dataset.width === key))
  }
  if (nodes.length) requestAnimationFrame(layout)
  publish()
}

function applyReadAll(on, silent = false) {
  readAllMode = !!on
  safeSetStorage('paceReadAll', String(readAllMode))
  stage?.classList.toggle('read-all', readAllMode)
  if ($('readAll')) $('readAll').setAttribute('aria-pressed', String(readAllMode))
  if (readAllMode) {
    copy.style.transform = ''
    stage.scrollTop = 0
  } else if (lines.length) {
    show()
  }
  publish()
  if (!silent) note(readAllMode ? 'Read all · Full script lit' : 'Focus line mode')
}

function formatClockShort(totalSec) {
  const s = Math.max(0, Math.round(totalSec))
  const m = Math.floor(s / 60)
  const r = s % 60
  return `${m}:${String(r).padStart(2, '0')}`
}

function setTargetDuration(minutes) {
  targetMin = Math.max(0, Math.min(120, Number.isFinite(Number(minutes)) ? Number(minutes) : 0))
  safeSetStorage('paceTargetMin', targetMin)
  if ($('targetDuration')) $('targetDuration').value = String(targetMin)
  if ($('targetDurVal')) {
    $('targetDurVal').textContent = targetMin > 0 ? formatClockShort(targetMin * 60) : 'Off'
  }
  updateEditorStats()
  updateTakeClock()
}

function updateEditorStats() {
  const el = $('editorStats')
  if (!el || !area) return
  const count = countSpokenWords(area.value)
  if (!count) { el.textContent = '0 words'; return }
  const secs = Math.max(1, Math.round((count / wpm) * 60))
  let text = `${count} word${count === 1 ? '' : 's'} · ~${formatClockShort(secs)}`
  if (targetMin > 0) {
    const diff = secs - Math.round(targetMin * 60)
    if (diff > 0) text += ` (+${formatClockShort(diff)} over)`
    else if (diff < 0) text += ` (${formatClockShort(-diff)} under)`
    else text += ' (on target)'
  }
  el.textContent = text
}

function resetTakeTimer() {
  takeTimerElapsedMs = 0
  takeTimerStartedAt = (session && !paused) || autoRaf !== null ? Date.now() : 0
  rollingPaceSamples = []
  paceLastPartialWords = 0
  updateTakeClock()
}

function syncTakeTimerState() {
  const running = Boolean((session && !paused) || autoRaf !== null)
  const now = Date.now()
  if (running) {
    if (!takeTimerStartedAt) takeTimerStartedAt = now
    if (takeTimerInterval === null) {
      takeTimerInterval = setInterval(updateTakeClock, 500)
    }
  } else {
    if (takeTimerStartedAt) {
      takeTimerElapsedMs += Math.max(0, now - takeTimerStartedAt)
      takeTimerStartedAt = 0
    }
    if (takeTimerInterval !== null) {
      clearInterval(takeTimerInterval)
      takeTimerInterval = null
    }
  }
  updateTakeClock()
}

function recordPaceSpeech(text, isFinal, now = Date.now()) {
  const wc = countTakeWords(text)
  const delta = isFinal ? Math.max(0, wc - paceLastPartialWords) : Math.max(0, wc - paceLastPartialWords)
  if (delta > 0) {
    rollingPaceSamples.push({ ts: now, words: delta })
  }
  paceLastPartialWords = isFinal ? 0 : wc
  const cutoff = now - 15000
  while (rollingPaceSamples.length && rollingPaceSamples[0].ts < cutoff) {
    rollingPaceSamples.shift()
  }
}

function computeRollingWpm(now = Date.now()) {
  const cutoff = now - 15000
  while (rollingPaceSamples.length && rollingPaceSamples[0].ts < cutoff) {
    rollingPaceSamples.shift()
  }
  if (!rollingPaceSamples.length) return 0
  const sumWords = rollingPaceSamples.reduce((acc, s) => acc + s.words, 0)
  const spanMs = Math.max(3000, Math.min(15000, now - rollingPaceSamples[0].ts))
  return Math.round((sumWords / (spanMs / 1000)) * 60)
}

function remainingSpokenWords() {
  if (!nodes.length) return 0
  let rem = 0
  for (let i = pos; i < nodes.length; i++) {
    if (/[a-zA-Z0-9]/.test(nodes[i].textContent || '')) rem++
  }
  return rem
}

function updateTakeClock() {
  const clockEl = $('takeClock')
  const badgeEl = $('paceBadge')
  if (!clockEl || !badgeEl) return
  const now = Date.now()
  const running = Boolean((session && !paused) || autoRaf !== null)
  const elapsedMs = takeTimerElapsedMs + (takeTimerStartedAt ? Math.max(0, now - takeTimerStartedAt) : 0)
  const hasActivity = running || elapsedMs > 0 || targetMin > 0
  if (!hasActivity || !nodes.length) {
    clockEl.hidden = true
    badgeEl.hidden = true
    return
  }

  const elapsedSec = elapsedMs / 1000
  const rolling = session && !paused ? computeRollingWpm(now) : (autoRaf !== null ? wpm : 0)
  const estRate = rolling >= 30 && rolling <= 350 ? rolling : wpm
  const remWords = remainingSpokenWords()
  const remSec = estRate > 0 ? Math.round((remWords / estRate) * 60) : 0

  if (targetMin > 0) {
    const targetSec = Math.round(targetMin * 60)
    const diff = Math.round(elapsedSec) - targetSec
    clockEl.textContent = diff > 0
      ? `${formatClockShort(elapsedSec)} · +${formatClockShort(diff)} over`
      : `${formatClockShort(elapsedSec)} · ${formatClockShort(-diff)} left`
  } else {
    clockEl.textContent = `${formatClockShort(elapsedSec)} · ~${formatClockShort(remSec)} left`
  }
  clockEl.hidden = false

  if (running && ((session && !paused && elapsedSec >= 3 && rolling > 0) || autoRaf !== null)) {
    let refWpm = wpm
    if (targetMin > 0 && remWords > 0) {
      const targetRemSec = targetMin * 60 - elapsedSec
      if (targetRemSec > 5) refWpm = Math.max(80, Math.min(260, (remWords / targetRemSec) * 60))
    }
    const diffRatio = (rolling - refWpm) / Math.max(1, refWpm)
    if (diffRatio > 0.18) {
      badgeEl.textContent = `Too fast · ${rolling}`
      badgeEl.className = 'pace-badge fast'
    } else if (diffRatio < -0.18) {
      badgeEl.textContent = `Slow · ${rolling}`
      badgeEl.className = 'pace-badge slow'
    } else {
      badgeEl.textContent = `On pace · ${rolling}`
      badgeEl.className = 'pace-badge good'
    }
    badgeEl.hidden = false
  } else {
    badgeEl.hidden = true
  }
}

function stopAutoScroll(keepVoicePause = false) {
  if (!keepVoicePause) autoPausedByVoice = false
  if (autoRaf !== null) {
    cancelAnimationFrame(autoRaf)
    autoRaf = null
  }
  main.classList.remove('auto-on')
  if ($('autoBtn')) $('autoBtn').setAttribute('aria-pressed', 'false')
  status()
}

function startAutoScroll(resumeExact = false) {
  if (autoRaf !== null) return
  autoPausedByVoice = false
  autoLastTs = performance.now()
  if (!resumeExact) {
    if (readAllMode) {
      autoScrollPos = stage.scrollTop
    } else if (lines.length) {
      autoScrollPos = lines[line]?.y ?? 0
    }
  }
  if (readAllMode) {
    const maxScroll = Math.max(0, stage.scrollHeight - stage.clientHeight)
    if (maxScroll <= 0) { note('Nothing to scroll'); return }
  } else if (!lines.length || lines.at(-1).y <= lines[0].y) {
    note('Single line · Nothing to scroll')
    return
  }

  main.classList.add('auto-on')
  if ($('autoBtn')) $('autoBtn').setAttribute('aria-pressed', 'true')
  note(`Auto-scroll · ${wpm} WPM`)

  const tick = ts => {
    if (autoRaf === null) return
    inAutoTick = true
    const dt = Math.min(0.1, Math.max(0, (ts - autoLastTs) / 1000))
    autoLastTs = ts
    const avgWordsPerLine = Math.max(3, nodes.length / Math.max(1, lines.length))
    const lineHeight = size * 1.38
    const pxPerSec = (wpm / 60) * (lineHeight / avgWordsPerLine)
    autoScrollPos += pxPerSec * dt

    if (readAllMode) {
      const maxScroll = Math.max(0, stage.scrollHeight - stage.clientHeight)
      if (autoScrollPos >= maxScroll) {
        stage.scrollTop = maxScroll
        inAutoTick = false
        stopAutoScroll()
        note('End of script')
        return
      }
      stage.scrollTop = autoScrollPos
    } else if (lines.length) {
      const maxLine = lines.length - 1
      const lastY = lines[maxLine].y
      if (autoScrollPos >= lastY) {
        pos = lines[maxLine].i
        show()
        inAutoTick = false
        stopAutoScroll()
        note('End of script')
        return
      }
      copy.style.transform = 'translateY(' + (lines[0].y - autoScrollPos) + 'px)'
      const newLine = Math.max(0, lines.findLastIndex(l => l.y <= autoScrollPos + lineHeight * 0.2))
      if (newLine !== line) {
        line = newLine
        pos = lines[line].i
        const end = lines[line + 1]?.i ?? nodes.length
        for (let i = 0; i < nodes.length; i++) {
          const base = i < lines[line].i ? 'past' : i < end ? 'current' : ''
          const cls = nodes[i].dataset.emph ? (base ? 'emph ' + base : 'emph') : base
          if (nodes[i].className !== cls) nodes[i].className = cls
        }
        $('bar').style.width = (100 * (pos + 1) / nodes.length) + '%'
        publish()
      }
    }
    inAutoTick = false
    autoRaf = requestAnimationFrame(tick)
  }
  autoRaf = requestAnimationFrame(tick)
  status()
}

function toggleAutoScroll() {
  if (autoRaf !== null) {
    stopAutoScroll()
    note('Auto-scroll paused')
  } else {
    startAutoScroll()
  }
}

function setWpm(next) {
  wpm = Math.max(80, Math.min(260, Math.round(next / 10) * 10))
  safeSetStorage('paceWpm', wpm)
  if ($('wpmSlider')) $('wpmSlider').value = String(wpm)
  if ($('wpmVal')) $('wpmVal').textContent = wpm + ' WPM'
  updateEditorStats()
  updateTakeClock()
  publish()
}



/* ---------- Optional Camera Preview, Layouts & Local Practice Recording ---------- */

const FILLER_RE = /\b(?:um|uh|er|ah|like)\b/gi

let countdownTimer = null
let recSessionId = 0
let recStarting = false
let recActive = false
let recRecorder = null
let recSession = null
let recClockTimer = null
let takeBlob = null
let takeBlobUrl = ''
let takeStats = null

function readSavedPipPos() {
  try {
    const raw = safeGetStorage('paceCamPipPos')
    if (!raw) return null
    const parsed = JSON.parse(raw)
    if (Number.isFinite(parsed?.x) && Number.isFinite(parsed?.y)) {
      return { x: parsed.x, y: parsed.y }
    }
  } catch {}
  return null
}

function clampPipPosition(x, y) {
  const ws = $('workspace')
  const pane = $('camPane')
  if (!ws || !pane) return { x: 0, y: 0 }
  const maxX = Math.max(0, ws.clientWidth - pane.offsetWidth)
  const maxY = Math.max(0, ws.clientHeight - pane.offsetHeight)
  return {
    x: Math.max(0, Math.min(maxX, Math.round(x))),
    y: Math.max(0, Math.min(maxY, Math.round(y))),
  }
}

function positionPipPane(savedPos = null) {
  const ws = $('workspace')
  const pane = $('camPane')
  if (!ws || !pane || camLayout !== 'pip' || pane.hidden) return
  const posObj = savedPos || readSavedPipPos()
  const baseX = posObj ? posObj.x : Math.max(0, (ws.clientWidth - pane.offsetWidth) / 2)
  const baseY = posObj ? posObj.y : 10
  const clamped = clampPipPosition(baseX, baseY)
  pane.style.left = clamped.x + 'px'
  pane.style.top = clamped.y + 'px'
}

function applyCamLayout(mode, silent = false) {
  camLayout = ['side', 'top', 'pip'].includes(mode) ? mode : 'side'
  safeSetStorage('paceCamLayout', camLayout)
  const ws = $('workspace')
  const pane = $('camPane')
  if (ws) ws.dataset.camLayout = camLayout
  for (const btn of document.querySelectorAll('button[data-cam-layout]')) {
    btn.setAttribute('aria-pressed', String(btn.dataset.camLayout === camLayout))
  }
  if (pane) {
    if (camLayout === 'pip') {
      requestAnimationFrame(() => positionPipPane())
    } else {
      pane.style.left = ''
      pane.style.top = ''
    }
  }
  if (nodes.length) requestAnimationFrame(layout)
}

function initPipDrag() {
  const pane = $('camPane')
  const frame = pane?.querySelector('.cam-frame')
  if (!pane || !frame) return
  let drag = null

  frame.addEventListener('pointerdown', e => {
    if (camLayout !== 'pip' || e.button !== 0) return
    if (e.target?.closest?.('button, select, option, input, a')) return
    const ws = $('workspace')
    if (!ws) return
    const wsRect = ws.getBoundingClientRect()
    const paneRect = pane.getBoundingClientRect()
    drag = {
      pointerId: e.pointerId,
      offsetX: e.clientX - paneRect.left,
      offsetY: e.clientY - paneRect.top,
      wsLeft: wsRect.left,
      wsTop: wsRect.top,
    }
    frame.classList.add('dragging')
    try { frame.setPointerCapture(e.pointerId) } catch {}
    e.preventDefault()
  })

  frame.addEventListener('pointermove', e => {
    if (!drag || e.pointerId !== drag.pointerId) return
    const nextX = e.clientX - drag.wsLeft - drag.offsetX
    const nextY = e.clientY - drag.wsTop - drag.offsetY
    const clamped = clampPipPosition(nextX, nextY)
    pane.style.left = clamped.x + 'px'
    pane.style.top = clamped.y + 'px'
  })

  const endDrag = e => {
    if (!drag || e.pointerId !== drag.pointerId) return
    frame.classList.remove('dragging')
    try { frame.releasePointerCapture(e.pointerId) } catch {}
    const x = parseFloat(pane.style.left) || 0
    const y = parseFloat(pane.style.top) || 0
    const clamped = clampPipPosition(x, y)
    pane.style.left = clamped.x + 'px'
    pane.style.top = clamped.y + 'px'
    safeSetStorage('paceCamPipPos', JSON.stringify(clamped))
    drag = null
  }
  frame.addEventListener('pointerup', endDrag)
  frame.addEventListener('pointercancel', endDrag)
}

function formatTakeDuration(ms) {
  const totalSec = Math.max(0, Math.floor(ms / 1000))
  const m = Math.floor(totalSec / 60)
  const s = totalSec % 60
  return String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0')
}

function countTakeWords(text) {
  const m = String(text || '').trim().match(/\S+/g)
  return m ? m.length : 0
}

function countTakeFillers(text) {
  const m = String(text || '').match(FILLER_RE)
  return m ? m.length : 0
}

function newTakeStats(startedAt = Date.now()) {
  return {
    startedAt,
    endedAt: 0,
    finalWords: 0,
    partialWords: 0,
    finalFillers: 0,
    partialFillers: 0,
    pauses: 0,
    lastSpeechTs: 0,
    lastSpeechText: '',
    hadVoice: false,
    hasAudio: false,
  }
}

function computeTakeSummary(stats, now = Date.now()) {
  if (!stats) return { durationMs: 0, words: 0, wpm: 0, pauses: 0, fillers: 0, hadVoice: false }
  const end = stats.endedAt || now
  const durationMs = Math.max(0, end - stats.startedAt)
  const durationSec = durationMs / 1000
  const totalWords = stats.finalWords + stats.partialWords
  const totalFillers = stats.finalFillers + stats.partialFillers
  const actualWpm = durationSec > 0.25 && totalWords > 0 ? Math.round((totalWords / durationSec) * 60) : 0
  return { durationMs, words: totalWords, wpm: actualWpm, pauses: stats.pauses, fillers: totalFillers, hadVoice: stats.hadVoice }
}

function recordTakeTranscript(text, isFinal, now = Date.now()) {
  if (!recActive || !takeStats) return
  const clean = String(text || '').trim()
  if (clean) {
    takeStats.hadVoice = true
    if (clean !== takeStats.lastSpeechText) {
      if (takeStats.lastSpeechTs > 0 && now - takeStats.lastSpeechTs >= 1500) {
        takeStats.pauses++
      }
      takeStats.lastSpeechTs = now
      takeStats.lastSpeechText = clean
    }
  }
  const wc = countTakeWords(clean)
  const fc = countTakeFillers(clean)
  if (isFinal) {
    takeStats.finalWords += wc
    takeStats.finalFillers += fc
    takeStats.partialWords = 0
    takeStats.partialFillers = 0
    takeStats.lastSpeechText = ''
  } else {
    takeStats.partialWords = wc
    takeStats.partialFillers = fc
  }
  updateRecHud()
}

function updateRecHud() {
  const hud = $('recHud')
  if (!hud || !recActive || !takeStats) return
  const summary = computeTakeSummary(takeStats)
  const clock = formatTakeDuration(summary.durationMs)
  hud.textContent = summary.hadVoice ? `${clock} · ${summary.wpm} WPM` : clock
}

function setRecordingUi(active) {
  const btn = $('camRecordBtn')
  const hud = $('recHud')
  const frame = $('camPane')?.querySelector('.cam-frame')
  if (btn) {
    btn.setAttribute('aria-pressed', String(active))
    btn.setAttribute('aria-label', active ? 'Stop recording' : 'Record local practice take')
    btn.title = active ? 'Stop recording & review' : 'Record local practice take'
    const labelSpan = btn.querySelector('span:last-child')
    if (labelSpan) labelSpan.textContent = active ? 'Stop' : 'Rec'
  }
  if (hud) hud.hidden = !active
  if (frame) frame.classList.toggle('is-recording', active)
}

function pickRecorderMimeType(hasAudio) {
  if (typeof MediaRecorder === 'undefined') return null
  const candidates = hasAudio
    ? ['video/webm;codecs=vp9,opus', 'video/webm;codecs=vp8,opus', 'video/webm;codecs=vp9', 'video/webm;codecs=vp8', 'video/webm']
    : ['video/webm;codecs=vp9', 'video/webm;codecs=vp8', 'video/webm']
  if (typeof MediaRecorder.isTypeSupported !== 'function') return ''
  for (const type of candidates) {
    try {
      if (MediaRecorder.isTypeSupported(type)) return type
    } catch {}
  }
  return ''
}

function stopTracks(stream) {
  if (!stream) return
  stream.getTracks().forEach(t => { try { t.stop() } catch {} })
}

function clearRecClock() {
  if (recClockTimer !== null) {
    clearInterval(recClockTimer)
    recClockTimer = null
  }
}

function cleanupRecSession(rs) {
  if (!rs) return
  stopTracks(rs.audioStream)
  rs.audioStream = null
  rs.chunks = []
  if (recSession === rs) {
    clearRecClock()
    recSession = null
    recRecorder = null
    recActive = false
    setRecordingUi(false)
  }
}

function cancelCountdown(silent = false) {
  if (countdownTimer !== null) {
    clearInterval(countdownTimer)
    countdownTimer = null
  }
  const overlay = $('countdownOverlay')
  const wasVisible = overlay && !overlay.hidden
  if (overlay) overlay.hidden = true
  recSessionId++
  recStarting = false
  if (wasVisible && !silent) note('Recording canceled')
}

function revokeTakeUrl() {
  const vid = $('takeVideo')
  if (vid) {
    try { vid.pause() } catch {}
    vid.removeAttribute('src')
    try { vid.load() } catch {}
  }
  if (takeBlobUrl) {
    try { URL.revokeObjectURL(takeBlobUrl) } catch {}
    takeBlobUrl = ''
  }
  takeBlob = null
}

function openTakeReview(blob, stats, isVideoOnly) {
  const dlg = $('takeReview')
  if (!dlg) return
  revokeTakeUrl()
  takeBlob = blob
  takeBlobUrl = URL.createObjectURL(blob)
  const vid = $('takeVideo')
  if (vid) vid.src = takeBlobUrl

  const summary = computeTakeSummary(stats)
  if ($('takeDuration')) $('takeDuration').textContent = formatTakeDuration(summary.durationMs)
  if ($('takeWords')) $('takeWords').textContent = String(summary.words)
  if ($('takeWpm')) $('takeWpm').textContent = summary.hadVoice ? String(summary.wpm) : '—'
  if ($('takePauses')) $('takePauses').textContent = String(summary.pauses)
  if ($('takeFillers')) $('takeFillers').textContent = String(summary.fillers)

  const notes = []
  if (isVideoOnly) notes.push('Recorded video only (microphone unavailable or denied).')
  if (!summary.hadVoice) notes.push('Start mic during a take to track live WPM, pauses, and filler words.')
  if ($('takeAudioNote')) {
    $('takeAudioNote').textContent = notes.join(' ')
    $('takeAudioNote').hidden = !notes.length
  }
  if (!dlg.open) dlg.showModal()
  publish()
}

function downloadTake() {
  if (!takeBlobUrl) return
  const d = new Date()
  const stamp = [
    d.getFullYear(),
    String(d.getMonth() + 1).padStart(2, '0'),
    String(d.getDate()).padStart(2, '0'),
    String(d.getHours()).padStart(2, '0') + String(d.getMinutes()).padStart(2, '0'),
  ].join('-')
  const a = document.createElement('a')
  a.href = takeBlobUrl
  a.download = `pace-take-${stamp}.webm`
  document.body.append(a)
  a.click()
  a.remove()
}

function stopRecording({ suppressReview = false } = {}) {
  cancelCountdown(true)
  const rs = recSession
  const recorder = recRecorder
  if (!rs && !recorder && !recActive) {
    setRecordingUi(false)
    return
  }
  clearRecClock()
  if (rs) {
    rs.suppressReview = suppressReview
    if (!rs.stats.endedAt) rs.stats.endedAt = Date.now()
  } else if (takeStats && !takeStats.endedAt) {
    takeStats.endedAt = Date.now()
  }
  // Detach globals immediately so starting a new take cannot collide with this take's async onstop.
  recSession = null
  recRecorder = null
  recActive = false
  setRecordingUi(false)
  const targetRecorder = rs?.recorder || recorder
  if (targetRecorder && targetRecorder.state !== 'inactive') {
    try {
      targetRecorder.stop()
    } catch {
      cleanupRecSession(rs)
    }
  } else {
    cleanupRecSession(rs)
  }
}

async function beginMediaRecording(mySessionId) {
  if (!camStream || recSessionId !== mySessionId || recStarting) return
  if (typeof MediaRecorder === 'undefined') {
    note('Recording not supported in this browser')
    return
  }

  recStarting = true
  let audioStream = null
  let hasAudio = false
  try {
    const micId = $('micSelect')?.value || ''
    const proc = Boolean($('micProcessing')?.checked)
    const audioConstraints = { echoCancellation: proc, noiseSuppression: proc, autoGainControl: proc }
    if (micId) audioConstraints.deviceId = { exact: micId }
    audioStream = await navigator.mediaDevices.getUserMedia({ audio: audioConstraints, video: false })
    hasAudio = audioStream.getAudioTracks().length > 0
    if (!hasAudio) {
      stopTracks(audioStream)
      audioStream = null
    }
  } catch {
    audioStream = null
    hasAudio = false
  } finally {
    if (recSessionId === mySessionId) recStarting = false
  }

  if (recSessionId !== mySessionId || !camStream) {
    stopTracks(audioStream)
    return
  }

  const videoTracks = camStream.getVideoTracks()
  if (!videoTracks.length) {
    stopTracks(audioStream)
    note('No active video track to record')
    return
  }

  const tracks = hasAudio ? [...videoTracks, ...audioStream.getAudioTracks()] : [...videoTracks]
  const combined = new MediaStream(tracks)
  const mimeType = pickRecorderMimeType(hasAudio)
  let recorder
  try {
    recorder = mimeType ? new MediaRecorder(combined, { mimeType }) : new MediaRecorder(combined)
  } catch {
    try {
      recorder = new MediaRecorder(combined)
    } catch (err) {
      stopTracks(audioStream)
      note('Could not start recorder · ' + (err?.name || 'error'))
      return
    }
  }

  const capturedStats = newTakeStats(Date.now())
  capturedStats.hasAudio = hasAudio
  const rs = {
    id: mySessionId,
    recorder,
    audioStream,
    videoOnly: !hasAudio,
    mimeType,
    chunks: [],
    stats: capturedStats,
    suppressReview: false,
  }

  recorder.ondataavailable = e => {
    if (e.data && e.data.size > 0) rs.chunks.push(e.data)
  }
  recorder.onerror = () => {
    cleanupRecSession(rs)
    note('Recording error occurred')
  }
  recorder.onstop = () => {
    const chunks = rs.chunks.slice()
    const stats = rs.stats
    const suppress = rs.suppressReview
    const videoOnly = rs.videoOnly
    const type = rs.recorder.mimeType || rs.mimeType || 'video/webm'
    cleanupRecSession(rs)
    if (!stats.endedAt) stats.endedAt = Date.now()
    if (suppress || !chunks.length) return
    const blob = new Blob(chunks, { type })
    openTakeReview(blob, stats, videoOnly)
  }

  try {
    recorder.start(250)
  } catch (err) {
    stopTracks(audioStream)
    note('Could not start recording · ' + (err?.name || 'error'))
    return
  }

  recSession = rs
  recRecorder = recorder
  takeStats = capturedStats
  recActive = true
  setRecordingUi(true)
  updateRecHud()
  clearRecClock()
  recClockTimer = setInterval(updateRecHud, 500)
  if (rs.videoOnly) note('Mic unavailable · Recording video only')
  else note('Recording locally…')
}

function startRecording() {
  if (recActive) {
    stopRecording()
    return
  }
  if (recStarting || countdownTimer !== null) {
    cancelCountdown()
    return
  }
  if (!camStream) {
    note('Turn on camera first to record')
    return
  }
  if (typeof MediaRecorder === 'undefined') {
    note('Recording not supported in this browser')
    return
  }
  const mySessionId = ++recSessionId
  if (!recCountdownEnabled) {
    beginMediaRecording(mySessionId)
    return
  }
  const overlay = $('countdownOverlay')
  const numEl = $('countdownNum')
  if (!overlay || !numEl) {
    beginMediaRecording(mySessionId)
    return
  }
  let remaining = 3
  numEl.textContent = String(remaining)
  overlay.hidden = false
  countdownTimer = setInterval(() => {
    remaining--
    if (remaining <= 0) {
      clearInterval(countdownTimer)
      countdownTimer = null
      overlay.hidden = true
      beginMediaRecording(mySessionId)
      return
    }
    numEl.textContent = String(remaining)
  }, 1000)
}

async function populateCamDevices() {
  const select = $('camSelect')
  if (!select || !navigator.mediaDevices?.enumerateDevices) return
  try {
    const devices = await navigator.mediaDevices.enumerateDevices()
    const cams = devices.filter(d => d.kind === 'videoinput')
    if (cams.length <= 1) { select.hidden = true; return }
    const saved = safeGetStorage('paceCamId') || ''
    select.replaceChildren()
    cams.forEach((cam, idx) => {
      const opt = document.createElement('option')
      opt.value = cam.deviceId
      opt.textContent = cam.label || ('Camera ' + (idx + 1))
      select.append(opt)
    })
    select.value = cams.some(c => c.deviceId === saved) ? saved : cams[0].deviceId
    select.hidden = false
  } catch {}
}

function stopCamera(silent = false, suppressReview = false) {
  cancelCountdown(true)
  if (recRecorder || recActive) stopRecording({ suppressReview })
  if (camStream) {
    camStream.getTracks().forEach(t => { try { t.stop() } catch {} })
    camStream = null
  }
  const video = $('camVideo')
  if (video) video.srcObject = null
  if ($('camPane')) $('camPane').hidden = true
  if ($('workspace')) $('workspace').classList.remove('cam-on')
  if ($('camBtn')) $('camBtn').setAttribute('aria-pressed', 'false')
  if (nodes.length) requestAnimationFrame(layout)
  if (!silent) note('Camera off')
}

async function startCamera(deviceIdOverride) {
  if (!navigator.mediaDevices?.getUserMedia) {
    note('Camera not supported in this window')
    return
  }
  if (camStream) stopCamera(true)
  const preferredId = deviceIdOverride !== undefined ? deviceIdOverride : (safeGetStorage('paceCamId') || '')
  const videoConstraints = { width: { ideal: 1280 }, height: { ideal: 720 } }
  if (preferredId) videoConstraints.deviceId = { exact: preferredId }
  try {
    let stream
    try {
      stream = await navigator.mediaDevices.getUserMedia({ video: videoConstraints, audio: false })
    } catch (err) {
      if (preferredId && (err.name === 'OverconstrainedError' || err.name === 'NotFoundError')) {
        safeSetStorage('paceCamId', '')
        stream = await navigator.mediaDevices.getUserMedia({ video: true, audio: false })
      } else {
        throw err
      }
    }
    camStream = stream
    const video = $('camVideo')
    if (video) {
      video.srcObject = stream
      video.classList.toggle('selfie', camSelfie)
      video.play().catch(() => {})
    }
    if ($('camFlip')) $('camFlip').setAttribute('aria-pressed', String(camSelfie))
    if ($('camPane')) $('camPane').hidden = false
    if ($('workspace')) $('workspace').classList.add('cam-on')
    if ($('camBtn')) $('camBtn').setAttribute('aria-pressed', 'true')
    applyCamLayout(camLayout, true)
    populateCamDevices()
    if (nodes.length) requestAnimationFrame(layout)
    note('Camera on')
  } catch (err) {
    stopCamera(true)
    const msg = err?.name === 'NotAllowedError'
      ? 'Allow camera access in Windows privacy settings'
      : err?.name === 'NotFoundError'
      ? 'No camera found'
      : 'Could not start camera · ' + (err?.name || 'error')
    note(msg)
  }
}

function toggleCamera() {
  if (camStream) stopCamera()
  else startCamera()
}

function note(msg) {
  const el = $('note')
  el.textContent = msg
  el.hidden = false
  clearTimeout(noteTimer)
  noteTimer = setTimeout(() => { el.hidden = true }, 3500)
}

/* ---------- Shared Normalizer (script + ASR) ---------- */

const ONES = ['', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine',
  'ten', 'eleven', 'twelve', 'thirteen', 'fourteen', 'fifteen', 'sixteen', 'seventeen', 'eighteen', 'nineteen']
const TENS = ['', '', 'twenty', 'thirty', 'forty', 'fifty', 'sixty', 'seventy', 'eighty', 'ninety']

const ABBREVIATIONS = {
  mr: ['mister'],
  mrs: ['missus'],
  ms: ['miss'],
  dr: ['doctor'],
  prof: ['professor'],
}

const CURRENCIES = {
  '$': ['dollar', 'dollars'],
  '€': ['euro', 'euros'],
  '£': ['pound', 'pounds'],
}

const HOMOPHONES = {
  to: 'to', two: 'to', too: 'to',
  there: 'there', their: 'there', theyre: 'there',
  your: 'your', youre: 'your',
  four: 'for', for: 'for',
  one: 'one', won: 'one',
  write: 'right', right: 'right',
  no: 'no', know: 'no',
  be: 'be', bee: 'be',
  by: 'by', buy: 'by', bye: 'by',
  new: 'new', knew: 'new',
}

function canonical(w) {
  return Object.hasOwn(HOMOPHONES, w) ? HOMOPHONES[w] : w
}

let personalAliases = Object.create(null)

function phonetic(raw) {
  let w = String(raw || '').toLowerCase().replace(/[^a-z]/g, '')
  if (w.length < 2) return w
  w = w
    .replace(/^kn/, 'n')
    .replace(/^wr/, 'r')
    .replace(/^wh/, 'w')
    .replace(/ph/g, 'f')
    .replace(/qu/g, 'kw')
    .replace(/th/g, 't')
    .replace(/sh/g, 's')
    .replace(/ch/g, 'c')
    .replace(/dg/g, 'j')
    .replace(/ck/g, 'k')
    .replace(/c(?=[eiy])/g, 's')
    .replace(/c/g, 'k')
    .replace(/w/g, 'v')
    .replace(/z/g, 's')
    .replace(/b/g, 'p')
    .replace(/d/g, 't')
    .replace(/g/g, 'k')
  if (w.length > 2) w = w.replace(/e$/, '')
  const head = w[0]
  const body = w.slice(1).replace(/[aeiouy]+/g, '').replace(/(.)\1+/g, '$1')
  return head + body
}

function updateAliasSummary() {
  const el = $('calSummary')
  if (!el) return
  const count = Object.keys(personalAliases).length
  el.textContent = count ? `${count} personal alias${count === 1 ? '' : 'es'} learned` : 'No personal aliases yet'
}

function sendHotwords() {
  if (session?.ws?.readyState !== 1) return
  const unique = []
  const seen = new Set()
  for (const w of words) {
    if (w.length >= 3 && !seen.has(w)) {
      seen.add(w)
      unique.push(w)
      if (unique.length >= 55) break
    }
  }
  for (const target of Object.values(personalAliases)) {
    if (target.length >= 3 && !seen.has(target)) {
      seen.add(target)
      unique.push(target)
      if (unique.length >= 60) break
    }
  }
  try { session.ws.send(JSON.stringify({ cmd: 'hotwords', words: unique })) } catch {}
}

async function loadAliasesFromServer() {
  if (CONFIG.mode === 'lan') return
  try {
    const res = await fetch('/aliases', { cache: 'no-store' })
    if (!res.ok) return
    const data = await res.json()
    if (data?.aliases && typeof data.aliases === 'object') {
      personalAliases = Object.assign(Object.create(null), data.aliases)
      updateAliasSummary()
    }
  } catch {}
}


function numberToWords(n) {
  if (!Number.isFinite(n) || n < 0 || n > 9999) return [String(n)]
  n = Math.floor(n)
  if (n === 0) return ['zero']
  const out = []
  if (n >= 1000) {
    out.push(ONES[Math.floor(n / 1000)], 'thousand')
    n %= 1000
  }
  if (n >= 100) {
    out.push(ONES[Math.floor(n / 100)], 'hundred')
    n %= 100
  }
  if (n >= 20) {
    out.push(TENS[Math.floor(n / 10)])
    if (n % 10) out.push(ONES[n % 10])
  } else if (n > 0) {
    out.push(ONES[n])
  }
  return out
}

function yearToWords(y) {
  if (y === 2000) return ['two', 'thousand']
  if (y > 2000 && y < 2010) return ['two', 'thousand', ONES[y - 2000]]
  if ((y >= 1900 && y <= 1999) || (y >= 2010 && y <= 2099)) {
    const hi = Math.floor(y / 100)
    const lo = y % 100
    const out = numberToWords(hi)
    if (lo === 0) out.push('hundred')
    else if (lo < 10) out.push('oh', ONES[lo])
    else out.push(...numberToWords(lo))
    return out
  }
  return numberToWords(y)
}

function expandSubToken(raw) {
  // Trim outer punctuation except currency/percent symbols we interpret.
  const stripped = raw.replace(/^[^a-zA-Z0-9$€£]+|[^a-zA-Z0-9%.,']+$/g, '')
  if (!stripped) return []

  // Abbreviations (e.g. Mr., Dr., Mrs., Ms., Prof.)
  const abbrKey = stripped.replace(/\.+$/, '').toLowerCase()
  if (Object.hasOwn(ABBREVIATIONS, abbrKey) && /\.$/.test(stripped)) {
    return ABBREVIATIONS[abbrKey].slice()
  }

  // Currency (e.g. $10, $1, $12.50, €20, £5)
  const curMatch = stripped.match(/^([$€£])(\d[\d,]*)(?:\.(\d{1,2}))?[^a-zA-Z0-9]*$/)
  if (curMatch) {
    const [, sym, wholeStr, decStr] = curMatch
    const whole = Number(wholeStr.replace(/,/g, ''))
    if (Number.isFinite(whole) && whole >= 0 && whole <= 9999) {
      const [sing, plur] = CURRENCIES[sym]
      const out = numberToWords(whole)
      out.push(whole === 1 ? sing : plur)
      if (decStr) {
        const cents = Number(decStr.padEnd(2, '0'))
        if (cents > 0) out.push(...numberToWords(cents), cents === 1 ? 'cent' : 'cents')
      }
      return out
    }
  }

  // Percent (e.g. 50%, 100%)
  const pctMatch = stripped.match(/^(\d[\d,]*)%[^a-zA-Z0-9]*$/)
  if (pctMatch) {
    const num = Number(pctMatch[1].replace(/,/g, ''))
    if (Number.isFinite(num) && num >= 0 && num <= 9999) {
      return [...numberToWords(num), 'percent']
    }
  }

  // Remove commas inside digits (e.g. 1,200 -> 1200) and strip apostrophes (don't -> dont)
  const cleaned = stripped
    .replace(/(?<=\d),(?=\d)/g, '')
    .replace(/['’ʼ]/g, '')
    .toLowerCase()
    .replace(/[^a-z0-9]/g, '')

  if (!cleaned) return []

  // Pure integer 0–9999 (years 1900–2099 spoken as pairs)
  if (/^\d+$/.test(cleaned)) {
    const num = Number(cleaned)
    if (num >= 0 && num <= 9999) {
      if (cleaned.length === 4 && num >= 1900 && num <= 2099) {
        return yearToWords(num)
      }
      return numberToWords(num)
    }
  }

  return [cleaned]
}

function normalizeWord(raw) {
  if (!raw) return []
  const parts = String(raw).split(/[-/–—]+/)
  const out = []
  for (const part of parts) {
    if (!part) continue
    out.push(...expandSubToken(part))
  }
  return out
}

function normalizePhrase(input) {
  const list = Array.isArray(input) ? input : String(input || '').trim().split(/\s+/)
  const out = []
  for (const tok of list) {
    if (!tok) continue
    out.push(...normalizeWord(tok))
  }
  return out
}

/* ---------- Rendering & Layout ---------- */

function buildNodeWordMap() {
  nodeFirstWord = new Array(nodes.length).fill(Math.max(0, words.length - 1))
  let lastSeen = 0
  for (let i = 0; i < words.length; i++) {
    const ni = wordNode[i]
    if (i === 0 || wordNode[i - 1] !== ni) nodeFirstWord[ni] = i
    lastSeen = i
  }
  // Fill pure-punctuation nodes with the nearest upcoming word index (or last word).
  let nextW = words.length ? words.length - 1 : 0
  const hasWord = new Set(wordNode)
  for (let ni = nodes.length - 1; ni >= 0; ni--) {
    if (hasWord.has(ni)) nextW = nodeFirstWord[ni]
    else nodeFirstWord[ni] = Math.min(nextW, lastSeen)
  }
}

function render() {
  copy.replaceChildren()
  words = []
  wordNode = []
  nodeCharRange = []
  spokenWordTotal = 0
  nodes = []
  paragraphs = []
  let boundary = true
  const hasBlankLines = /\n\s*\n/.test(script)
  const rawLines = script.split('\n')
  let lineOffset = 0
  for (const [i, rawLine] of rawLines.entries()) {
    const lineStart = lineOffset
    lineOffset += rawLine.length + 1
    if (i) copy.append(document.createElement('br'))
    const trimmed = rawLine.trim()
    if (!trimmed) { boundary = true; continue }
    if (DIVIDER_RE.test(trimmed)) {
      const hr = document.createElement('hr')
      hr.className = 'script-divider'
      hr.setAttribute('aria-hidden', 'true')
      copy.append(hr)
      boundary = true
      continue
    }
    let contentStart = 0
    const spMatch = SPEAKER_RE.exec(rawLine)
    if (spMatch) {
      const badge = document.createElement('span')
      badge.className = 'speaker'
      badge.textContent = spMatch[2]
      copy.append(badge, ' ')
      contentStart = spMatch[0].length
    }
    const lineFirstNode = nodes.length
    let addedWordOnLine = false
    const rest = rawLine.slice(contentStart)
    CUE_TOKEN_RE.lastIndex = 0
    let m
    while ((m = CUE_TOKEN_RE.exec(rest)) !== null) {
      const token = m[0]
      const absStart = lineStart + contentStart + m.index
      if (token.startsWith('[') && token.endsWith(']')) {
        const cue = document.createElement('span')
        cue.className = 'cue'
        cue.textContent = token
        copy.append(cue, ' ')
        continue
      }
      if (m[1] !== undefined) {
        const inner = m[1]
        const trail = m[2] || ''
        const innerParts = Array.from(inner.matchAll(/\S+/g))
        innerParts.forEach((pm, pIdx) => {
          const wordText = pIdx === innerParts.length - 1 ? pm[0] + trail : pm[0]
          const tokStart = pIdx === 0 ? absStart : absStart + 2 + pm.index
          const tokEnd = pIdx === innerParts.length - 1 ? absStart + token.length : absStart + 2 + pm.index + pm[0].length
          const nodeIdx = nodes.length
          const span = document.createElement('span')
          span.textContent = wordText
          span.dataset.i = nodeIdx
          span.dataset.emph = '1'
          span.className = 'emph'
          copy.append(span, ' ')
          nodes.push(span)
          nodeCharRange.push([tokStart, tokEnd])
          if (/[a-zA-Z0-9]/.test(wordText)) spokenWordTotal++
          addedWordOnLine = true
          for (const w of normalizeWord(wordText)) {
            words.push(w)
            wordNode.push(nodeIdx)
          }
        })
        continue
      }
      const nodeIdx = nodes.length
      const span = document.createElement('span')
      span.textContent = token
      span.dataset.i = nodeIdx
      copy.append(span, ' ')
      nodes.push(span)
      nodeCharRange.push([absStart, absStart + token.length])
      if (/[a-zA-Z0-9]/.test(token)) spokenWordTotal++
      addedWordOnLine = true
      for (const w of normalizeWord(token)) {
        words.push(w)
        wordNode.push(nodeIdx)
      }
    }
    if (addedWordOnLine && (boundary || !hasBlankLines)) {
      paragraphs.push(lineFirstNode)
    }
    if (addedWordOnLine) boundary = false
  }
  buildNodeWordMap()
  pos = 0
  cursorWordPos = 0
  confirmedWordPos = 0
  missCount = 0
  layout()
}

function layout() {
  copy.style.fontSize = size + 'px'
  if ($('sizeVal')) $('sizeVal').textContent = String(size)
  const mh = Math.max(24, Math.round(size * 0.92))
  $('marker').style.height = mh + 'px'
  $('marker').style.marginTop = Math.round(size * 0.69 - mh / 2) + 'px'
  lines = []
  for (let i = 0; i < nodes.length; i++) {
    const y = nodes[i].offsetTop
    if (!i || y !== lines.at(-1).y) lines.push({ y, i })
  }
  show(!!nodes[pos]?.classList.contains('matched'), true)
}

function show(matched = false, fromAligner = false, deferPublish = false) {
  if (!nodes.length || !lines.length) {
    pos = 0
    line = 0
    copy.style.transform = ''
    $('bar').style.width = '0%'
    if (!deferPublish) publish()
    return
  }
  pos = Math.max(0, Math.min(nodes.length - 1, pos))
  line = Math.max(0, lines.findLastIndex(l => l.i <= pos))
  if (!readAllMode) copy.style.transform = 'translateY(' + (lines[0].y - lines[line].y) + 'px)'
  const end = lines[line + 1]?.i ?? nodes.length
  for (let i = 0; i < nodes.length; i++) {
    const node = nodes[i]
    const base = i < lines[line].i ? 'past' : i < end ? (matched && i === pos ? 'matched current' : 'current') : ''
    const cls = node.dataset.emph ? (base ? 'emph ' + base : 'emph') : base
    if (node.className !== cls) node.className = cls
  }
  $('bar').style.width = (100 * (pos + 1) / nodes.length) + '%'
  updateTakeClock()
  if (!inAutoTick && autoRaf !== null) {
    autoScrollPos = readAllMode ? stage.scrollTop : (lines[line]?.y ?? 0)
  }
  if (!fromAligner && words.length) {
    const wi = nodeFirstWord[pos] ?? 0
    cursorWordPos = wi
    confirmedWordPos = wi
    missCount = 0
  }
  if (!deferPublish) publish()
}

function move(n) {
  if (!lines.length) return
  pos = lines[Math.max(0, Math.min(lines.length - 1, line + n))].i
  show()
}

function status() {
  const autoOn = autoRaf !== null
  let txt = 'Mic off'
  if (session && paused) txt = autoOn ? `Paused · Auto ${wpm}` : 'Paused'
  else if (session && autoOn) txt = `Listening · Auto ${wpm}`
  else if (session) txt = 'Listening'
  else if (autoOn) txt = `Auto · ${wpm} WPM`
  $('status').textContent = txt
  main.classList.toggle('on', !!session)
  main.classList.toggle('paused', !!session && paused)
  main.classList.toggle('auto-on', autoOn)
  $('start').hidden = !!session
  $('stop').hidden = !session
  syncTakeTimerState()
}

function resetRecognizer() {
  if (session?.ws?.readyState === 1) {
    try { session.ws.send(JSON.stringify({ cmd: 'reset' })) } catch {}
  }
}

function command(action, n = 1, unit = 'line') {
  let message
  if (action === 'pause' || action === 'resume') {
    const wasPaused = paused
    paused = action === 'pause'
    if (paused && autoRaf !== null) {
      stopAutoScroll(true)
      autoPausedByVoice = true
    } else if (!paused && autoPausedByVoice) {
      startAutoScroll(true)
    }
    if (wasPaused && !paused) resetRecognizer()
    message = paused ? 'Paused' : 'Resumed'
  } else if (action === 'restart' || action === 'bottom') {
    if (lines.length) {
      pos = action === 'restart' ? 0 : lines.at(-1).i
      if (readAllMode) stage.scrollTop = action === 'restart' ? 0 : stage.scrollHeight
      show()
    }
    if (action === 'restart') {
      resetRecognizer()
      resetTakeTimer()
    }
    message = action === 'restart' ? 'Back to start' : 'Last line'
  } else {
    const delta = action === 'up' ? -n : n
    if (unit === 'paragraph' && paragraphs.length) {
      const current = Math.max(0, paragraphs.findLastIndex(i => i <= pos))
      pos = paragraphs[Math.max(0, Math.min(paragraphs.length - 1, current + delta))]
      show()
    } else if (unit !== 'paragraph') {
      move(delta)
    }
    message = n === 0 ? 'Paragraph start' : (delta < 0 ? '↑ ' : '↓ ') + n + ' ' + unit + (n === 1 ? '' : 's')
  }
  status()
  publish()
  note(message)
}

/* ---------- Voice Command Parsing ---------- */

function parseCommand(raw) {
  const s = String(raw || '')
    .toLowerCase()
    .trim()
    .replace(/^(?:(?:oh|uh|um|er|ah|hmm|well|so|all|okay|ok|hey|please|can you|could you|would you|let's|lets|let us|just) )+/, '')
    .replace(/(?: please| thanks| thank you| now| okay| ok)+$/, '')
    .replace(/^(?:take me|bring me|scroll|jump|move|go|skip|head|return|rewind)(?: me)? /, '')
    .replace(/^(?:all the way |back |up |down )*(?:to )?(?:the |very )*(top|bottom|beginning|end|start)(?: of (?:the |my )?script)?$/, '$1')
    .trim()
  if (/^(top|beginning|start|restart|start over|from the top|reset)$/.test(s)) return ['restart']
  if (/^(bottom|end)$/.test(s)) return ['bottom']
  if (/^(pause|stop|hold|hold on|stop scrolling|pause scrolling)$/.test(s)) return ['pause']
  if (/^(resume|continue|keep going|start following|start scrolling)$/.test(s)) return ['resume']
  if (/^(?:(?:back )?to (?:the )?(?:start|beginning) of (?:this|the|the current) paragraph|(?:restart|repeat|start) (?:this|the|the current) paragraph(?: over)?)$/.test(s)) {
    return ['up', 0, 'paragraph']
  }
  const numbers = {
    a: 1, one: 1, two: 2, to: 2, too: 2, three: 3, four: 4, for: 4, five: 5, six: 6, seven: 7, eight: 8, nine: 9, ten: 10,
    '1': 1, '2': 2, '3': 3, '4': 4, '5': 5, '6': 6, '7': 7, '8': 8, '9': 9, '10': 10,
  }
  const moveMatch = s
    .replace(/^(?:back )?to (?:the )?(previous|next|last) /, '$1 ')
    .replace(/^(?:back )?up /, 'up ')
    .replace(/^(back|down|up|forward) by /, '$1 ')
    .replace(/^(.+?) (up|down|back|forward)$/, '$2 $1')
    .match(/^(up|back|backwards?|previous|last|down|forward[s]?|next)(?: (\w+))?(?: (lines?|paragraphs?))?$/)
  if (!moveMatch) return null
  let [, dir, count, unit] = moveMatch
  if (!unit && /^(lines?|paragraphs?)$/.test(count)) { unit = count; count = null }
  if (count && !Object.hasOwn(numbers, count)) return null
  if (!unit && ['to', 'for'].includes(count)) return null
  return [/^(up|back|previous|last)/.test(dir) ? 'up' : 'down', numbers[count] || 1, unit?.startsWith('paragraph') ? 'paragraph' : 'line']
}

/* ---------- Fuzzy Windowed DP Aligner ---------- */

function isNearMatch(a, b) {
  if (a.length < 4 || b.length < 4) return false
  if (a.slice(0, 4) === b.slice(0, 4) && Math.abs(a.length - b.length) <= 2) return true
  if (a.length >= 5 && b.length >= 5 && Math.abs(a.length - b.length) <= 1) {
    let i = 0, j = 0, edits = 0
    while (i < a.length && j < b.length) {
      if (a[i] === b[j]) { i++; j++; continue }
      edits++
      if (edits > 1) return false
      if (a.length > b.length) i++
      else if (b.length > a.length) j++
      else { i++; j++ }
    }
    return edits + (a.length - i) + (b.length - j) <= 1
  }
  return false
}

function tokenMatchScore(a, b) {
  if (a === b) return [2.0, 1]
  if (Object.hasOwn(personalAliases, a) && personalAliases[a] === b) return [1.95, 1]
  if (canonical(a) === canonical(b)) return [1.85, 1]
  if (a.length >= 3 && b.length >= 3 && phonetic(a) === phonetic(b)) return [1.45, 0.85]
  if (isNearMatch(a, b)) return [1.0, 0.5]
  return [-0.8, 0]
}

// Reusable DP buffers avoid GC churn during rapid speech updates.
let dpBuf = new Float32Array(0)
let hitBuf = new Float32Array(0)

function follow(heard, isFinal = false, deferPublish = false) {
  if (!words.length || !lines.length) return false
  const norm = normalizePhrase(heard)
  if (!norm.length) return false
  const tail = norm.slice(-14)
  const M = tail.length

  const fwdLimit = missCount >= 3 ? 220 : 100
  const backLimit = isFinal ? (missCount >= 3 ? 24 : 12) : 0
  const anchor = isFinal ? confirmedWordPos : cursorWordPos
  const winStart = Math.max(0, anchor - backLimit)
  const winEnd = Math.min(words.length - 1, cursorWordPos + fwdLimit)
  const N = winEnd - winStart + 1
  if (N <= 0) return false

  // Local Smith-Waterman style DP: rows = tail[0..M-1], cols = words[winStart..winEnd]
  const cols = N + 1
  const needed = (M + 1) * cols
  if (dpBuf.length < needed) {
    dpBuf = new Float32Array(needed * 2)
    hitBuf = new Float32Array(needed * 2)
  } else {
    dpBuf.fill(0, 0, needed)
    hitBuf.fill(0, 0, needed)
  }
  const dp = dpBuf
  const hits = hitBuf

  for (let i = 1; i <= M; i++) {
    const ti = tail[i - 1]
    const rowOff = i * cols
    const prevRowOff = (i - 1) * cols
    for (let j = 1; j <= N; j++) {
      const [mScore, mHit] = tokenMatchScore(ti, words[winStart + j - 1])
      let best = 0
      let bestH = 0
      const diag = dp[prevRowOff + j - 1] + mScore
      if (diag > best) { best = diag; bestH = hits[prevRowOff + j - 1] + mHit }
      const left = dp[rowOff + j - 1] - 1.05
      if (left > best) { best = left; bestH = hits[rowOff + j - 1] }
      const up = dp[prevRowOff + j] - 0.95
      if (up > best) { best = up; bestH = hits[prevRowOff + j] }

      dp[rowOff + j] = best
      hits[rowOff + j] = bestH
    }
  }

  let bestScore = -Infinity
  let bestIdx = -1

  // Allow alignment to end on the last heard token OR 1-2 tokens early (handles clipped rapid words).
  const candidateRows = M >= 4 ? [M, M - 1, M - 2] : (M >= 2 ? [M, M - 1] : [M])
  for (const r of candidateRows) {
    const rowPenalty = (M - r) * 0.55
    const rowOff = r * cols
    for (let j = 1; j <= N; j++) {
      const raw = dp[rowOff + j] - rowPenalty
      const h = hits[rowOff + j]
      if (raw <= 0 || h <= 0) continue

      const wordIdx = winStart + j - 1
      const d = wordIdx - cursorWordPos

      if (d < 0) {
        if (!isFinal) continue
        if (d >= -12) {
          if (h < 2 || raw < 3.6) continue
        } else {
          if (h < 4 || raw < 7.2) continue
        }
      } else {
        if (d <= 3) {
          if (h < 1 || raw < 1.8) continue
        } else if (d <= 12) {
          if (h < 1.85 || raw < 2.8) continue
        } else if (d <= 30) {
          if (h < 2.3 || raw < 3.6) continue
        } else if (d <= 100) {
          if (h < 3.2 || raw < 5.0) continue
        } else {
          if (h < 4.2 || raw < 7.0) continue
        }
      }

      const distPenalty = d >= 0 ? d * 0.02 : Math.abs(d) * 0.12
      const score = raw - distPenalty
      if (score > bestScore) {
        bestScore = score
        bestIdx = wordIdx
      }
    }
  }

  if (bestIdx === -1) {
    if (isFinal || tail.length >= 2) {
      missCount = Math.min(missCount + 1, 20)
    }
    return false
  }

  cursorWordPos = bestIdx
  if (isFinal) confirmedWordPos = bestIdx
  missCount = 0
  pos = wordNode[bestIdx]
  show(true, true, deferPublish)
  return true
}

/* ---------- Voice Edits & Undo ---------- */

let pending = null
const historyStack = []

function editRange(which, unit) {
  if (!nodes.length || !lines.length) return null
  let starts
  if (unit === 'paragraph') starts = paragraphs
  else if (unit === 'line') starts = lines.map(l => l.i)
  else {
    starts = [0]
    const boundaries = new Set(paragraphs)
    for (let i = 1; i < nodes.length; i++) {
      const last = nodes[i - 1].textContent
      if (boundaries.has(i) || (/[.!?…]["'”’)\]]*$/.test(last) && !/^(Mr|Ms|Mrs|Dr|Prof|e\.g|i\.e)\.$/i.test(last))) {
        starts.push(i)
      }
    }
  }
  if (!starts.length) return null
  const current = Math.max(0, starts.findLastIndex(i => i <= pos))
  const index = current + (which === 'next' ? 1 : ['previous', 'last'].includes(which) ? -1 : 0)
  if (index < 0 || index >= starts.length) return null
  return [starts[index], starts[index + 1] ?? nodes.length]
}

function propose(raw) {
  const match = raw.match(/^(remove|delete|cut out|cut|take out|get rid of|replace|change|rewrite) (?:(?:that|the) )?(?:(this|that|it|current|last|previous|next|the) )?(part|bit|line|sentence|paragraph|this|that|it)(?: out)?(?: (?:with|to|so it says) (.+))?$/)
  if (!match) return false
  const [, verb, which, target, dictation] = match
  const replace = ['replace', 'change', 'rewrite'].includes(verb)
  if (replace !== !!dictation) { note('Try “Prompter, replace this sentence with…”'); return true }
  const unit = ['paragraph', 'line'].includes(target) ? target : 'sentence'
  const range = editRange(which, unit)
  if (!range) { note('No ' + (which || 'current') + ' ' + unit); return true }
  const [first, end] = range
  const startRange = nodeCharRange[first]
  const endRange = nodeCharRange[end - 1]
  if (!startRange || !endRange) return true
  const from = startRange[0]
  const to = endRange[1]
  const original = script.slice(from, to)
  let insert = ''
  if (replace) {
    insert = dictation.replace(/\bi\b/g, 'I')
    if (unit !== 'line' || /^[A-Z]/.test(original)) insert = insert[0].toUpperCase() + insert.slice(1)
    insert += original.match(/[.?!]$/)?.[0] || ''
  }
  let next = script.slice(0, from) + insert + script.slice(to)
  if (!replace) {
    let left = script.slice(0, from)
    let right = script.slice(to)
    // Keep multi-word **bold** spans balanced when removing the first or last bold word.
    if (original.startsWith('**') && !original.endsWith('**')) {
      right = right.replace(/^(\s*)(\S)/, '$1**$2')
    } else if (original.endsWith('**') && !original.startsWith('**')) {
      left = left.replace(/(\S)(\s*)$/, '$1**$2')
    }
    const gap = [left.match(/\s*$/)[0], right.match(/^\s*/)[0]]
    next = (left.trimEnd() + gap.sort((a, b) => b.length - a.length)[0] + right.trimStart()).trim()
  }
  if (!next) { note('That would remove the whole script. Use Script to clear it.'); return true }
  pending = { script: next, pos: first }
  $('question').textContent = (replace ? 'Replace ' : 'Remove ') + unit + '?'
  $('original').textContent = original
  $('replacement').textContent = insert
  $('replacement').hidden = !replace
  $('apply').textContent = replace ? 'Replace' : 'Remove'
  $('reviewActions').hidden = false
  if (!review.open) review.showModal()
  publish()
  return true
}

function dismiss() {
  pending = null
  if (review.open) review.close()
  publish()
}

function restore(state) {
  script = state.script
  scriptVersion++
  safeSetStorage('paceScript', script)
  render()
  pos = state.pos
  show()
}

function applyEdit() {
  if (!pending) return
  historyStack.push({ script, pos })
  if (historyStack.length > 20) historyStack.shift()
  const edit = pending
  pending = null
  if (review.open) review.close()
  restore(edit)
  $('undo').hidden = false
  note('Saved · Say “Prompter, undo” to restore')
}

function undoEdit() {
  if (!historyStack.length) { note('No voice edits to undo'); return false }
  restore(historyStack.pop())
  $('undo').hidden = !historyStack.length
  note('Edit undone')
  return true
}

$('apply').onclick = applyEdit
$('keep').onclick = dismiss
$('undo').onclick = undoEdit
review.oncancel = dismiss

/* ---------- Wake-Word & Transcript Handling ---------- */

function stripFillers(raw) {
  return String(raw || '')
    .toLowerCase()
    .trim()
    .replace(/^(?:(?:oh|uh|um|er|ah|hmm|well|so|all|okay|ok|please|can you|could you|would you|let's|lets|let us|just) )+/, '')
    .replace(/(?: please| thanks| thank you)+$/, '')
    .trim()
}

function handleCommand(raw, canConfirm) {
  const clean = stripFillers(raw)
  if (pending) {
    if (/^(cancel|never mind|nevermind|keep it|discard)$/.test(clean)) dismiss()
    else if (canConfirm && /^(confirm|apply|do it|save|yes)$/.test(clean)) applyEdit()
    else $('hint').textContent = 'Say “Prompter, confirm” or “Prompter, cancel” after a pause.'
    return
  }
  if (/^(undo|undo that|undo last edit|undo the last edit|put it back)$/.test(clean)) return undoEdit()
  if (propose(clean)) return
  const parsed = parseCommand(clean)
  if (parsed) command(...parsed)
  else if (clean) note('Try “Prompter, back one paragraph”')
}

const WAKE_RE = /\b(?:prompters?|prompt her|prompt or|prompt a|prompt the|promoter|romper|proctor|from her|prompted|prompt(?= (?:up|down|top|bottom|back|next|previous|forward|pause|stop|hold|resume|continue|restart|reset|undo|confirm|cancel|replace|change|remove|cut|delete|go|move|scroll|jump|line|paragraph|to)\b)|prompt to(?= (?:replace|change|remove|cut|delete|top|go|move|scroll)))\b/gi

function isWakeWordInScript(fullText, matchIndex, matchText) {
  if (!words.length) return false
  // NEVER suppress valid commands (e.g. "Prompter, up" / "Prompter, down" even when reading the demo script).
  const tailClean = stripFillers(fullText.slice(matchIndex + matchText.length))
  if (tailClean) {
    if (parseCommand(tailClean)) return false
    if (/^(undo|undo that|undo last edit|undo the last edit|put it back|confirm|apply|do it|save|yes|cancel|never mind|nevermind|keep it|discard)\b/.test(tailClean)) return false
    if (/^(remove|delete|cut out|cut|take out|get rid of|replace|change|rewrite)\b/.test(tailClean)) return false
  }
  const before = normalizePhrase(fullText.slice(0, matchIndex)).slice(-2)
  const after = normalizePhrase(fullText.slice(matchIndex + matchText.length)).slice(0, 2)
  if (!before.length && !after.length) return false

  const start = Math.max(0, cursorWordPos - 6)
  const end = Math.min(words.length - 1, cursorWordPos + 25)
  for (let i = start; i <= end; i++) {
    if (words[i] !== 'prompter') continue
    let neighbors = 0
    for (let k = 0; k < before.length; k++) {
      const sw = words[i - before.length + k]
      if (sw && canonical(sw) === canonical(before[k])) neighbors++
    }
    for (let k = 0; k < after.length; k++) {
      const sw = words[i + 1 + k]
      if (sw && canonical(sw) === canonical(after[k])) neighbors++
    }
    if (neighbors >= 2) return true
    if (neighbors >= 1 && Math.abs(i - cursorWordPos) <= 4) return true
  }
  return false
}

function splitWakePieces(fullText) {
  const pieces = []
  WAKE_RE.lastIndex = 0
  let last = 0
  let m
  while ((m = WAKE_RE.exec(fullText)) !== null) {
    if (isWakeWordInScript(fullText, m.index, m[0])) continue
    pieces.push(fullText.slice(last, m.index))
    last = m.index + m[0].length
  }
  pieces.push(fullText.slice(last))
  return pieces
}

let previous = ''
let executedCount = 0
let executedPartialSig = ''
let carry = ''
let expires = 0
let cmdDebounce = null
let pendingPartialKey = ''

function clearCmdDebounce() {
  clearTimeout(cmdDebounce)
  cmdDebounce = null
  pendingPartialKey = ''
}

function isSafePartialCommand(clean) {
  if (!clean) return false
  if (pending) return /^(cancel|never mind|nevermind|keep it|discard)$/.test(clean)
  if (/^(undo|undo that|undo last edit|undo the last edit|put it back)$/.test(clean)) return true
  return !!parseCommand(clean)
}

function resetTranscriptState() {
  previous = ''
  executedCount = 0
  executedPartialSig = ''
  carry = ''
  expires = 0
  clearCmdDebounce()
}

function commandDebounceMs(clean) {
  // Execute unambiguous standalone directions almost immediately.
  if (/^(up|down|top|bottom|restart|start over|reset|pause|stop|hold|resume|continue|undo|cancel)$/.test(clean)) return 220
  return 420
}

function transcript(text, final) {
  if ($('countdownOverlay') && !$('countdownOverlay').hidden) return
  const openDialog = document.querySelector('dialog[open]')
  if (openDialog && openDialog !== review) return
  if (recActive) recordTakeTranscript(text, !!final)
  if (!paused && String(text || '').trim()) recordPaceSpeech(text, !!final)
  if (!previous && Date.now() > expires) carry = ''
  const full = (carry + ' ' + String(text || '')).trim()
  const pieces = splitWakePieces(full)
  const priorPhrase = splitWakePieces(previous)[0].trim()
  const phrase = pieces[0].trim()

  if (!pending && !paused && autoRaf === null && phrase && (phrase !== priorPhrase || final)) {
    const tokens = phrase.split(/\s+/).filter(Boolean)
    // Single fast DP pass per recognition update with deferred publish (eliminates lag spikes).
    const changed = follow(tokens.slice(-14), !!final, true)
    if (changed) publish()
  }

  // Execute all completed command segments before the trailing one.
  const numCmds = pieces.length - 1
  for (let idx = executedCount + 1; idx < numCmds; idx++) {
    clearCmdDebounce()
    const raw = pieces[idx].trim()
    const clean = stripFillers(raw)
    if (executedPartialSig !== idx + ':' + clean) {
      handleCommand(raw, false)
    }
    executedCount = idx
    executedPartialSig = ''
  }

  if (numCmds >= 1) {
    const lastIdx = numCmds
    const raw = pieces[lastIdx].trim()
    const clean = stripFillers(raw)
    const sig = lastIdx + ':' + clean
    if (final) {
      clearCmdDebounce()
      if (executedCount < lastIdx) {
        if (raw && executedPartialSig !== sig) {
          handleCommand(raw, pieces.length === 2)
        }
        executedCount = lastIdx
      }
    } else if (executedCount < lastIdx && isSafePartialCommand(clean) && executedPartialSig !== sig) {
      if (pendingPartialKey !== sig) {
        clearCmdDebounce()
        pendingPartialKey = sig
        cmdDebounce = setTimeout(() => {
          cmdDebounce = null
          pendingPartialKey = ''
          if (executedCount < lastIdx && executedPartialSig !== sig) {
            executedPartialSig = sig
            executedCount = lastIdx
            handleCommand(raw, false)
          }
        }, commandDebounceMs(clean))
      }
    } else if (!isSafePartialCommand(clean)) {
      clearCmdDebounce()
    }
  } else {
    clearCmdDebounce()
  }

  previous = full
  if (final) {
    carry = pieces.length > 1 && !pieces.at(-1).trim() ? 'prompter' : ''
    expires = Date.now() + 3000
    previous = ''
    executedCount = 0
    executedPartialSig = ''
  }
}

/* ---------- Microphone & Audio Hardening ---------- */

async function populateMicDevices() {
  const select = $('micSelect')
  if (!select || !navigator.mediaDevices?.enumerateDevices) return
  try {
    const devices = await navigator.mediaDevices.enumerateDevices()
    const mics = devices.filter(d => d.kind === 'audioinput')
    const saved = safeGetStorage('paceMicId') || ''
    select.replaceChildren()
    const defOpt = document.createElement('option')
    defOpt.value = ''
    defOpt.textContent = 'System default'
    select.append(defOpt)
    mics.forEach((mic, idx) => {
      const opt = document.createElement('option')
      opt.value = mic.deviceId
      opt.textContent = (mic.label || ('Microphone ' + (idx + 1))).replace(/^Default - /, '')
      select.append(opt)
    })
    if (saved && Array.from(select.options).some(o => o.value === saved)) {
      select.value = saved
    } else {
      select.value = ''
    }
  } catch {}
}

function initAudioSettings() {
  const proc = $('micProcessing')
  if (proc) {
    proc.checked = safeGetStorage('paceMicProcessing') === 'true'
    proc.onchange = () => safeSetStorage('paceMicProcessing', proc.checked)
  }
  const select = $('micSelect')
  if (select) {
    select.onchange = () => safeSetStorage('paceMicId', select.value)
  }
  populateMicDevices()
  navigator.mediaDevices?.addEventListener?.('devicechange', populateMicDevices)
}

async function keepReaderAwake(s) {
  if (!s?.mic || s.lockPending || document.hidden || (s.lock && !s.lock.released)) return
  if (!navigator.wakeLock?.request) return
  s.lockPending = true
  try {
    const lock = await navigator.wakeLock.request('screen')
    if (session !== s || document.hidden) lock.release().catch(() => {})
    else s.lock = lock
  } catch {
    if (session === s && !document.hidden) note('Screen may sleep · Wake lock unavailable')
  } finally {
    s.lockPending = false
  }
}

document.addEventListener('visibilitychange', () => keepReaderAwake(session))

function stop() {
  if (pending) dismiss()
  const s = session
  session = null
  s?.lock?.release?.().catch(() => {})
  s?.stream?.getTracks().forEach(t => t.stop())
  clearInterval(s?.watch)
  $('heard').textContent = ''
  $('volume').style.width = '0'
  s?.ctx?.close?.().catch(() => {})
  s?.ws?.close?.()
  paused = false
  resetTranscriptState()
  status()
  publish()
}

async function openMicStream() {
  const proc = Boolean($('micProcessing')?.checked)
  const deviceId = $('micSelect')?.value || ''
  const constraints = {
    audio: {
      echoCancellation: proc,
      noiseSuppression: proc,
      autoGainControl: proc,
    },
  }
  if (deviceId) constraints.audio.deviceId = { exact: deviceId }
  try {
    return await navigator.mediaDevices.getUserMedia(constraints)
  } catch (err) {
    if (deviceId && (err.name === 'OverconstrainedError' || err.name === 'NotFoundError')) {
      safeSetStorage('paceMicId', '')
      if ($('micSelect')) $('micSelect').value = ''
      note('Selected mic unavailable · Using system default')
      return await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: proc,
          noiseSuppression: proc,
          autoGainControl: proc,
        },
      })
    }
    throw err
  }
}

async function start() {
  if (session) return
  const s = session = { ctx: new AudioContext({ sampleRate: 16000 }) }
  status()
  $('status').textContent = 'Starting…'
  try {
    await s.ctx.resume()
    const stream = await openMicStream()
    if (session !== s) { stream.getTracks().forEach(t => t.stop()); return }
    s.stream = stream
    populateMicDevices()
    await s.ctx.audioWorklet.addModule('/mic.js')
    if (session !== s) return
    const ws = s.ws = new WebSocket('ws://' + location.host + '/voice')
    const mic = s.mic = new AudioWorkletNode(s.ctx, 'mic')
    const label = (stream.getAudioTracks()[0]?.label || 'Microphone').replace(/^Default - /, '')
    s.lastSignal = s.lastText = Date.now()
    $('heard').textContent = label + ' · Read the highlighted line'
    s.watch = setInterval(() => {
      if (Date.now() - s.lastSignal > 3500) $('heard').textContent = 'No sound · Check ' + label
      else if (Date.now() - s.lastText > 5000) $('heard').textContent = 'Hearing sound · Read the highlighted line'
    }, 500)
    mic.port.onmessage = e => {
      if (session !== s || ws.readyState !== 1) return
      const pcm = new Int16Array(e.data)
      let sum = 0
      for (let i = 0; i < pcm.length; i++) sum += pcm[i] * pcm[i]
      const rms = Math.sqrt(sum / pcm.length) / 32768
      if (rms > 0.001) s.lastSignal = Date.now()
      $('volume').style.width = Math.min(100, Math.sqrt(rms) * 350) + '%'
      ws.send(e.data)
    }
    ws.onopen = () => {
      if (session !== s) return
      keepReaderAwake(s)
      sendHotwords()
      // Pull the AudioWorklet graph through a muted GainNode(0) to avoid speaker feedback / Bluetooth HFP distortion.
      const source = s.ctx.createMediaStreamSource(stream)
      const silentSink = s.ctx.createGain()
      silentSink.gain.value = 0
      source.connect(mic)
      mic.connect(silentSink)
      silentSink.connect(s.ctx.destination)
      status()
      publish()
    }
    ws.onmessage = e => {
      if (session !== s) return
      let msg
      try { msg = JSON.parse(e.data) } catch { return }
      if (!Array.isArray(msg)) {
        if (msg?.type === 'aliases' && msg.aliases && typeof msg.aliases === 'object') {
          personalAliases = Object.assign(Object.create(null), msg.aliases)
          updateAliasSummary()
          return
        }
        if (msg?.error) { note(msg.error); $('heard').textContent = msg.error }
        return
      }
      const [text, final] = msg
      if (text) {
        s.lastText = Date.now()
        $('heard').textContent = 'Heard “' + text.split(' ').slice(-5).join(' ') + '”'
      }
      transcript(text, !!final)
    }
    ws.onerror = () => {
      if (session === s) {
        stop()
        note('Could not connect to speech server. Reopen Pace on your Windows PC.')
      }
    }
    ws.onclose = () => {
      if (session === s) {
        stop()
        note('Lost connection. Reopen Pace on your Windows PC.')
      }
    }
  } catch (err) {
    if (session === s) {
      stop()
      note(err.name === 'NotAllowedError'
        ? 'Allow microphone access in Windows privacy settings and try again.'
        : 'Could not start microphone · ' + err.name)
    }
  }
}

/* ---------- Reader Orientation & Controls ---------- */

function useScript(value, meta = null) {
  historyStack.length = 0
  $('undo').hidden = true
  script = value
  scriptVersion++
  safeSetStorage('paceScript', script)
  if (meta) {
    activeScriptId = meta.id || ''
    activeScriptTitle = meta.title || ''
    activeScriptFolder = meta.folder || ''
    safeSetStorage('paceActiveScriptId', activeScriptId)
    safeSetStorage('paceActiveScriptTitle', activeScriptTitle)
    safeSetStorage('paceActiveScriptFolder', activeScriptFolder)
  }
  resetTranscriptState()
  resetRecognizer()
  resetTakeTimer()
  render()
  sendHotwords()
}

function updateOrientation() {
  const x = isMirrored ? -1 : 1
  const y = isVertical ? -1 : 1
  const transform = 'scale(' + x + ',' + y + ')'
  stage.style.transform = review.style.transform = transform
  stage.classList.toggle('mirrored', x === -1 || y === -1)
  $('note').style.transform = 'translateX(-50%) ' + transform
}

function toggleOrientation(id) {
  if (id === 'mirror') isMirrored = !isMirrored
  if (id === 'vertical') isVertical = !isVertical
  const button = $(id)
  if (button) button.setAttribute('aria-pressed', String(id === 'mirror' ? isMirrored : isVertical))
  updateOrientation()
  publish()
}

function adjustSize(delta) {
  size = Math.max(20, Math.min(120, size + delta))
  safeSetStorage('paceSize', size)
  layout()
}

/* ---------- Unified Control Action Dispatcher ---------- */

function applyControlAction(action, value) {
  const openDialog = document.querySelector('dialog[open]')
  if (action === 'ping') return { ok: true }
  if (action === 'load') return { ok: true, script }
  if (action === 'confirm') {
    if (!pending) return { ok: false, error: 'No pending edit.' }
    applyEdit()
    return { ok: true, message: 'Edit applied' }
  }
  if (action === 'cancel') {
    if (!pending) return { ok: false, error: 'No pending edit.' }
    dismiss()
    return { ok: true, message: 'Edit canceled' }
  }
  if (action === 'mic_stop') {
    stop()
    return { ok: true, message: 'Mic stopped' }
  }
  if (openDialog === review) {
    return { ok: false, error: 'Confirm or cancel the pending edit first.' }
  }
  if (openDialog) {
    return { ok: false, error: 'Close the open dialog on the prompter first.' }
  }

  switch (action) {
    case 'send':
      if (typeof value !== 'string' || !value.trim()) {
        return { ok: false, error: 'Paste a script first.' }
      }
      if (value.length > 250000) {
        return { ok: false, error: 'Script is too large (max 250,000 characters).' }
      }
      useScript(value.trim())
      return { ok: true, message: 'Script loaded' }
    case 'focus':
      main.classList.toggle('focus')
      return { ok: true }
    case 'mirror':
      toggleOrientation('mirror')
      return { ok: true }
    case 'vertical':
      toggleOrientation('vertical')
      return { ok: true }
    case 'size_up':
      adjustSize(4)
      return { ok: true }
    case 'size_down':
      adjustSize(-4)
      return { ok: true }
    case 'para_up':
      command('up', 1, 'paragraph')
      return { ok: true }
    case 'para_down':
      command('down', 1, 'paragraph')
      return { ok: true }
    case 'read_all':
      applyReadAll(!readAllMode)
      return { ok: true }
    case 'auto_toggle':
      toggleAutoScroll()
      return { ok: true }
    case 'wpm_up':
      setWpm(wpm + 10)
      note(`Speed · ${wpm} WPM`)
      return { ok: true }
    case 'wpm_down':
      setWpm(wpm - 10)
      note(`Speed · ${wpm} WPM`)
      return { ok: true }
    case 'width_lens':
      applyWidth('lens')
      return { ok: true }
    case 'width_studio':
      applyWidth('studio')
      return { ok: true }
    case 'width_wide':
      applyWidth('wide')
      return { ok: true }
    case 'up':
    case 'down':
    case 'restart':
    case 'bottom':
    case 'pause':
    case 'resume':
      command(action)
      return { ok: true }
    default:
      return { ok: false, error: 'Unknown action: ' + action }
  }
}

/* ---------- Host /cast Publishing & Pairing Dialog ---------- */

function publish(forceFull = false) {
  if (CONFIG.mode === 'lan' || cast?.readyState !== 1) return
  const includeScript = forceFull || scriptVersion !== lastSentScriptVersion
  const payload = {
    type: 'state',
    scriptVersion,
    pos,
    matched: !!nodes[pos]?.classList.contains('matched'),
    listening: !!session,
    paused,
    mirror: isMirrored,
    vertical: isVertical,
    size,
    edit: pending ? [$('question').textContent, $('original').textContent, $('replacement').textContent] : null,
    dialogOpen: !!document.querySelector('dialog[open]'),
    readAll: readAllMode,
    autoOn: autoRaf !== null,
    wpm,
    width: currentWidth,
  }
  if (includeScript) {
    payload.script = script
    lastSentScriptVersion = scriptVersion
  }
  try { cast.send(JSON.stringify(payload)) } catch {}
}

function renderPairTab() {
  const isDisplay = activePairTab === 'display'
  $('tabDisplay').setAttribute('aria-selected', String(isDisplay))
  $('tabRemote').setAttribute('aria-selected', String(!isDisplay))
  $('qrRoleHint').textContent = isDisplay
    ? 'Read-only view for a phone, tablet, or second screen.'
    : 'Touch remote with line controls and script editor.'
  if (!sessionData) {
    $('qr').hidden = true
    $('address').textContent = ''
    $('copyUrl').disabled = true
    $('regenQr').disabled = true
    return
  }
  const url = isDisplay ? sessionData.displayUrl : sessionData.remoteUrl
  const qr = isDisplay ? sessionData.displayQr : sessionData.remoteQr
  if (url && qr) {
    $('qr').src = qr
    $('qr').hidden = false
    $('address').textContent = url
    $('copyUrl').disabled = false
    $('regenQr').disabled = false
  } else {
    $('qr').hidden = true
    $('address').textContent = ''
    $('copyUrl').disabled = true
    $('regenQr').disabled = true
  }
}

function renderIpOptions() {
  const ips = sessionData?.ips || []
  const row = $('ipRow')
  const select = $('ipSelect')
  if (ips.length <= 1) {
    row.hidden = true
    return
  }
  row.hidden = false
  select.replaceChildren()
  for (const entry of ips) {
    const opt = document.createElement('option')
    opt.value = entry.ip
    opt.textContent = (entry.label || entry.ip) + (entry.label && !entry.label.includes(entry.ip) ? ' (' + entry.ip + ')' : '')
    if (entry.ip === sessionData.ip) opt.selected = true
    select.append(opt)
  }
}

function setPairLabel(text) {
  const target = $('pair')?.querySelector('span') || $('pair')
  if (target) target.textContent = text
}

function renderDevices() {
  const list = $('deviceList')
  const count = connectedDevices.length
  $('deviceCount').textContent = count + ' connected'
  if (cast?.readyState === 1) {
    setPairLabel(count ? 'Wireless (' + count + ')' : 'Wireless …')
    $('pair').ariaPressed = 'true'
  }
  list.replaceChildren()
  if (!count) {
    const li = document.createElement('li')
    li.className = 'dev-empty'
    li.textContent = 'No devices connected yet.'
    list.append(li)
    return
  }
  for (const dev of connectedDevices) {
    const li = document.createElement('li')
    const badge = document.createElement('span')
    badge.className = 'badge ' + (dev.role === 'remote' ? 'remote' : 'display')
    badge.textContent = dev.role === 'remote' ? 'Remote' : 'Display'
    const meta = document.createElement('span')
    meta.className = 'dev-meta'
    const uaShort = shortenUa(dev.ua || '')
    meta.textContent = dev.ip + (uaShort ? ' · ' + uaShort : '')
    meta.title = dev.ua || dev.ip
    const kickBtn = document.createElement('button')
    kickBtn.type = 'button'
    kickBtn.className = 'small danger'
    kickBtn.textContent = 'Kick'
    kickBtn.onclick = () => {
      if (cast?.readyState === 1) {
        cast.send(JSON.stringify({ type: 'kick', clientId: dev.id }))
      }
    }
    li.append(badge, meta, kickBtn)
    list.append(li)
  }
}

function shortenUa(ua) {
  if (!ua) return ''
  if (/iPhone/i.test(ua)) return 'iPhone'
  if (/iPad/i.test(ua)) return 'iPad'
  if (/Android/i.test(ua)) return 'Android'
  if (/Edg\//i.test(ua)) return 'Edge'
  if (/Chrome\//i.test(ua)) return 'Chrome'
  if (/Firefox\//i.test(ua)) return 'Firefox'
  if (/Safari\//i.test(ua)) return 'Safari'
  return ua.slice(0, 22)
}

function pair() {
  if (!$('pairing').open) $('pairing').showModal()
  if (cast) return
  $('pairStatus').textContent = 'Opening wireless server…'
  sessionData = null
  connectedDevices = []
  renderPairTab()
  renderDevices()
  const ws = cast = new WebSocket('ws://' + location.host + '/cast')
  ws.onmessage = e => {
    let data
    try { data = JSON.parse(e.data) } catch { return }
    if (data.type === 'error' || (data.error && !data.type)) {
      const msg = data.error || 'Wireless error'
      note(msg)
      $('pairStatus').textContent = msg
      return
    }
    if (data.type === 'session') {
      sessionData = data
      renderIpOptions()
      renderPairTab()
      $('pairStatus').textContent = 'Scan a QR code on the same trusted Wi-Fi.'
      setPairLabel(connectedDevices.length ? 'Wireless (' + connectedDevices.length + ')' : 'Wireless …')
      $('pair').ariaPressed = 'true'
      publish(true)
      return
    }
    if (data.type === 'devices') {
      connectedDevices = Array.isArray(data.devices) ? data.devices : []
      renderDevices()
      $('pairStatus').textContent = connectedDevices.length
        ? connectedDevices.length + ' device' + (connectedDevices.length === 1 ? '' : 's') + ' connected'
        : 'Scan a QR code on the same trusted Wi-Fi.'
      return
    }
    if (data.type === 'command') {
      const res = applyControlAction(data.action, data.value)
      if (ws.readyState === 1) {
        const ack = {
          type: 'ack',
          clientId: data.clientId,
          requestId: data.requestId,
          ok: res.ok,
        }
        if (res.error) ack.error = res.error
        if (data.action === 'load') ack.script = script
        ws.send(JSON.stringify(ack))
      }
      return
    }
  }
  ws.onclose = () => {
    if (cast !== ws) return
    cast = null
    sessionData = null
    connectedDevices = []
    setPairLabel('Wireless')
    $('pair').ariaPressed = 'false'
    renderPairTab()
    renderIpOptions()
    renderDevices()
    if ($('pairStatus').textContent === 'Opening wireless server…') {
      $('pairStatus').textContent = 'Could not start sharing'
    } else {
      $('pairStatus').textContent = 'Sharing stopped.'
    }
  }
}

/* ---------- Keep Awake Helper for LAN Display / Remote ---------- */

function setupKeepAwake(btn) {
  if (!btn) return
  const video = $('nosleepVideo')
  let wakeLock = null
  let active = false

  // Always offer the pill on LAN over insecure HTTP, or when wake lock API exists on LAN.
  btn.hidden = false

  function updateBtn() {
    btn.ariaPressed = String(active)
    btn.textContent = active ? 'Awake ✓' : 'Keep awake'
  }

  async function enable() {
    if (window.isSecureContext && navigator.wakeLock?.request) {
      try {
        wakeLock = await navigator.wakeLock.request('screen')
        wakeLock.addEventListener?.('release', () => {
          if (active && document.hidden) return
          active = false
          updateBtn()
        })
        active = true
        updateBtn()
        return
      } catch {}
    }
    if (video) {
      try {
        video.hidden = false
        video.muted = true
        video.playsInline = true
        await video.play()
        active = true
        updateBtn()
        return
      } catch {
        video.hidden = true
        note('Tap again to keep the screen awake.')
      }
    }
  }

  function disable() {
    active = false
    wakeLock?.release?.().catch(() => {})
    wakeLock = null
    if (video) {
      try { video.pause() } catch {}
      video.hidden = true
    }
    updateBtn()
  }

  btn.onclick = () => { if (active) disable(); else enable() }
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && active && window.isSecureContext && navigator.wakeLock?.request && (!wakeLock || wakeLock.released)) {
      enable()
    }
  })
}

/* ---------- Local PC Reader Setup ---------- */

const channel = typeof BroadcastChannel === 'function' ? new BroadcastChannel('pace-local-v1') : null


/* ---------- Personal Voice Calibration & Feedback ---------- */

const CAL_LINES = [
  'Welcome to your studio broadcast.',
  'Read naturally at your own pace.',
  'Very good video works well with bright light.',
  'Take a brief pause between paragraphs.',
  'The people watching want clear words.',
  'Prompter pause then prompter resume.',
]

let calState = null

function alignPairsForCalibration(expectedTokens, heardTokens) {
  let exact = 0
  let phon = 0
  const pairs = []
  const usedHeard = new Set()
  for (let i = 0; i < expectedTokens.length; i++) {
    const exp = expectedTokens[i]
    let found = -1
    for (let d = 0; d <= 2; d++) {
      for (const idx of [i + d, i - d]) {
        if (idx < 0 || idx >= heardTokens.length || usedHeard.has(idx)) continue
        if (heardTokens[idx] === exp) { found = idx; break }
      }
      if (found !== -1) break
    }
    if (found !== -1) {
      usedHeard.add(found)
      exact++
      continue
    }
    for (let d = 0; d <= 2; d++) {
      for (const idx of [i + d, i - d]) {
        if (idx < 0 || idx >= heardTokens.length || usedHeard.has(idx)) continue
        const h = heardTokens[idx]
        if (canonical(h) === canonical(exp) || (h.length >= 3 && exp.length >= 3 && (phonetic(h) === phonetic(exp) || isNearMatch(h, exp)))) {
          found = idx
          break
        }
      }
      if (found !== -1) break
    }
    if (found !== -1) {
      usedHeard.add(found)
      phon++
      const h = heardTokens[found]
      if (h !== exp && canonical(h) !== canonical(exp) && /^[a-z]{3,}$/.test(h) && /^[a-z]{3,}$/.test(exp)) {
        pairs.push([h, exp])
      }
    }
  }
  return { exact, phon, total: expectedTokens.length, pairs }
}

function stopCalibrationAudio() {
  if (!calState) return
  const st = calState
  st.stream?.getTracks().forEach(t => { try { t.stop() } catch {} })
  st.ctx?.close?.().catch(() => {})
  st.ws?.close?.()
  st.active = false
}

function showCalLine(idx) {
  if (!calState) return
  calState.idx = idx
  calState.currentHeard = ''
  calState.accumulated = []
  $('calStep').textContent = `Line ${idx + 1} of ${CAL_LINES.length}`
  $('calSentence').textContent = CAL_LINES[idx]
  $('calHeard').textContent = 'Listening…'
  $('calNext').hidden = idx >= CAL_LINES.length - 1
  $('calFinish').hidden = idx < CAL_LINES.length - 1
  if (calState.ws?.readyState === 1) {
    const lineWords = normalizePhrase(CAL_LINES[idx])
    calState.ws.send(JSON.stringify({ cmd: 'hotwords', words: lineWords }))
    calState.ws.send(JSON.stringify({ cmd: 'reset' }))
  }
}

function sendAliasCommand(payload) {
  try {
    const ws = new WebSocket('ws://' + location.host + '/voice')
    let done = false
    const finish = () => {
      if (done) return
      done = true
      clearTimeout(timer)
      try { ws.close() } catch {}
    }
    const timer = setTimeout(finish, 2000)
    ws.onopen = () => {
      try { ws.send(JSON.stringify(payload)) } catch { finish() }
    }
    ws.onmessage = e => {
      let msg
      try { msg = JSON.parse(e.data) } catch { return }
      if (msg?.type === 'aliases' || msg?.type === 'error') {
        if (msg.type === 'aliases' && msg.aliases && typeof msg.aliases === 'object') {
          personalAliases = Object.assign(Object.create(null), msg.aliases)
          updateAliasSummary()
        } else if (msg.type === 'error' && msg.error) {
          note(msg.error)
        }
        finish()
      }
    }
    ws.onerror = finish
    ws.onclose = finish
  } catch {}
}

function finishCalibration() {
  if (!calState) return
  const finalTxt = [...calState.accumulated, calState.currentHeard].join(' ').trim()
  calState.recorded[calState.idx] = finalTxt
  const peak = calState.maxPeak
  const avgRms = calState.rmsCount ? calState.rmsSum / calState.rmsCount : 0
  const recorded = calState.recorded.slice()
  stopCalibrationAudio()

  let exact = 0
  let phon = 0
  let total = 0
  const learned = {}
  const examples = []
  for (let i = 0; i < CAL_LINES.length; i++) {
    const exp = normalizePhrase(CAL_LINES[i])
    const hrd = normalizePhrase(recorded[i] || '')
    const res = alignPairsForCalibration(exp, hrd)
    exact += res.exact
    phon += res.phon
    total += res.total
    for (const [h, e] of res.pairs) {
      learned[h] = e
      if (examples.length < 12) examples.push(`${h} → ${e}`)
    }
  }
  const accPct = total ? Math.round(((exact + phon * 0.85) / total) * 100) : 0
  $('calAcc').textContent = accPct + '%'

  const tips = []
  if (peak > 0.96) tips.push('Audio is clipping — lower Windows mic volume or step back slightly.')
  else if (avgRms < 0.012) tips.push('Mic level is quite low — speak closer or raise input gain.')
  else tips.push('Mic volume looks healthy.')
  if (exact === total) tips.push('Great clarity — every word matched directly.')
  else if (examples.length) tips.push(`Saved ${Object.keys(learned).length} sound correction${Object.keys(learned).length === 1 ? '' : 's'} for your voice.`)
  else tips.push('Enunciate word endings slightly on short trigger words.')

  $('calFeedback').textContent = tips.join(' ')
  const list = $('calAliasList')
  list.replaceChildren()
  const entries = Object.entries({ ...personalAliases, ...learned })
  if (!entries.length) {
    const li = document.createElement('li')
    li.className = 'empty'
    li.textContent = 'No corrections needed yet.'
    list.append(li)
  } else {
    for (const [h, e] of entries.slice(-16)) {
      const li = document.createElement('li')
      li.textContent = `${h} → ${e}`
      list.append(li)
    }
  }

  $('calRunBox').hidden = true
  $('calResults').hidden = false

  if (Object.keys(learned).length) {
    personalAliases = Object.assign(Object.create(null), personalAliases, learned)
    updateAliasSummary()
    sendAliasCommand({ cmd: 'aliases_save', aliases: learned })
    sendHotwords()
  }
}

async function startCalibration() {
  if (session) stop()
  if (calState) stopCalibrationAudio()
  if (autoRaf !== null) stopAutoScroll()
  $('calRunBox').hidden = false
  $('calResults').hidden = true
  $('calStart').hidden = true
  $('calPeakBadge').textContent = 'Connecting…'
  const st = calState = {
    active: true, idx: 0, recorded: new Array(CAL_LINES.length).fill(''),
    accumulated: [], currentHeard: '', maxPeak: 0, rmsSum: 0, rmsCount: 0,
  }
  try {
    st.ctx = new AudioContext({ sampleRate: 16000 })
    await st.ctx.resume()
    if (!st.active) { stopCalibrationAudio(); return }
    const stream = await openMicStream()
    if (!st.active) { stream.getTracks().forEach(t => { try { t.stop() } catch {} }); stopCalibrationAudio(); return }
    st.stream = stream
    await st.ctx.audioWorklet.addModule('/mic.js')
    if (!st.active) { stopCalibrationAudio(); return }
    const ws = st.ws = new WebSocket('ws://' + location.host + '/voice')
    const mic = new AudioWorkletNode(st.ctx, 'mic')
    mic.port.onmessage = e => {
      if (!st.active || ws.readyState !== 1) return
      const pcm = new Int16Array(e.data)
      let sum = 0
      let pk = 0
      for (let i = 0; i < pcm.length; i++) {
        const v = Math.abs(pcm[i]) / 32768
        if (v > pk) pk = v
        sum += v * v
      }
      const rms = Math.sqrt(sum / pcm.length)
      if (pk > st.maxPeak) st.maxPeak = pk
      if (rms > 0.005) { st.rmsSum += rms; st.rmsCount++ }
      $('calMeterBar').style.width = Math.min(100, Math.sqrt(rms) * 340) + '%'
      $('calPeakBadge').textContent = pk > 0.96 ? 'Too loud' : rms > 0.005 ? 'Listening' : 'Quiet'
      ws.send(e.data)
    }
    ws.onopen = () => {
      if (!st.active) return
      const src = st.ctx.createMediaStreamSource(st.stream)
      const sink = st.ctx.createGain()
      sink.gain.value = 0
      src.connect(mic)
      mic.connect(sink)
      sink.connect(st.ctx.destination)
      showCalLine(0)
    }
    ws.onmessage = e => {
      if (!st.active) return
      let msg
      try { msg = JSON.parse(e.data) } catch { return }
      if (!Array.isArray(msg)) {
        if (msg?.type === 'error' && msg.error) {
          stopCalibrationAudio()
          $('calStart').hidden = false
          $('calPeakBadge').textContent = 'Unavailable'
          $('calHeard').textContent = msg.error
          note(msg.error)
        }
        return
      }
      const [txt, isFinal] = msg
      if (isFinal && txt) {
        st.accumulated.push(txt)
        st.currentHeard = ''
      } else {
        st.currentHeard = txt || ''
      }
      const preview = [...st.accumulated, st.currentHeard].join(' ').trim()
      if (preview) $('calHeard').textContent = 'Heard: “' + preview + '”'
    }
    ws.onerror = () => {
      if (!st.active) return
      stopCalibrationAudio()
      $('calStart').hidden = false
      $('calPeakBadge').textContent = 'Error'
      note('Could not connect to speech server.')
    }
    ws.onclose = () => {
      if (!st.active) return
      stopCalibrationAudio()
      $('calStart').hidden = false
      $('calPeakBadge').textContent = 'Disconnected'
    }
  } catch (err) {
    stopCalibrationAudio()
    $('calStart').hidden = false
    note('Could not start calibration · ' + (err?.name || 'error'))
  }
}

function initCalibrationUI() {
  if (!$('openCalibrate')) return
  $('openCalibrate').onclick = () => {
    $('guide').close()
    $('calRunBox').hidden = false
    $('calResults').hidden = true
    $('calStart').hidden = false
    $('calNext').hidden = true
    $('calFinish').hidden = true
    $('calStep').textContent = `Line 1 of ${CAL_LINES.length}`
    $('calSentence').textContent = CAL_LINES[0]
    $('calHeard').textContent = 'Click Start check and read each line naturally.'
    $('calMeterBar').style.width = '0'
    $('calPeakBadge').textContent = 'Ready'
    $('calibrate').showModal()
  }
  const closeCal = () => {
    stopCalibrationAudio()
    $('calibrate').close()
  }
  $('calClose').onclick = closeCal
  $('calibrate').oncancel = () => stopCalibrationAudio()
  $('calStart').onclick = startCalibration
  $('calRestart').onclick = startCalibration
  $('calNext').onclick = () => {
    if (!calState) return
    calState.recorded[calState.idx] = [...calState.accumulated, calState.currentHeard].join(' ').trim()
    showCalLine(calState.idx + 1)
  }
  $('calFinish').onclick = finishCalibration
  $('calResetAliases').onclick = () => {
    personalAliases = Object.create(null)
    updateAliasSummary()
    sendAliasCommand({ cmd: 'aliases_clear' })
    const list = $('calAliasList')
    list.replaceChildren()
    const li = document.createElement('li')
    li.className = 'empty'
    li.textContent = 'Cleared. Run calibration anytime.'
    list.append(li)
    note('Personal aliases cleared')
  }
}

/* ---------- Local Script Library & Import/Export ---------- */

function formatRelativeTime(ms) {
  const diff = Math.max(0, Date.now() - Number(ms || 0))
  const sec = Math.floor(diff / 1000)
  if (sec < 60) return 'just now'
  const min = Math.floor(sec / 60)
  if (min < 60) return `${min}m ago`
  const hr = Math.floor(min / 60)
  if (hr < 24) return `${hr}h ago`
  const days = Math.floor(hr / 24)
  if (days < 7) return `${days}d ago`
  try { return new Date(Number(ms)).toLocaleDateString() } catch { return '' }
}

function updateWriteBackBtn() {
  const btn = $('writeBackBtn')
  if (!btn) return
  if (!writeReturnToLib && !currentLibFolder) {
    btn.hidden = true
    return
  }
  btn.hidden = false
  btn.textContent = currentLibFolder ? `← ${currentLibFolder}` : '← Library'
  btn.title = currentLibFolder ? `Back to folder “${currentLibFolder}”` : 'Back to Library'
}

function startNewScript(keepFolder = true) {
  const targetFolder = keepFolder
    ? (($('scriptFolder')?.value || currentLibFolder || activeScriptFolder || '').trim())
    : ''
  activeScriptId = ''
  activeScriptTitle = ''
  activeScriptFolder = targetFolder
  safeSetStorage('paceActiveScriptId', '')
  safeSetStorage('paceActiveScriptTitle', '')
  safeSetStorage('paceActiveScriptFolder', targetFolder)
  if ($('scriptTitle')) $('scriptTitle').value = ''
  populateFolderFilter()
  if (area) area.value = ''
  updateEditorStats()
  switchEditorTab('write')
  setWriteStatus(targetFolder ? `New script in ${targetFolder}` : 'New script')
  area?.focus()
}

function switchEditorTab(tab) {
  const isLib = tab === 'library'
  if ($('editorTabWrite')) $('editorTabWrite').setAttribute('aria-selected', String(!isLib))
  if ($('editorTabLib')) $('editorTabLib').setAttribute('aria-selected', String(isLib))
  if ($('editorWritePane')) $('editorWritePane').hidden = isLib
  if ($('editorLibPane')) $('editorLibPane').hidden = !isLib
  if ($('clear')) $('clear').hidden = isLib
  if ($('writeNewScriptBtn')) $('writeNewScriptBtn').hidden = isLib
  if ($('save')) $('save').hidden = isLib
  if (!isLib) updateWriteBackBtn()
  if (isLib) loadLibrary()
}

function setLibNotice(msg) {
  const el = $('libNotice')
  if (!el) return
  el.textContent = msg || ''
  el.hidden = !msg
}

async function apiJson(url, opts = {}) {
  const headers = Object.assign({}, opts.headers || {})
  if (opts.body !== undefined && !headers['Content-Type']) {
    headers['Content-Type'] = 'application/json'
  }
  const res = await fetch(url, {
    ...opts,
    headers,
    cache: 'no-store',
  })
  let data = null
  try { data = await res.json() } catch {}
  if (!res.ok) {
    throw new Error(data?.error || `Request failed (${res.status})`)
  }
  return data
}

function setWriteStatus(msg, isErr = false) {
  const el = $('writeStatus')
  if (!el) return
  if (writeStatusTimer) { clearTimeout(writeStatusTimer); writeStatusTimer = null }
  el.textContent = msg || ''
  el.hidden = !msg
  el.classList.toggle('err', !!isErr)
  if (msg) {
    writeStatusTimer = setTimeout(() => {
      el.hidden = true
      el.textContent = ''
      writeStatusTimer = null
    }, 4000)
  }
}

function getAllFolders() {
  const merged = []
  const seen = new Set()
  for (const name of [...libFolders, ...libScripts.map(s => (s.folder || '').trim())]) {
    const clean = String(name || '').trim()
    if (!clean) continue
    const key = clean.toLowerCase()
    if (!seen.has(key)) {
      seen.add(key)
      merged.push(clean)
    }
  }
  merged.sort((a, b) => a.localeCompare(b, undefined, { sensitivity: 'base' }))
  return merged
}

function populateFolderFilter() {
  const sel = $('scriptFolder')
  if (!sel) return
  const desired = activeScriptFolder || ''
  const folders = getAllFolders()
  if (desired && !folders.some(f => f.toLowerCase() === desired.toLowerCase())) {
    folders.push(desired)
    folders.sort((a, b) => a.localeCompare(b, undefined, { sensitivity: 'base' }))
  }
  sel.replaceChildren()
  const noneOpt = document.createElement('option')
  noneOpt.value = ''
  noneOpt.textContent = 'No folder'
  sel.append(noneOpt)
  for (const folder of folders) {
    const opt = document.createElement('option')
    opt.value = folder
    opt.textContent = folder
    sel.append(opt)
  }
  const match = folders.find(f => f.toLowerCase() === desired.toLowerCase())
  sel.value = match || ''
}

function buildScriptItemEl(item, showFolderBadge) {
  const li = document.createElement('li')
  li.className = 'lib-item' + (item.id === activeScriptId ? ' active' : '')

  const head = document.createElement('div')
  head.className = 'lib-item-head'
  const titleEl = document.createElement('span')
  titleEl.className = 'lib-item-title'
  titleEl.textContent = item.title || 'Untitled script'
  head.append(titleEl)

  const meta = document.createElement('div')
  meta.className = 'lib-item-meta'
  if (showFolderBadge && item.folder) {
    const fb = document.createElement('span')
    fb.className = 'lib-folder-badge'
    fb.textContent = item.folder
    meta.append(fb)
  }
  const wc = Number(item.wordCount) || 0
  const secs = wc ? Math.max(1, Math.round((wc / wpm) * 60)) : 0
  const statsSpan = document.createElement('span')
  statsSpan.textContent = `${wc} word${wc === 1 ? '' : 's'} · ~${formatClockShort(secs)} · ${formatRelativeTime(item.updatedAt)}`
  meta.append(statsSpan)

  const actions = document.createElement('div')
  actions.className = 'lib-item-actions'

  const openBtn = document.createElement('button')
  openBtn.type = 'button'
  openBtn.className = 'small'
  openBtn.textContent = 'Open'
  openBtn.onclick = () => openLibraryScript(item.id)

  const dupBtn = document.createElement('button')
  dupBtn.type = 'button'
  dupBtn.className = 'small'
  dupBtn.textContent = 'Duplicate'
  dupBtn.onclick = () => duplicateLibraryScript(item.id)

  actions.append(openBtn, dupBtn)

  if (libPendingDeleteId === item.id) {
    const confirmBtn = document.createElement('button')
    confirmBtn.type = 'button'
    confirmBtn.className = 'small danger'
    confirmBtn.textContent = 'Confirm delete'
    confirmBtn.onclick = () => deleteLibraryScript(item.id)
    const cancelBtn = document.createElement('button')
    cancelBtn.type = 'button'
    cancelBtn.className = 'small'
    cancelBtn.textContent = 'Cancel'
    cancelBtn.onclick = () => { libPendingDeleteId = ''; renderLibrary() }
    actions.append(confirmBtn, cancelBtn)
  } else {
    const delBtn = document.createElement('button')
    delBtn.type = 'button'
    delBtn.className = 'small danger'
    delBtn.textContent = 'Delete'
    delBtn.onclick = () => { libPendingDeleteId = item.id; renderLibrary() }
    actions.append(delBtn)
  }

  li.append(head, meta, actions)
  return li
}

function makeFolderSvg() {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg')
  svg.setAttribute('viewBox', '0 0 24 24')
  const path = document.createElementNS('http://www.w3.org/2000/svg', 'path')
  path.setAttribute('d', 'M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z')
  svg.append(path)
  return svg
}

function updateBreadcrumb() {
  const bar = $('libBreadcrumb')
  const nameEl = $('libBreadcrumbName')
  const delBtn = $('libDeleteFolderBtn')
  const cancelBtn = $('libCancelDeleteFolderBtn')
  if (!bar || !nameEl) return
  if (!currentLibFolder) {
    bar.hidden = true
    libPendingDeleteFolder = false
    return
  }
  bar.hidden = false
  nameEl.replaceChildren(makeFolderSvg(), document.createTextNode(currentLibFolder))
  if (delBtn) delBtn.textContent = libPendingDeleteFolder ? 'Confirm delete' : 'Delete folder'
  if (cancelBtn) cancelBtn.hidden = !libPendingDeleteFolder
}

function renderLibrary() {
  const list = $('libList')
  const empty = $('libEmpty')
  if (!list || !empty) return
  const q = ($('libSearch')?.value || '').trim().toLowerCase()
  const folders = getAllFolders()
  if (currentLibFolder && !folders.some(f => f.toLowerCase() === currentLibFolder.toLowerCase())) {
    currentLibFolder = ''
  }
  updateBreadcrumb()
  list.replaceChildren()

  if (q) {
    const matches = libScripts.filter(s => {
      const hay = `${s.title || ''} ${s.folder || ''} ${(s.tags || []).join(' ')}`.toLowerCase()
      return hay.includes(q)
    })
    for (const item of matches) list.append(buildScriptItemEl(item, true))
    empty.hidden = matches.length > 0
    empty.textContent = 'No scripts match your search.'
    return
  }

  if (currentLibFolder) {
    const inside = libScripts.filter(s => (s.folder || '').trim().toLowerCase() === currentLibFolder.toLowerCase())
    for (const item of inside) list.append(buildScriptItemEl(item, false))
    empty.hidden = inside.length > 0
    empty.textContent = `No scripts in “${currentLibFolder}” yet. Click + Script to add one.`
    return
  }

  // Root view: show clickable folders first, then unfiled scripts
  for (const folder of folders) {
    const count = libScripts.filter(s => (s.folder || '').trim().toLowerCase() === folder.toLowerCase()).length
    const li = document.createElement('li')
    li.className = 'lib-folder-card'
    li.tabIndex = 0
    li.setAttribute('role', 'button')
    li.setAttribute('aria-label', `Open folder ${folder}`)
    const info = document.createElement('div')
    info.className = 'lib-folder-info'
    const nameEl = document.createElement('span')
    nameEl.className = 'lib-folder-name'
    nameEl.textContent = folder
    const countEl = document.createElement('span')
    countEl.className = 'lib-folder-count'
    countEl.textContent = count === 0 ? 'Empty' : `${count} script${count === 1 ? '' : 's'}`
    info.append(nameEl, countEl)
    const openBtn = document.createElement('button')
    openBtn.type = 'button'
    openBtn.className = 'lib-folder-open-btn small'
    openBtn.textContent = 'Open →'
    const openFolder = () => {
      currentLibFolder = folder
      libPendingDeleteFolder = false
      renderLibrary()
    }
    openBtn.onclick = e => { e.stopPropagation(); openFolder() }
    li.onclick = openFolder
    li.onkeydown = e => {
      if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); openFolder() }
    }
    li.append(makeFolderSvg(), info, openBtn)
    list.append(li)
  }

  const unfiled = libScripts.filter(s => !(s.folder || '').trim())
  for (const item of unfiled) list.append(buildScriptItemEl(item, false))

  const hasAny = folders.length > 0 || unfiled.length > 0
  empty.hidden = hasAny
  if (!hasAny) {
    empty.textContent = libAvailable
      ? 'No folders or scripts yet. Create a folder or save a script from Write.'
      : 'Library unavailable in this session.'
  }
}

async function createLibraryFolder(rawName) {
  const name = String(rawName || '').trim()
  if (!name) { setLibNotice('Enter a folder name.'); return }
  try {
    const data = await apiJson('/api/scripts/folders', {
      method: 'POST',
      body: JSON.stringify({ name }),
    })
    libFolders = Array.isArray(data?.folders) ? data.folders : libFolders
    setLibNotice('')
    if ($('newFolderBar')) $('newFolderBar').hidden = true
    if ($('newFolderInput')) $('newFolderInput').value = ''
    populateFolderFilter()
    renderLibrary()
  } catch (err) {
    setLibNotice('Could not create folder · ' + (err?.message || 'error'))
  }
}

async function deleteCurrentFolder() {
  if (!currentLibFolder) return
  if (!libPendingDeleteFolder) {
    libPendingDeleteFolder = true
    updateBreadcrumb()
    return
  }
  const target = currentLibFolder
  try {
    const data = await apiJson('/api/scripts/folders', {
      method: 'DELETE',
      body: JSON.stringify({ name: target }),
    })
    libFolders = Array.isArray(data?.folders) ? data.folders : []
    currentLibFolder = ''
    libPendingDeleteFolder = false
    if (activeScriptFolder.toLowerCase() === target.toLowerCase()) {
      activeScriptFolder = ''
      safeSetStorage('paceActiveScriptFolder', '')
    }
    await loadLibrary()
    setLibNotice(`Deleted folder “${target}” (scripts moved to root).`)
  } catch (err) {
    libPendingDeleteFolder = false
    updateBreadcrumb()
    setLibNotice('Could not delete folder · ' + (err?.message || 'error'))
  }
}

async function loadLibrary() {
  if (CONFIG.mode === 'lan') return
  try {
    const data = await apiJson('/api/scripts')
    libScripts = Array.isArray(data?.scripts) ? data.scripts : []
    if (Array.isArray(data?.folders)) libFolders = data.folders
    libAvailable = true
    setLibNotice('')
  } catch (err) {
    libAvailable = false
    setLibNotice('Local library unavailable · ' + (err?.message || 'offline'))
  }
  populateFolderFilter()
  renderLibrary()
}

function defaultTitleFromBody(body) {
  const first = String(body || '').split('\n').map(l => l.trim()).find(l => l && !DIVIDER_RE.test(l)) || 'Untitled script'
  return first.replace(SPEAKER_RE, '').replace(/\[[^\]\n]{1,60}\]/g, '').replace(/\*\*/g, '').trim().slice(0, 60) || 'Untitled script'
}

async function saveCurrentToLibrary() {
  const body = cleanPastedText(area?.value || '').trim()
  if (!body) { setWriteStatus('Paste a script first', true); return }
  const title = ($('scriptTitle')?.value || '').trim() || defaultTitleFromBody(body)
  const folder = ($('scriptFolder')?.value || '').trim()
  const payload = { title, folder, tags: [], body }
  try {
    let saved
    if (activeScriptId && libScripts.some(s => s.id === activeScriptId)) {
      saved = await apiJson('/api/scripts/' + encodeURIComponent(activeScriptId), {
        method: 'PUT',
        body: JSON.stringify(payload),
      })
    } else if (activeScriptId) {
      try {
        saved = await apiJson('/api/scripts/' + encodeURIComponent(activeScriptId), {
          method: 'PUT',
          body: JSON.stringify(payload),
        })
      } catch (putErr) {
        if (/404|not found/i.test(String(putErr?.message || ''))) {
          saved = await apiJson('/api/scripts', { method: 'POST', body: JSON.stringify(payload) })
        } else {
          throw putErr
        }
      }
    } else {
      saved = await apiJson('/api/scripts', {
        method: 'POST',
        body: JSON.stringify(payload),
      })
    }
    const rec = saved?.script || saved
    if (rec?.id) {
      activeScriptId = rec.id
      activeScriptTitle = rec.title || title
      activeScriptFolder = rec.folder || folder
      safeSetStorage('paceActiveScriptId', activeScriptId)
      safeSetStorage('paceActiveScriptTitle', activeScriptTitle)
      safeSetStorage('paceActiveScriptFolder', activeScriptFolder)
      if ($('scriptTitle')) $('scriptTitle').value = activeScriptTitle
      populateFolderFilter()
    }
    currentLibFolder = activeScriptFolder || ''
    await loadLibrary()
    switchEditorTab('library')
    setWriteStatus('Saved')
  } catch (err) {
    setWriteStatus('Could not save', true)
  }
}

async function openLibraryScript(id) {
  try {
    const data = await apiJson('/api/scripts/' + encodeURIComponent(id))
    const rec = data?.script || data
    if (!rec?.body && rec?.body !== '') return
    activeScriptId = rec.id || id
    activeScriptTitle = rec.title || ''
    activeScriptFolder = rec.folder || ''
    safeSetStorage('paceActiveScriptId', activeScriptId)
    safeSetStorage('paceActiveScriptTitle', activeScriptTitle)
    safeSetStorage('paceActiveScriptFolder', activeScriptFolder)
    if ($('scriptTitle')) $('scriptTitle').value = activeScriptTitle
    populateFolderFilter()
    if (area) area.value = rec.body
    updateEditorStats()
    writeReturnToLib = true
    if (rec.folder) currentLibFolder = rec.folder
    switchEditorTab('write')
    setWriteStatus(`Opened “${activeScriptTitle || 'Untitled'}”`)
  } catch (err) {
    setLibNotice('Could not open script · ' + (err?.message || 'error'))
  }
}

async function duplicateLibraryScript(id) {
  try {
    const data = await apiJson('/api/scripts/' + encodeURIComponent(id))
    const rec = data?.script || data
    if (!rec) return
    const copyTitle = ((rec.title || 'Untitled') + ' (copy)').slice(0, 120)
    await apiJson('/api/scripts', {
      method: 'POST',
      body: JSON.stringify({
        title: copyTitle,
        folder: rec.folder || '',
        tags: Array.isArray(rec.tags) ? rec.tags : [],
        body: rec.body || '',
      }),
    })
    await loadLibrary()
    setLibNotice('')
  } catch (err) {
    setLibNotice('Could not duplicate · ' + (err?.message || 'error'))
  }
}

async function deleteLibraryScript(id) {
  try {
    await apiJson('/api/scripts/' + encodeURIComponent(id), { method: 'DELETE' })
    if (activeScriptId === id) {
      activeScriptId = ''
      safeSetStorage('paceActiveScriptId', '')
    }
    libPendingDeleteId = ''
    await loadLibrary()
  } catch (err) {
    libPendingDeleteId = ''
    setLibNotice('Could not delete · ' + (err?.message || 'error'))
  }
}

async function importScriptFile(file, loadDirectlyToStage = false) {
  if (!file) return
  const name = String(file.name || 'script.txt')
  if (!/\.(txt|md|srt|docx|pdf)$/i.test(name)) {
    const msg = 'Use .txt, .md, .srt, .docx, or .pdf'
    if (loadDirectlyToStage) note(msg)
    else setWriteStatus(msg, true)
    return
  }
  if (file.size > 2 * 1024 * 1024) {
    const msg = 'File too large (max 2 MB)'
    if (loadDirectlyToStage) note(msg)
    else setWriteStatus(msg, true)
    return
  }
  try {
    const buf = new Uint8Array(await file.arrayBuffer())
    const contentBase64 = bytesToBase64(buf)
    const data = await apiJson('/api/scripts/import', {
      method: 'POST',
      body: JSON.stringify({ filename: name, contentBase64 }),
    })
    const title = data?.title || name.replace(/\.[^.]+$/, '')
    const body = cleanPastedText(data?.body || '').trim()
    if (!body) {
      if (loadDirectlyToStage) note('Imported file is empty')
      else setWriteStatus('Imported file is empty', true)
      return
    }
    activeScriptId = ''
    safeSetStorage('paceActiveScriptId', '')
    activeScriptTitle = title
    safeSetStorage('paceActiveScriptTitle', title)
    if ($('scriptTitle')) $('scriptTitle').value = title
    populateFolderFilter()
    if (area) area.value = body
    updateEditorStats()
    if (loadDirectlyToStage) {
      useScript(body, { id: '', title, folder: activeScriptFolder })
      note(`Imported “${title}”`)
    } else {
      switchEditorTab('write')
      setWriteStatus(`Imported “${title}”`)
    }
  } catch (err) {
    // Graceful local fallback for plain text / markdown if API is unavailable.
    if (/\.(txt|md)$/i.test(name)) {
      try {
        const body = cleanPastedText(await file.text()).trim()
        const title = name.replace(/\.[^.]+$/, '')
        if (!body) {
          if (loadDirectlyToStage) note('Imported file is empty')
          else setWriteStatus('Imported file is empty', true)
          return
        }
        if ($('scriptTitle')) $('scriptTitle').value = title
        if (area) area.value = body
        updateEditorStats()
        if (loadDirectlyToStage) {
          useScript(body, { id: '', title, folder: activeScriptFolder })
          note(`Imported “${title}”`)
        } else {
          switchEditorTab('write')
          setWriteStatus(`Imported “${title}”`)
        }
        return
      } catch {}
    }
    const msg = err?.message || 'Import failed'
    if (loadDirectlyToStage) note('Import failed · ' + msg)
    else setWriteStatus(msg, true)
  }
}

async function exportCurrentScript() {
  const body = cleanPastedText(area?.value || script).trim()
  if (!body) { setWriteStatus('Nothing to export', true); return }
  const title = ($('scriptTitle')?.value || activeScriptTitle || 'pace-script').trim()
  const safeName = title.toLowerCase().replace(/[^a-z0-9-_]+/g, '-').replace(/^-+|-+$/g, '') || 'pace-script'
  const filename = `${safeName}.md`

  if (typeof window.pywebview?.api?.save_script_file === 'function') {
    try {
      const res = await window.pywebview.api.save_script_file(filename, body)
      if (res?.cancelled) return
      if (res?.ok) {
        setWriteStatus(`Exported ${res.filename || filename}`)
      } else {
        setWriteStatus(res?.error || 'Export failed', true)
      }
      return
    } catch (err) {
      setWriteStatus(err?.message || 'Export failed', true)
      return
    }
  }

  try {
    const blob = new Blob([body], { type: 'text/markdown;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = filename
    document.body.append(a)
    a.click()
    a.remove()
    setTimeout(() => { try { URL.revokeObjectURL(url) } catch {} }, 1000)
    setWriteStatus(`Exported ${filename}`)
  } catch (err) {
    setWriteStatus(err?.message || 'Export failed', true)
  }
}

function bindDropZone(el, loadDirectlyToStage) {
  if (!el) return
  el.addEventListener('dragover', e => {
    if (!e.dataTransfer?.types?.includes('Files')) return
    e.preventDefault()
    el.classList.add('drop-active')
  })
  el.addEventListener('dragleave', e => {
    if (!el.contains(e.relatedTarget)) el.classList.remove('drop-active')
  })
  el.addEventListener('drop', e => {
    el.classList.remove('drop-active')
    const file = e.dataTransfer?.files?.[0]
    if (!file) return
    e.preventDefault()
    importScriptFile(file, loadDirectlyToStage)
  })
}

function initScriptLibrary() {
  if ($('editorTabWrite')) $('editorTabWrite').onclick = () => switchEditorTab('write')
  if ($('editorTabLib')) $('editorTabLib').onclick = () => switchEditorTab('library')
  if ($('saveToLib')) $('saveToLib').onclick = saveCurrentToLibrary
  if ($('scriptFolder')) {
    $('scriptFolder').onchange = () => {
      activeScriptFolder = ($('scriptFolder').value || '').trim()
      safeSetStorage('paceActiveScriptFolder', activeScriptFolder)
    }
  }
  if ($('importScriptBtn') && $('importFileInput')) {
    $('importScriptBtn').onclick = () => $('importFileInput').click()
    $('importFileInput').onchange = e => {
      const file = e.target.files?.[0]
      e.target.value = ''
      if (file) importScriptFile(file, false)
    }
  }
  if ($('exportScriptBtn')) $('exportScriptBtn').onclick = exportCurrentScript
  if ($('libSearch')) $('libSearch').oninput = renderLibrary
  if ($('libNewFolderBtn')) {
    $('libNewFolderBtn').onclick = () => {
      const bar = $('newFolderBar')
      if (!bar) return
      bar.hidden = !bar.hidden
      if (!bar.hidden) $('newFolderInput')?.focus()
    }
  }
  if ($('createFolderConfirm')) {
    $('createFolderConfirm').onclick = () => createLibraryFolder($('newFolderInput')?.value || '')
  }
  if ($('createFolderCancel')) {
    $('createFolderCancel').onclick = () => {
      if ($('newFolderBar')) $('newFolderBar').hidden = true
      if ($('newFolderInput')) $('newFolderInput').value = ''
      setLibNotice('')
    }
  }
  if ($('newFolderInput')) {
    $('newFolderInput').onkeydown = e => {
      if (e.key === 'Enter') {
        e.preventDefault()
        createLibraryFolder($('newFolderInput').value)
      } else if (e.key === 'Escape') {
        e.preventDefault()
        e.stopPropagation()
        if ($('newFolderBar')) $('newFolderBar').hidden = true
        $('newFolderInput').value = ''
      }
    }
  }
  if ($('libBackBtn')) {
    $('libBackBtn').onclick = () => {
      currentLibFolder = ''
      libPendingDeleteFolder = false
      renderLibrary()
    }
  }
  if ($('libDeleteFolderBtn')) $('libDeleteFolderBtn').onclick = deleteCurrentFolder
  if ($('libCancelDeleteFolderBtn')) {
    $('libCancelDeleteFolderBtn').onclick = () => {
      libPendingDeleteFolder = false
      updateBreadcrumb()
    }
  }
  if ($('writeBackBtn')) {
    $('writeBackBtn').onclick = () => {
      switchEditorTab('library')
    }
  }
  if ($('writeNewScriptBtn')) {
    $('writeNewScriptBtn').onclick = () => startNewScript(true)
  }
  if ($('libNewBtn')) {
    $('libNewBtn').onclick = () => {
      writeReturnToLib = true
      activeScriptFolder = currentLibFolder || ''
      if ($('scriptFolder')) $('scriptFolder').value = activeScriptFolder
      startNewScript(true)
    }
  }
  if (area) {
    area.addEventListener('paste', e => {
      const txt = e.clipboardData?.getData('text/plain')
      if (!txt) return
      const cleaned = cleanPastedText(txt)
      if (cleaned === txt) return
      e.preventDefault()
      const startIdx = area.selectionStart ?? area.value.length
      const endIdx = area.selectionEnd ?? startIdx
      area.setRangeText(cleaned, startIdx, endIdx, 'end')
      updateEditorStats()
    })
  }
  bindDropZone($('editor'), false)
  bindDropZone(stage, true)
}

function setupReader() {
  initAudioSettings()
  initCalibrationUI()
  initScriptLibrary()
  initKeybindUI()
  loadAliasesFromServer()
  applyTheme(currentTheme)
  applyWidth(currentWidth)
  setTargetDuration(targetMin)
  if ($('targetDuration')) $('targetDuration').oninput = e => setTargetDuration(Number(e.target.value))
  applyEyeline(eyelinePct)
  applyOpacity(overlayOpacity, false)
  applyCamLayout(camLayout, true)
  if ($('pinBtn')) {
    $('pinBtn').setAttribute('aria-pressed', String(isOnTop))
    $('pinBtn').onclick = () => applyOnTop(!isOnTop)
  }
  updatePinTooltip()
  if ($('eyelineSlider')) $('eyelineSlider').oninput = e => applyEyeline(Number(e.target.value))
  if ($('opacitySlider')) $('opacitySlider').oninput = e => applyOpacity(Number(e.target.value))
  if ($('recCountdown')) {
    $('recCountdown').checked = recCountdownEnabled
    $('recCountdown').onchange = e => {
      recCountdownEnabled = !!e.target.checked
      safeSetStorage('paceRecCountdown', String(recCountdownEnabled))
    }
  }
  applyReadAll(readAllMode, true)
  setWpm(wpm)
  for (const btn of document.querySelectorAll('[data-theme-choice]')) {
    btn.onclick = () => applyTheme(btn.dataset.themeChoice)
  }
  for (const btn of document.querySelectorAll('[data-width]')) {
    btn.onclick = () => applyWidth(btn.dataset.width)
  }
  for (const btn of document.querySelectorAll('button[data-cam-layout]')) {
    btn.onclick = () => applyCamLayout(btn.dataset.camLayout)
  }
  if ($('readAll')) $('readAll').onclick = () => applyReadAll(!readAllMode)
  if ($('autoBtn')) $('autoBtn').onclick = toggleAutoScroll
  if ($('wpmSlider')) $('wpmSlider').oninput = e => setWpm(Number(e.target.value))
  if (area) area.addEventListener('input', updateEditorStats)
  $('start').onclick = start
  $('stop').onclick = stop
  window.addEventListener('pagehide', () => {
    stop()
    stopCalibrationAudio()
    stopCamera(true, true)
    revokeTakeUrl()
    cast?.close()
  })
  $('help').onclick = () => {
    populateMicDevices()
    keybindCaptureAction = ''
    modelPendingRemoveId = ''
    renderKeybindList()
    renderShortcutsGrid()
    loadModels()
    $('guide').showModal()
    publish()
  }
  $('close').onclick = () => { keybindCaptureAction = ''; $('guide').close(); publish() }
  $('guide').oncancel = e => {
    if (keybindCaptureAction) {
      e.preventDefault()
      keybindCaptureAction = ''
      renderKeybindList()
    }
  }
  $('guide').onclose = () => { keybindCaptureAction = ''; publish() }
  let guideBackdropDown = false
  $('guide').addEventListener('pointerdown', e => {
    if (e.target !== $('guide')) { guideBackdropDown = false; return }
    const r = $('guide').getBoundingClientRect()
    guideBackdropDown = e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom
  })
  $('guide').addEventListener('click', e => {
    if (!guideBackdropDown || e.target !== $('guide')) return
    guideBackdropDown = false
    keybindCaptureAction = ''
    $('guide').close()
    publish()
  })
  $('edit').onclick = () => {
    area.value = script
    if ($('scriptTitle')) $('scriptTitle').value = activeScriptTitle
    loadLibrary()
    switchEditorTab('write')
    updateEditorStats()
    $('editor').showModal()
    area.select()
    publish()
  }
  $('cancel').onclick = () => { $('editor').close(); publish() }
  $('editor').onclose = () => publish()
  $('clear').onclick = () => { area.value = ''; area.focus(); updateEditorStats() }
  $('save').onclick = () => {
    const cleaned = cleanPastedText(area.value).trim() || demo
    useScript(cleaned, {
      id: activeScriptId,
      title: ($('scriptTitle')?.value || '').trim(),
      folder: ($('scriptFolder')?.value || '').trim(),
    })
    $('editor').close()
    publish()
  }
  $('reset').onclick = () => command('restart')
  if ($('mirror')) {
    $('mirror').onclick = () => {
      toggleOrientation('mirror')
      note(isMirrored ? 'Mirrored horizontally' : 'Normal orientation')
    }
  }
  if ($('vertical')) {
    $('vertical').onclick = () => {
      toggleOrientation('vertical')
      note(isVertical ? 'Flipped vertically' : 'Normal orientation')
    }
  }

  if ($('camBtn')) $('camBtn').onclick = toggleCamera
  if ($('camClose')) $('camClose').onclick = () => stopCamera()
  if ($('camRecordBtn')) $('camRecordBtn').onclick = startRecording
  if ($('countdownCancel')) $('countdownCancel').onclick = () => cancelCountdown()
  if ($('countdownOverlay')) {
    $('countdownOverlay').onclick = e => {
      if (e.target === $('countdownOverlay')) cancelCountdown()
    }
  }
  if ($('takeReview')) {
    $('takeReview').onclose = () => { revokeTakeUrl(); publish() }
  }
  if ($('takeDiscard')) $('takeDiscard').onclick = () => { $('takeReview').close(); note('Take discarded') }
  if ($('takeDownload')) $('takeDownload').onclick = downloadTake
  if ($('takeAgain')) {
    $('takeAgain').onclick = () => {
      $('takeReview').close()
      if (camStream) startRecording()
      else note('Turn on camera to record again')
    }
  }
  initPipDrag()
  if ($('workspace') && typeof ResizeObserver === 'function') {
    new ResizeObserver(() => {
      if (camLayout === 'pip' && !$('camPane')?.hidden) {
        const pane = $('camPane')
        const curX = parseFloat(pane.style.left)
        const curY = parseFloat(pane.style.top)
        if (Number.isFinite(curX) && Number.isFinite(curY)) {
          const clamped = clampPipPosition(curX, curY)
          pane.style.left = clamped.x + 'px'
          pane.style.top = clamped.y + 'px'
        } else {
          positionPipPane()
        }
      }
    }).observe($('workspace'))
  }
  if ($('camFlip')) {
    $('camFlip').setAttribute('aria-pressed', String(camSelfie))
    $('camFlip').onclick = () => {
      camSelfie = !camSelfie
      safeSetStorage('paceCamSelfie', String(camSelfie))
      $('camVideo')?.classList.toggle('selfie', camSelfie)
      $('camFlip').setAttribute('aria-pressed', String(camSelfie))
    }
  }
  if ($('camSelect')) {
    $('camSelect').onchange = e => {
      const id = e.target.value
      safeSetStorage('paceCamId', id)
      if (camStream) startCamera(id)
    }
  }
  navigator.mediaDevices?.addEventListener?.('devicechange', () => { if (camStream) populateCamDevices() })
  updateOrientation()

  for (const [id, delta] of [['larger', 4], ['smaller', -4]]) {
    $(id).onclick = () => adjustSize(delta)
  }
  $('focus').onclick = () => main.classList.add('focus')

  let pointerY = 0
  stage.onpointerdown = e => { pointerY = e.clientY }
  stage.onpointerup = e => {
    const diff = (pointerY - e.clientY) * (isVertical ? -1 : 1)
    if (!readAllMode && Math.abs(diff) > 25) move(Math.sign(diff) * Math.max(1, Math.round(Math.abs(diff) / (size * 1.36))))
    else if (main.classList.contains('focus')) main.classList.remove('focus')
    else if (e.target.dataset.i !== undefined && Math.abs(diff) <= 10) {
      pos = Number(e.target.dataset.i)
      if (session && !paused) { resetRecognizer(); resetTranscriptState() }
      show()
    }
  }
  let wheel = 0
  stage.onwheel = e => { if (readAllMode) { stopAutoScroll(); return } wheel += e.deltaY; if (Math.abs(wheel) > 65) { move(Math.sign(wheel)); wheel = 0 } }

  window.onkeydown = e => {
    if ($('countdownOverlay') && !$('countdownOverlay').hidden) {
      if (e.key === 'Escape') { e.preventDefault(); cancelCountdown() }
      return
    }
    if (keybindCaptureAction && $('guide').open) {
      if (e.key === 'Escape') {
        e.preventDefault()
        keybindCaptureAction = ''
        renderKeybindList()
        return
      }
      if (e.repeat) return
      const captured = normalizeKeyFromEvent(e)
      if (!captured) return
      e.preventDefault()
      assignKeybind(keybindCaptureAction, captured)
      return
    }
    if ($('editor').open && !$('editorWritePane')?.hidden && (e.metaKey || e.ctrlKey) && e.key === 'Enter') {
      e.preventDefault()
      $('save').click()
      return
    }
    if (document.querySelector('dialog[open]')) return
    if (e.key === 'Escape') {
      main.classList.remove('focus')
      return
    }
    if (e.metaKey || e.ctrlKey || e.altKey) return
    const norm = normalizeKeyFromEvent(e)
    if (!norm) return

    // Check user/default remappable bindings first.
    for (const [action] of KEYBIND_LABELS) {
      const bound = keybinds[action]
      if (!bound || bound !== norm) continue
      const allowRepeat = ['lineUp', 'lineDown', 'wpmUp', 'wpmDown'].includes(action)
      if (e.repeat && !allowRepeat) return
      e.preventDefault()
      executeKeybindAction(action)
      return
    }

    // Built-in generic clicker / foot pedal aliases when not explicitly rebound elsewhere.
    if (norm === 'PageUp') { e.preventDefault(); move(-1); return }
    if (norm === 'PageDown') { e.preventDefault(); move(1); return }
  }

  $('pair').onclick = pair
  $('donePair').onclick = () => { $('pairing').close(); publish() }
  $('pairing').onclose = () => publish()
  $('unpair').onclick = () => { cast?.close(); $('pairing').close() }
  $('tabDisplay').onclick = () => { activePairTab = 'display'; renderPairTab() }
  $('tabRemote').onclick = () => { activePairTab = 'remote'; renderPairTab() }
  $('ipSelect').onchange = () => {
    if (cast?.readyState === 1) {
      cast.send(JSON.stringify({ type: 'set_ip', ip: $('ipSelect').value }))
    }
  }
  $('regenQr').onclick = () => {
    if (cast?.readyState === 1) {
      cast.send(JSON.stringify({ type: 'regenerate', role: activePairTab }))
    }
  }
  $('copyUrl').onclick = async () => {
    const url = $('address').textContent
    if (!url) return
    try {
      await navigator.clipboard.writeText(url)
    } catch {
      const tmp = document.createElement('textarea')
      tmp.value = url
      document.body.append(tmp)
      tmp.select()
      try { document.execCommand('copy') } catch {}
      tmp.remove()
    }
    const prev = $('copyUrl').textContent
    $('copyUrl').textContent = 'Copied!'
    setTimeout(() => { $('copyUrl').textContent = prev }, 1500)
  }

  const stageCursor = $('stageCursor')
  document.addEventListener('pointermove', e => {
    if (!stageCursor) return
    const flipped = isMirrored || isVertical
    if (!flipped || e.pointerType !== 'mouse' || document.querySelector('dialog[open]') || e.target?.closest?.('header, footer')) {
      stageCursor.hidden = true
      return
    }
    stageCursor.style.transform = 'translate(' + (e.clientX - 4) + 'px,' + (e.clientY - 2) + 'px)'
    stageCursor.hidden = false
  })
  document.documentElement.onpointerleave = () => { if (stageCursor) stageCursor.hidden = true }

  if ($('expandEditor')) {
    const applyEditorExpanded = expanded => {
      const on = !!expanded
      $('editor')?.classList.toggle('expanded', on)
      $('expandEditor').setAttribute('aria-pressed', String(on))
      $('expandEditor').title = on ? 'Compact editor' : 'Expand editor'
      $('expandEditor').setAttribute('aria-label', on ? 'Compact editor' : 'Expand editor')
      safeSetStorage('paceEditorExpanded', String(on))
    }
    applyEditorExpanded(safeGetStorage('paceEditorExpanded') === 'true')
    $('expandEditor').onclick = () => {
      applyEditorExpanded(!$('editor')?.classList.contains('expanded'))
    }
  }

  if (channel) {
    channel.onmessage = ({ data }) => {
      if (!data || typeof data !== 'object') return
      const { action, value } = data
      const res = applyControlAction(action, value)
      const result = action === 'ping' || action === 'load' ? '' : (res.ok ? (res.message || '') : (res.error || ''))
      channel.postMessage({
        state: $('status').textContent,
        paused,
        autoOn: autoRaf !== null,
        readAll: readAllMode,
        wpm,
        width: currentWidth,
        result,
        script: action === 'load' ? script : undefined,
      })
    }
  }
}

/* ---------- Local PC Remote (/#remote via BroadcastChannel) ---------- */

function setupRemote() {
  document.title = 'Pace • Remote'
  main.hidden = true
  $('remote').hidden = false
  window.onkeydown = null
  const draft = $('draft')
  draft.value = safeGetStorage('paceScript') || ''
  let last = 0
  function request(action) {
    if (action === 'send' && !draft.value.trim()) {
      $('result').textContent = 'Paste a script first.'
      return
    }
    channel?.postMessage({ action, value: action === 'send' ? draft.value : undefined })
  }
  function connected(on) {
    for (const button of $('remote').querySelectorAll('button')) button.disabled = !on
    if (!on) $('linkState').textContent = 'Waiting for prompter'
  }
  if (channel) {
    channel.onmessage = ({ data }) => {
      if (!data?.state) return
      last = Date.now()
      connected(true)
      $('linkState').textContent = 'Connected · ' + data.state
      $('hold').textContent = data.paused ? 'Resume' : 'Pause'
      $('hold').dataset.action = data.paused ? 'resume' : 'pause'
      $('hold').disabled = data.state === 'Mic off'
      if ($('remoteAuto')) $('remoteAuto').setAttribute('aria-pressed', String(!!data.autoOn))
      if ($('remoteReadAll')) $('remoteReadAll').setAttribute('aria-pressed', String(!!data.readAll))
      if ($('remoteWpmVal') && Number.isFinite(data.wpm)) $('remoteWpmVal').textContent = `${data.wpm} WPM`
      if (data.width) {
        for (const wb of document.querySelectorAll('[data-remote-width]')) {
          wb.setAttribute('aria-pressed', String(wb.dataset.remoteWidth === data.width))
        }
      }
      if (data.script !== undefined) {
        draft.value = data.script
        $('result').textContent = 'Current script loaded'
      }
      if (data.result) $('result').textContent = data.result
    }
  }
  draft.oninput = () => { $('result').textContent = 'Draft · Ctrl+Enter to send' }
  draft.onkeydown = e => {
    if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') { e.preventDefault(); $('send').click() }
  }
  $('load').onclick = () => request('load')
  $('send').onclick = () => request('send')
  for (const button of document.querySelectorAll('[data-action]')) {
    button.onclick = () => request(button.dataset.action)
  }
  connected(false)
  request('ping')
  setInterval(() => {
    if (Date.now() - last > 4000) connected(false)
    request('ping')
  }, 1500)
}

/* ---------- LAN Display (#display:<token>) ---------- */

function parseLanHash() {
  const hash = location.hash.slice(1)
  const sep = hash.indexOf(':')
  if (sep <= 0) return { role: null, token: null }
  const role = hash.slice(0, sep)
  const token = hash.slice(sep + 1)
  if ((role !== 'display' && role !== 'remote') || !token) return { role: null, token: null }
  return { role, token }
}

function applyOrientationBooleans(mirror, vertical) {
  const x = mirror ? -1 : 1
  const y = vertical ? -1 : 1
  const transform = 'scale(' + x + ',' + y + ')'
  stage.style.transform = review.style.transform = transform
}

function lanDisplay(token) {
  document.title = 'Pace • Wireless Display'
  main.classList.add('focus')
  window.onkeydown = stage.onpointerdown = stage.onpointerup = stage.onwheel = null
  setupKeepAwake($('displayAwake'))

  const banner = $('connection')
  function message(text) { banner.textContent = text; banner.hidden = false }
  let socket = null
  let retry = null
  let retryDelay = 1500
  let welcomed = false

  function connect() {
    clearTimeout(retry)
    retry = null
    welcomed = false
    const ws = socket = new WebSocket('ws://' + location.host + '/watch')
    ws.onopen = () => {
      ws.send(JSON.stringify({ token, role: 'display', ua: navigator.userAgent.slice(0, 80) }))
    }
    ws.onmessage = e => {
      if (socket !== ws) return
      let data
      try { data = JSON.parse(e.data) } catch { return }
      if (data.type === 'welcome') {
        welcomed = true
        retryDelay = 1500
        banner.hidden = true
        return
      }
      if (data.type !== 'state') return
      banner.hidden = true
      applyOrientationBooleans(!!data.mirror, !!data.vertical)
      const scaled = Math.max(22, Math.round((data.size || 52) * Math.min(1, innerWidth / 1000)))
      if (data.script !== undefined && (script !== data.script || !nodes.length)) {
        script = data.script
        size = scaled
        render()
      } else if (size !== scaled) {
        size = scaled
        layout()
      }
      pos = Number(data.pos) || 0
      show(!!data.matched)
      stage.classList.toggle('read-all', !!data.readAll)
      if (data.edit) {
        $('question').textContent = data.edit[0]
        $('original').textContent = data.edit[1]
        $('replacement').textContent = data.edit[2]
        $('replacement').hidden = !data.edit[2]
        $('reviewActions').hidden = true
        if (!review.open) review.showModal()
      } else if (review.open) {
        review.close()
      }
    }
    ws.onclose = e => {
      if (socket !== ws) return
      if (review.open) review.close()
      if ([1001, 1008, 4001, 4002].includes(e.code)) {
        clearTimeout(retry)
        retry = null
        copy.replaceChildren()
        return message(e.code === 4002
          ? 'Disconnected by host. Scan the latest Display QR code on the Windows PC.'
          : 'Display link ended. Scan the latest Display QR code on the Windows PC.')
      }
      message(welcomed ? 'Reconnecting to Windows PC…' : 'Connecting to Windows PC…')
      retry = setTimeout(connect, retryDelay)
      retryDelay = Math.min(10000, retryDelay * 2)
    }
  }

  message('Connecting to Windows PC…')
  new ResizeObserver(() => { if (nodes.length) layout() }).observe(stage)
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && socket?.readyState === 3 && retry) connect()
  })
  connect()
}

/* ---------- Mobile LAN Remote (#remote:<token>) ---------- */

function lanRemote(token) {
  document.title = 'Pace • Wireless Remote'
  main.hidden = true
  $('lanRemote').hidden = false
  window.onkeydown = null
  setupKeepAwake($('lanAwake'))

  const banner = $('connection')
  function message(text) { banner.textContent = text; banner.hidden = false }

  let socket = null
  let retry = null
  let retryDelay = 1500
  let reqSeq = 0
  let remoteScript = ''
  let remoteTokens = []
  let hasEdit = false
  let pausedState = false
  const pendingReqs = new Map()

  function setControlsEnabled(on) {
    for (const btn of $('lanRemote').querySelectorAll('[data-lan-action], #lanLoad, #lanSend, #lanConfirm, #lanCancel')) {
      btn.disabled = !on
    }
  }

  function renderPreview(text, tokenPos) {
    const el = $('lanPreview')
    if (!remoteTokens.length) {
      el.textContent = text ? text.slice(0, 120) : 'Empty script'
      $('lanBar').style.width = '0%'
      return
    }
    const idx = Math.max(0, Math.min(remoteTokens.length - 1, Number(tokenPos) || 0))
    const from = Math.max(0, idx - 3)
    const to = Math.min(remoteTokens.length, idx + 14)
    el.replaceChildren()
    if (from > 0) el.append('… ')
    for (let i = from; i < to; i++) {
      if (i > from) el.append(' ')
      if (i === idx) {
        const span = document.createElement('span')
        span.className = 'hl'
        span.textContent = remoteTokens[i]
        el.append(span)
      } else {
        el.append(remoteTokens[i])
      }
    }
    if (to < remoteTokens.length) el.append(' …')
    $('lanBar').style.width = (100 * (idx + 1) / remoteTokens.length) + '%'
  }

  function sendCommand(action, value) {
    if (!socket || socket.readyState !== 1) return
    const requestId = 'r' + (++reqSeq)
    const msg = { type: 'command', requestId, action }
    if (value !== undefined) msg.value = value
    pendingReqs.set(requestId, action)
    if (action === 'send') $('lanResult').textContent = 'Sending…'
    else if (action === 'load') $('lanResult').textContent = 'Loading…'
    socket.send(JSON.stringify(msg))
  }

  function connect() {
    clearTimeout(retry)
    const ws = socket = new WebSocket('ws://' + location.host + '/watch')
    setControlsEnabled(false)
    $('lanLink').textContent = 'Connecting…'
    ws.onopen = () => {
      ws.send(JSON.stringify({ token, role: 'remote', ua: navigator.userAgent.slice(0, 80) }))
    }
    ws.onmessage = e => {
      if (socket !== ws) return
      let data
      try { data = JSON.parse(e.data) } catch { return }
      if (data.type === 'welcome') {
        retryDelay = 1500
        banner.hidden = true
        setControlsEnabled(true)
        $('lanLink').textContent = 'Connected'
        return
      }
      if (data.type === 'state') {
        banner.hidden = true
        if (data.script !== undefined && data.script !== remoteScript) {
          remoteScript = data.script
          remoteTokens = extractSpokenPreviewTokens(remoteScript)
        }
        renderPreview(remoteScript, data.pos)

        const statusEl = $('lanStatus')
        pausedState = !!data.paused
        const label = !data.listening ? 'Mic off' : pausedState ? 'Paused' : 'Listening'
        statusEl.textContent = label
        statusEl.className = 'pill' + (!data.listening ? '' : pausedState ? ' paused' : ' on')

        const holdBtn = $('lanHold')
        holdBtn.textContent = pausedState ? 'Resume' : 'Pause'
        holdBtn.dataset.lanAction = pausedState ? 'resume' : 'pause'
        holdBtn.disabled = !data.listening

        $('lanMicStop').disabled = !data.listening
        $('lanMirror').ariaPressed = String(!!data.mirror)
        $('lanVertical').ariaPressed = String(!!data.vertical)
        if ($('lanAuto')) $('lanAuto').setAttribute('aria-pressed', String(!!data.autoOn))
        if ($('lanReadAll')) $('lanReadAll').setAttribute('aria-pressed', String(!!data.readAll))
        if ($('lanWpmVal') && Number.isFinite(data.wpm)) $('lanWpmVal').textContent = String(data.wpm)
        if (data.width) {
          for (const wb of document.querySelectorAll('[data-lan-width]')) {
            wb.setAttribute('aria-pressed', String(wb.dataset.lanWidth === data.width))
          }
        }

        hasEdit = !!data.edit
        $('lanReview').hidden = !hasEdit
        if (hasEdit) {
          $('lanReviewQuestion').textContent = data.edit[0]
          $('lanReviewOrig').textContent = data.edit[1]
          $('lanReviewRepl').textContent = data.edit[2] || ''
          $('lanReviewRepl').hidden = !data.edit[2]
          $('lanConfirm').textContent = data.edit[2] ? 'Replace' : 'Remove'
        }
        return
      }
      if (data.type === 'ack') {
        const action = pendingReqs.get(data.requestId)
        pendingReqs.delete(data.requestId)
        if (!data.ok) {
          const err = data.error || 'Command failed'
          $('lanResult').textContent = err
          note(err)
          return
        }
        if (action === 'load' && data.script !== undefined) {
          $('lanDraft').value = data.script
          $('lanResult').textContent = 'Current script loaded'
        } else if (action === 'send') {
          $('lanResult').textContent = 'Script sent to prompter'
          note('Script sent')
        }
      }
    }
    ws.onclose = e => {
      if (socket !== ws) return
      setControlsEnabled(false)
      $('lanLink').textContent = 'Disconnected'
      pendingReqs.clear()
      if ([1001, 1008, 4001, 4002].includes(e.code)) {
        return message(e.code === 4002
          ? 'Disconnected by host. Scan the latest Remote QR code on the Windows PC.'
          : 'Remote link ended. Scan the latest Remote QR code on the Windows PC.')
      }
      message('Reconnecting to Windows PC…')
      retry = setTimeout(connect, retryDelay)
      retryDelay = Math.min(10000, retryDelay * 2)
    }
  }

  for (const btn of $('lanRemote').querySelectorAll('[data-lan-action]')) {
    btn.onclick = () => sendCommand(btn.dataset.lanAction)
  }
  $('lanConfirm').onclick = () => sendCommand('confirm')
  $('lanCancel').onclick = () => sendCommand('cancel')
  $('lanLoad').onclick = () => sendCommand('load')
  $('lanSend').onclick = () => {
    const val = $('lanDraft').value.trim()
    if (!val) { $('lanResult').textContent = 'Paste a script first.'; return }
    sendCommand('send', val)
  }

  message('Connecting to Windows PC…')
  connect()
}

/* ---------- Boot ---------- */

if (CONFIG.mode === 'lan') {
  applyTheme(currentTheme)
  const { role, token } = parseLanHash()
  if (role === 'display' && token) lanDisplay(token)
  else if (role === 'remote' && token) lanRemote(token)
  else {
    $('connection').textContent = 'Scan a Display or Remote QR code in Pace on your Windows PC.'
    $('connection').hidden = false
  }
} else if (location.hash === '#remote') {
  applyTheme(currentTheme)
  setupRemote()
} else {
  render()
  new ResizeObserver(layout).observe(stage)
  setupReader()
  window.addEventListener('pywebviewready', () => {
    applyTheme(currentTheme)
    syncDesktopWindowState()
  })
}
