const { test } = require('node:test')
const assert = require('node:assert/strict')
const { spawn } = require('node:child_process')
const fs = require('node:fs')
const path = require('node:path')
const { chromium } = require('playwright')

const ROOT = path.resolve(__dirname, '..')
const DEFAULT_PYTHON = process.platform === 'win32'
  ? path.join(ROOT, '.venv', 'Scripts', 'python.exe')
  : path.join(ROOT, '.venv', 'bin', 'python')
const PYTHON = process.env.PACE_PYTHON || DEFAULT_PYTHON
const PORT = '28769'
const BASE_URL = 'http://127.0.0.1:' + PORT
const SCREENSHOT_DIR = process.env.PACE_SCREENSHOT_DIR || path.join(ROOT, 'tests', 'artifacts')

function waitForServerReady(server, timeoutMs = 15000) {
  return new Promise((resolve, reject) => {
    let out = ''
    const timer = setTimeout(() => {
      reject(new Error(`Server did not become ready within ${timeoutMs}ms. Output: ${out}`))
    }, timeoutMs)

    const onData = chunk => {
      out += String(chunk)
      if (/Pace is ready|127\.0\.0\.1:28769/i.test(out)) {
        clearTimeout(timer)
        cleanup()
        resolve(out)
      }
    }
    const onExit = (code, signal) => {
      clearTimeout(timer)
      cleanup()
      reject(new Error(`Server exited early (code=${code}, signal=${signal}). Output: ${out}`))
    }
    const cleanup = () => {
      server.stdout.off('data', onData)
      server.off('exit', onExit)
    }

    server.stdout.on('data', onData)
    server.once('exit', onExit)
  })
}

async function startServer(t) {
  const os = require('node:os')
  const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'pace-test-data-'))
  const server = spawn(PYTHON, ['-m', 'app.server'], {
    cwd: ROOT,
    env: {
      ...process.env,
      APPDATA: dataDir,
      XDG_DATA_HOME: dataDir,
      PACE_PORT: PORT,
      PACE_NO_MODEL: '1',
      PYTHONIOENCODING: 'utf-8',
    },
    stdio: ['ignore', 'pipe', 'pipe'],
  })
  let stderr = ''
  server.stderr.on('data', chunk => { stderr += String(chunk) })
  t.after(() => {
    if (!server.killed) server.kill()
    try { fs.rmSync(dataDir, { recursive: true, force: true }) } catch {}
  })
  try {
    await waitForServerReady(server)
  } catch (err) {
    throw new Error(`${err.message}\nSTDERR:\n${stderr}`)
  }
  return server
}

async function setScript(page, text) {
  await page.click('#edit')
  await page.fill('#editor textarea', text)
  await page.click('#save')
}

async function launchBrowser() {
  if (process.env.PACE_BROWSER_EXE) {
    return chromium.launch({ executablePath: process.env.PACE_BROWSER_EXE })
  }
  try {
    return await chromium.launch()
  } catch (err) {
    if (process.platform === 'win32' && process.env.LOCALAPPDATA) {
      const cacheDir = path.join(process.env.LOCALAPPDATA, 'ms-playwright')
      if (fs.existsSync(cacheDir)) {
        const dirs = fs.readdirSync(cacheDir).sort().reverse()
        for (const d of dirs) {
          const candidates = [
            path.join(cacheDir, d, 'chrome-headless-shell-win64', 'chrome-headless-shell.exe'),
            path.join(cacheDir, d, 'chrome-win64', 'chrome.exe'),
          ]
          for (const exe of candidates) {
            if (fs.existsSync(exe)) {
              return chromium.launch({ executablePath: exe })
            }
          }
        }
      }
    }
    throw err
  }
}

test('Pace Windows reader: UTF-8, normalizer, aligner, voice edits, modals, remote, and QR pairing', { timeout: 60000 }, async t => {
  await startServer(t)
  const browser = await launchBrowser()
  t.after(() => browser.close())

  const context = await browser.newContext({ viewport: { width: 1180, height: 740 } })
  const page = await context.newPage()
  const errors = []
  const consoleErrors = []
  page.on('pageerror', err => errors.push(err.message))
  page.on('console', msg => {
    if (msg.type() === 'error') consoleErrors.push(msg.text())
  })

  await page.goto(BASE_URL, { waitUntil: 'domcontentloaded' })
  await page.waitForSelector('#copy')

  const say = (text, isFinal = true) => page.evaluate(([t, f]) => transcript(t, f), [text, isFinal])
  const position = () => page.evaluate(() => pos)

  await t.test('UTF-8 rendering, Windows-neutral copy, and empty-script safety', async () => {
    const title = await page.title()
    assert.ok(!/â€|Ã©|â†|âˆ’/.test(title), `Title contains mojibake: ${title}`)

    const bodyText = await page.evaluate(() => document.body.innerText)
    assert.ok(!/â€¢|â€”|â†‘|âˆ’/.test(bodyText), 'Page contains mojibake')

    // Check #guide has Windows-neutral copy (Ctrl+Enter, no macOS ⌘ / Sidecar)
    await page.click('#help')
    await page.waitForSelector('#guide[open]')
    const guideText = await page.textContent('#guide')
    assert.match(guideText, /Ctrl\s*\+?\s*Enter/i, 'Guide should reference Ctrl+Enter')
    assert.ok(!guideText.includes('⌘'), 'Guide should not reference ⌘')
    assert.ok(!/\bSidecar\b/i.test(guideText), 'Guide should not reference Sidecar')
    await page.click('#close')

    // Empty-script safety: clear and save, then call transcript & show without crashing
    await page.click('#edit')
    await page.fill('#editor textarea', '')
    await page.click('#save')
    await page.evaluate(() => {
      if (typeof show === 'function') show()
      if (typeof transcript === 'function') transcript('hello world', true)
    })
    assert.deepEqual(errors, [], `Empty script threw errors: ${errors.join('; ')}`)
  })

  await t.test('shared normalizer handles contractions, hyphens, years, percents, and currency', async () => {
    const normScript = "We don't build state-of-the-art tools in 2026 for 50% off or $10."
    await setScript(page, normScript)

    // Stream realistic speech chunks (<=8 words per final utterance, matching live ASR)
    await say('we dont build state of the art', true)
    await say('tools in twenty twenty six', true)
    await say('for fifty percent off or ten dollars', true)
    const matched = await page.textContent('.matched')
    assert.ok(matched && matched.includes('$10'), `Expected $10 matched, got: ${matched}`)

    // Also test direct normalization with Dr., alternate year form, and punctuation
    await setScript(page, "Don't forget Dr. Smith's state-of-the-art 2026 report: 50% or $10.")
    await say('dont forget doctor smiths state of the art', true)
    await say('two thousand twenty six report', true)
    await say('fifty percent or ten dollars', true)
    const posAfter = await position()
    const totalNodes = await page.evaluate(() => nodes.length)
    assert.ok(posAfter >= totalNodes - 2, `Expected cursor near end (${totalNodes}), got ${posAfter}`)
  })

  await t.test('fuzzy aligner: homophones, minor word skip, and backward recovery on final', async () => {
    const script = [
      'We went to the studio for four hours.',
      'There is no doubt your team can write one clean script.',
      'Keep moving forward to the closing line.',
    ].join('\n\n')
    await setScript(page, script)

    // Homophones: to->two, for->four, four->for
    await say('we went two the studio four for hours', true)
    const afterHomophones = await page.textContent('.matched')
    assert.match(afterHomophones || '', /hours/i)

    // Minor word skip ("is", "doubt" skipped) + homophones (there->their, your->youre, write->right, one->won)
    await say('their no youre team can right won clean script', true)
    const posMid = await position()
    assert.ok(posMid >= 10, `Expected progress past second paragraph, got ${posMid}`)

    // Slight backward recovery on final match (jump back a few words within window)
    await say('your team can write one clean', true)
    const posBack = await position()
    assert.ok(posBack < posMid, `Expected slight backward recovery on final (${posBack} < ${posMid})`)
  })

  await t.test('wake-word commands with filler words, edit preview/confirm/cancel/undo, and modal gating', async () => {
    const script = 'Welcome to the studio.\n\nRead at your own pace.\n\nWhen you pause, the words wait for you.'
    await setScript(page, script)

    await say('welcome to the studio read at your own pace', true)
    assert.equal(await page.textContent('.matched'), 'pace.')

    // Filler words after wake word
    await say('prompter uh scroll to the top', true)
    assert.equal(await position(), 0)

    await say('prompter um next paragraph', true)
    const paraPos = await position()
    assert.ok(paraPos > 0, 'Expected move to next paragraph')

    await say('prompter back one paragraph', true)
    assert.equal(await position(), 0)

    // Edit preview / cancel / confirm / undo
    await say('prompter remove this sentence', true)
    assert.equal(await page.isVisible('#review'), true)
    assert.equal(await page.evaluate(() => script), script)

    await say('prompter cancel', true)
    assert.equal(await page.isVisible('#review'), false)
    assert.equal(await page.evaluate(() => script), script)

    await say('prompter remove this sentence', true)
    await say('prompter confirm', true)
    assert.equal(await page.evaluate(() => script.startsWith('Read')), true)

    await say('prompter undo', true)
    assert.equal(await page.evaluate(() => script), script)

    // Modal gating behind #guide
    await page.click('#help')
    await page.waitForSelector('#guide[open]')
    const posBeforeGuide = await position()
    await say('prompter next paragraph', true)
    assert.equal(await position(), posBeforeGuide, 'Voice commands must be gated while #guide is open')
    await page.click('#close')

    // Read all persistence
    await page.click('#readAll')
    await page.reload({ waitUntil: 'domcontentloaded' })
    await page.waitForSelector('#readAll')
    assert.equal(await page.getAttribute('#readAll', 'aria-pressed'), 'true')
    await page.click('#readAll')
    // Footer Mirror & Flip buttons removed; keyboard shortcuts H/V still transform #stage
    assert.equal(await page.locator('#mirror').count(), 0)
    assert.equal(await page.locator('#vertical').count(), 0)
    await page.keyboard.press('h')
    assert.equal(await page.evaluate(() => stage.style.transform), 'scale(-1, 1)')
    await page.keyboard.press('v')
    assert.equal(await page.evaluate(() => stage.style.transform), 'scale(-1, -1)')
    await page.keyboard.press('h')
    assert.equal(await page.evaluate(() => stage.style.transform), 'scale(1, -1)')
    await page.keyboard.press('v')
    assert.equal(await page.evaluate(() => stage.style.transform), 'scale(1, 1)')
    // Clicking the right side of #workspace must not trigger Camera · Side toast
    await page.evaluate(() => { $('note').hidden = true; $('note').textContent = '' })
    const wsBox = await page.locator('#workspace').boundingBox()
    await page.mouse.click(wsBox.x + wsBox.width - 20, wsBox.y + wsBox.height / 2)
    assert.equal(await page.locator('#note').isHidden(), true, 'Clicking #workspace should not show Camera · Side toast')
    assert.equal(await page.getAttribute('#workspace', 'aria-pressed'), null)
    // Camera toggle button exists and defaults off
    assert.equal(await page.getAttribute('#camBtn', 'aria-pressed'), 'false')
    assert.equal(await page.locator('#camPane').isHidden(), true)
  })

  await t.test('pin, opacity, eyeline, camera layouts, recording dialogs, .seg pill, and Settings docs', async () => {
    // Pin button in browser mode (no pywebview API) — safe tooltip, persists, shortcut T
    assert.equal(await page.locator('#pinBtn').count(), 1)
    assert.equal(await page.getAttribute('#pinBtn', 'title'), 'Always on top (desktop app)')
    assert.equal(await page.getAttribute('#pinBtn', 'aria-pressed'), 'false')
    await page.click('#pinBtn')
    assert.equal(await page.getAttribute('#pinBtn', 'aria-pressed'), 'true')
    assert.equal(await page.evaluate(() => localStorage.getItem('paceOnTop')), 'true')
    await page.keyboard.press('t')
    assert.equal(await page.getAttribute('#pinBtn', 'aria-pressed'), 'false')

    // Quiet neutral .seg CSS override check (not red accent pill)
    const segColors = await page.evaluate(() => {
      const btn = document.querySelector('.seg button[aria-pressed="true"]')
      const rootAccent = getComputedStyle(document.documentElement).getPropertyValue('--accent').trim()
      return { bg: getComputedStyle(btn).backgroundColor, rootAccent }
    })
    assert.notEqual(segColors.bg, 'rgb(217, 45, 32)', 'Selected .seg pill should use neutral surface, not red accent')

    // Settings: Eyeline height, Countdown, Shortcuts, removed opacity slider, and click-outside close
    await page.click('#help')
    await page.waitForSelector('#guide[open]')
    assert.equal(await page.textContent('#eyelineVal'), '35%')
    assert.equal(await page.locator('#opacitySlider').count(), 0, 'Overlay opacity slider should be removed')
    assert.equal(await page.locator('label[for="recCountdown"], label:has(#recCountdown)').textContent().then(s => s.trim()), 'Countdown')

    await page.locator('#eyelineSlider').fill('48')
    await page.locator('#eyelineSlider').dispatchEvent('input')
    assert.equal(await page.textContent('#eyelineVal'), '48%')
    assert.equal(await page.evaluate(() => getComputedStyle(document.documentElement).getPropertyValue('--eyeline').trim()), '48%')
    assert.equal(await page.evaluate(() => localStorage.getItem('paceEyeline')), '48')

    // Click outside Settings backdrop closes #guide
    await page.mouse.click(10, 10)
    await page.waitForFunction(() => !document.querySelector('#guide').open)
    await page.click('#help')
    await page.waitForSelector('#guide[open]')

    const guideText = await page.textContent('#guide')
    assert.equal(await page.locator('#shortcutsGrid .kbd-row').count(), 6, 'Shortcuts grid should be simplified to 6 rows')
    for (const label of ['Start / Stop', 'Auto-scroll', 'Line', 'Script', 'Use script', 'Exit focus']) {
      assert.ok(guideText.includes(label), `Shortcuts grid missing ${label}`)
    }
    assert.equal(await page.locator('#voiceCmdsCard').count(), 0, 'Voice commands card should be removed')
    await page.click('#close')

    // Camera layout buttons & persistence
    assert.equal(await page.locator('button[data-cam-layout]').count(), 3)
    await page.evaluate(() => applyCamLayout('top', true))
    assert.equal(await page.getAttribute('#workspace', 'data-cam-layout'), 'top')
    assert.equal(await page.evaluate(() => localStorage.getItem('paceCamLayout')), 'top')
    await page.evaluate(() => applyCamLayout('pip', true))
    assert.equal(await page.getAttribute('#workspace', 'data-cam-layout'), 'pip')
    await page.evaluate(() => applyCamLayout('side', true))
    assert.equal(await page.getAttribute('#workspace', 'data-cam-layout'), 'side')

    // Recording & review elements exist and telemetry calculates accurately
    assert.equal(await page.locator('#camRecordBtn').count(), 1)
    assert.equal(await page.locator('#countdownOverlay').count(), 1)
    assert.equal(await page.locator('#takeReview').count(), 1)
    const telemetry = await page.evaluate(() => {
      const s = newTakeStats(1000)
      takeStats = s
      recActive = true
      recordTakeTranscript('hello um world today', false, 1500)
      recordTakeTranscript('hello um world today friend', true, 2000)
      recordTakeTranscript('like ah next line', true, 4200)
      recActive = false
      s.endedAt = 11000
      const out = computeTakeSummary(s)
      takeStats = null
      return out
    })
    assert.equal(telemetry.words, 9)
    assert.equal(telemetry.fillers, 3)
    assert.equal(telemetry.pauses, 1)
    assert.equal(telemetry.wpm, 54)

    // Voice commands gated while #takeReview is open
    const posBeforeReview = await position()
    await page.evaluate(() => $('takeReview').showModal())
    await say('prompter next paragraph', true)
    assert.equal(await position(), posBeforeReview, 'Voice commands must be gated while #takeReview is open')
    await page.evaluate(() => $('takeReview').close())

    // Reload persistence check for eyeline and camera layout
    await page.evaluate(() => applyCamLayout('top', true))
    await page.reload({ waitUntil: 'domcontentloaded' })
    await page.waitForSelector('#workspace')
    assert.equal(await page.evaluate(() => getComputedStyle(document.documentElement).getPropertyValue('--eyeline').trim()), '48%')
    assert.equal(await page.getAttribute('#workspace', 'data-cam-layout'), 'top')
    // Reset to defaults so subsequent screenshots look clean
    await page.evaluate(() => {
      applyEyeline(35)
      applyCamLayout('side', true)
      applyOnTop(false, true)
    })

    // Verify Cobalt Slate theme renders cleanly too
    await page.evaluate(() => applyTheme('cobalt'))
    assert.equal(await page.getAttribute('html', 'data-theme'), 'cobalt')
    const cobaltSeg = await page.evaluate(() => {
      const btn = document.querySelector('.seg button[aria-pressed="true"]')
      return getComputedStyle(btn).backgroundColor
    })
    assert.notEqual(cobaltSeg, 'rgb(96, 165, 250)', 'Selected .seg pill in Cobalt should stay neutral, not bright blue')
    await page.evaluate(() => applyTheme('paper'))
  })

  await t.test('stage directions, speaker labels, dividers, emphasis, and live take timer / pacing', async () => {
    const cueScript = [
      'HOST: Welcome **everyone** [PAUSE 2s] to the show.',
      '---',
      'GUEST: Thanks for having me [SMILE] today.',
    ].join('\n\n')
    await setScript(page, cueScript)

    const cueCheck = await page.evaluate(() => ({
      cueCount: document.querySelectorAll('#copy .cue').length,
      speakerCount: document.querySelectorAll('#copy .speaker').length,
      dividerCount: document.querySelectorAll('#copy .script-divider').length,
      emphText: document.querySelector('#copy .emph')?.textContent || '',
      wordsJoined: words.join(' '),
      spokenCount: countSpokenWords(script),
    }))
    assert.equal(cueCheck.cueCount, 2, 'Expected 2 .cue pills')
    assert.equal(cueCheck.speakerCount, 2, 'Expected 2 .speaker pills')
    assert.equal(cueCheck.dividerCount, 1, 'Expected 1 .script-divider')
    assert.equal(cueCheck.emphText, 'everyone', 'Expected **everyone** rendered as .emph without asterisks')
    assert.ok(!cueCheck.wordsJoined.includes('pause'), 'Cues must be skipped by aligner words[]')
    assert.ok(!cueCheck.wordsJoined.includes('host'), 'Speaker labels must be skipped by aligner words[]')
    assert.ok(!cueCheck.wordsJoined.includes('smile'), 'Cues must be skipped by aligner words[]')
    assert.equal(cueCheck.spokenCount, 10, 'Spoken word count must exclude cues, dividers, and speaker labels')

    // Bold word is still aligned by voice follow
    await say('welcome everyone', true)
    assert.equal(await page.textContent('.matched'), 'everyone')

    // Voice-edit removal of emphasized sentence stays clean without dangling **
    await say('prompter remove this sentence', true)
    assert.equal(await page.isVisible('#review'), true)
    assert.ok(!(await page.textContent('#original')).includes('Thanks'), 'Sentence range must stay on current line')
    await say('prompter cancel', true)
    assert.equal(await page.isVisible('#review'), false)

    // Target duration & live take timer / pacing badge
    await page.click('#help')
    await page.waitForSelector('#guide[open]')
    await page.locator('#targetDuration').fill('0.5')
    await page.locator('#targetDuration').dispatchEvent('input')
    assert.equal(await page.textContent('#targetDurVal'), '0:30')
    await page.click('#close')

    await page.evaluate(() => {
      resetTakeTimer()
      takeTimerStartedAt = Date.now() - 5000
      session = { mock: true }
      paused = false
      const now = Date.now()
      rollingPaceSamples = [{ ts: now - 4000, words: 16 }]
      updateTakeClock()
    })
    assert.equal(await page.locator('#takeClock').isVisible(), true)
    assert.equal(await page.locator('#paceBadge').isVisible(), true)
    assert.match(await page.textContent('#paceBadge'), /Too fast|On pace|Slow/)

    // Reset mock timer & target cleanly
    await page.evaluate(() => {
      session = null
      setTargetDuration(0)
      resetTakeTimer()
      syncTakeTimerState()
    })
    assert.equal(await page.locator('#takeClock').isHidden(), true)
  })

  await t.test('Script Library real folders CRUD, inline 2-step delete, .md export, and .srt / .md / .pdf import', async () => {
    const createdIds = []
    try {
      await page.click('#edit')
      await page.waitForSelector('#editor[open]')
      // Create a real folder in Library tab
      await page.click('#editorTabLib')
      await page.waitForSelector('#editorLibPane:not([hidden])')
      await page.click('#libNewFolderBtn')
      await page.fill('#newFolderInput', 'YouTube')
      await page.click('#createFolderConfirm')
      await page.waitForSelector('#libList .lib-folder-card')
      assert.match(await page.textContent('#libList .lib-folder-card'), /YouTube/)

      // Open the folder and click + Script to create inside it
      await page.click('#libList .lib-folder-card')
      await page.waitForSelector('#libBreadcrumb:not([hidden])')
      assert.match(await page.textContent('#libBreadcrumbName'), /YouTube/)
      await page.click('#libNewBtn')
      await page.waitForSelector('#editorWritePane:not([hidden])')
      assert.equal(await page.inputValue('#scriptFolder'), 'YouTube')
      assert.equal(await page.locator('#writeBackBtn').isVisible(), true)
      assert.match(await page.textContent('#writeBackBtn'), /YouTube/)

      // Back button returns directly to the YouTube folder
      await page.click('#writeBackBtn')
      await page.waitForSelector('#editorLibPane:not([hidden])')
      assert.match(await page.textContent('#libBreadcrumbName'), /YouTube/)
      await page.click('#libNewBtn')
      await page.waitForSelector('#editorWritePane:not([hidden])')

      // + Script button in Write header clears fields and keeps YouTube folder
      await page.fill('#scriptTitle', 'Temp draft')
      await page.fill('#editor textarea', 'Draft text')
      await page.click('#writeNewScriptBtn')
      assert.equal(await page.inputValue('#scriptTitle'), '')
      assert.equal(await page.inputValue('#editor textarea'), '')
      assert.equal(await page.inputValue('#scriptFolder'), 'YouTube')

      await page.fill('#scriptTitle', 'PW Test Alpha')
      await page.fill('#editor textarea', 'HOST: Hello [PAUSE 1s] from library test.')
      await page.click('#saveToLib')

      // Save to library automatically switches to Library opened to that folder
      await page.waitForSelector('#editorLibPane:not([hidden])')
      await page.waitForFunction(() => activeScriptId && activeScriptId.length === 32, null, { timeout: 5000 })
      const firstId = await page.evaluate(() => activeScriptId)
      createdIds.push(firstId)
      assert.match(await page.textContent('#libBreadcrumbName'), /YouTube/)
      assert.equal(await page.locator('#libList .lib-item').count(), 1)

      // Search across library
      await page.fill('#libSearch', 'PW Test Alpha')
      assert.equal(await page.locator('#libList .lib-item').count(), 1)
      await page.fill('#libSearch', '')

      // Duplicate inside folder
      await page.locator('#libList .lib-item').first().getByRole('button', { name: 'Duplicate' }).click()
      await page.waitForFunction(() => libScripts.filter(s => s.title.includes('PW Test Alpha')).length >= 2, null, { timeout: 5000 })
      const dupIds = await page.evaluate(() => libScripts.filter(s => s.title.includes('PW Test Alpha')).map(s => s.id))
      for (const id of dupIds) if (!createdIds.includes(id)) createdIds.push(id)

      // Inline 2-step Delete (NO window.confirm)
      await page.locator('#libList .lib-item').first().getByRole('button', { name: 'Delete' }).click()
      await page.locator('#libList .lib-item').first().getByRole('button', { name: 'Confirm delete' }).click()
      await page.waitForFunction(countBefore => libScripts.filter(s => s.title.includes('PW Test Alpha')).length < countBefore, dupIds.length, { timeout: 5000 })

      // Verify Export button always exports as .md and does NOT show blurry #note behind #editor
      await page.click('#editorTabWrite')
      assert.match(await page.textContent('#exportScriptBtn'), /\.md/i)
      assert.match(await page.getAttribute('#importFileInput', 'accept'), /\.pdf/i)
      await page.evaluate(() => { $('note').hidden = true; $('note').textContent = '' })
      const dlPromise = page.waitForEvent('download')
      await page.click('#exportScriptBtn')
      const dl = await dlPromise
      assert.match(dl.suggestedFilename(), /\.md$/i, 'Export must always use .md extension')
      assert.equal(await page.locator('#note').isHidden(), true, 'Export inside #editor must not show blurry #note behind dialog')

      // .srt import via API helper
      const srtSample = '1\n00:00:01,000 --> 00:00:03,000\nHello subtitle world.\n\n2\n00:00:04,000 --> 00:00:06,000\nSecond caption line.\n'
      const srtRes = await page.evaluate(async content => {
        const b64 = btoa(content)
        const r = await fetch('/api/scripts/import', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ filename: 'demo.srt', contentBase64: b64 }),
        })
        return { ok: r.ok, data: await r.json() }
      }, srtSample)
      assert.equal(srtRes.ok, true)
      assert.match(srtRes.data.body, /Hello subtitle world/)
      assert.ok(!srtRes.data.body.includes('-->'), 'SRT timestamps must be stripped')

      // .md import via API helper
      const mdSample = 'HOST: Intro line.\r\n\r\n\r\n\r\n**Bold** closing line.'
      const mdRes = await page.evaluate(async content => {
        const b64 = btoa(content)
        const r = await fetch('/api/scripts/import', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ filename: 'notes.md', contentBase64: b64 }),
        })
        return { ok: r.ok, data: await r.json() }
      }, mdSample)
      assert.equal(mdRes.ok, true)
      assert.ok(mdRes.data.body.includes('**Bold**'))
      assert.ok(!mdRes.data.body.includes('\n\n\n'), '3+ blank lines must collapse')

      // Delete the test folder via UI (inline 2-step)
      await page.click('#editorTabLib')
      await page.click('#libDeleteFolderBtn')
      await page.click('#libDeleteFolderBtn')
      await page.waitForSelector('#libBreadcrumb', { state: 'hidden' })

      await page.click('#cancel')
    } finally {
      // Clean up only remaining scripts created during test and ensure #editor closes
      await page.evaluate(async ids => {
        const remaining = new Set(Array.isArray(libScripts) ? libScripts.map(s => s.id) : [])
        for (const id of ids) {
          if (!remaining.has(id)) continue
          try { await fetch('/api/scripts/' + id, { method: 'DELETE' }) } catch {}
        }
        try {
          await fetch('/api/scripts/folders', {
            method: 'DELETE',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ name: 'YouTube' }),
          })
        } catch {}
        const ed = document.querySelector('#editor')
        if (ed && ed.open) ed.close()
        activeScriptId = ''
        activeScriptTitle = ''
        activeScriptFolder = ''
        currentLibFolder = ''
        safeSetStorage('paceActiveScriptId', '')
        safeSetStorage('paceActiveScriptTitle', '')
        safeSetStorage('paceActiveScriptFolder', '')
      }, createdIds)
    }
  })

  await t.test('local #remote page communicates via BroadcastChannel with parity controls', async () => {
    const remote = await context.newPage()
    remote.on('pageerror', err => errors.push(`remote: ${err.message}`))
    await remote.goto(BASE_URL + '/#remote', { waitUntil: 'domcontentloaded' })
    await remote.fill('#draft', 'This is a new BroadcastChannel take.')
    await remote.click('#send')
    await page.waitForFunction(() => script === 'This is a new BroadcastChannel take.')
    assert.equal(await position(), 0)

    // Parity controls: WPM, Read all, Width
    const initialWpm = await page.evaluate(() => wpm)
    await remote.click('[data-action="wpm_up"]')
    await page.waitForFunction(prev => wpm === prev + 10, initialWpm)
    await remote.click('[data-action="wpm_down"]')
    await page.waitForFunction(prev => wpm === prev, initialWpm)

    await remote.click('[data-action="read_all"]')
    await page.waitForFunction(() => readAllMode === true)
    await remote.click('[data-action="read_all"]')
    await page.waitForFunction(() => readAllMode === false)

    await remote.click('[data-action="width_lens"]')
    await page.waitForFunction(() => currentWidth === 'lens')
    await remote.click('[data-action="width_wide"]')
    await page.waitForFunction(() => currentWidth === 'wide')
    await remote.close()
  })

  await t.test('clicker keys (PageUp/PageDown), remappable hotkeys, off-script recovery, and Language packs UI', async () => {
    const multiLine = Array.from({ length: 12 }, (_, i) => `Line number ${i + 1} for clicker testing across multiple wrapped rows.`).join('\n\n')
    await setScript(page, multiLine)

    // Out-of-the-box presenter clicker / foot pedal support (PageDown / PageUp)
    const posStart = await position()
    await page.keyboard.press('PageDown')
    const posDown = await position()
    assert.ok(posDown > posStart, 'PageDown should advance down one line')
    await page.keyboard.press('PageUp')
    assert.equal(await position(), posStart, 'PageUp should move back up one line')

    // Remap keybind, verify Escape cancels capture without closing #guide, conflict clear, persistence, reset
    await page.click('#help')
    await page.waitForSelector('#guide[open]')
    await page.$eval('#keybindDetails', d => { d.open = true })
    await page.click('[data-bind-action="restart"]')
    await page.keyboard.press('Escape')
    assert.equal(await page.evaluate(() => document.querySelector('#guide').open), true, 'Escape during capture must not close #guide')
    assert.equal(await page.evaluate(() => keybindCaptureAction), '')

    await page.click('[data-bind-action="restart"]')
    await page.keyboard.press('p')
    assert.equal(await page.evaluate(() => keybinds.restart), 'P')
    assert.equal(await page.evaluate(() => keybinds.toggleAuto), '', 'Conflicting binding must be cleared')

    await page.reload({ waitUntil: 'domcontentloaded' })
    await page.waitForSelector('#help')
    assert.equal(await page.evaluate(() => keybinds.restart), 'P', 'Remapped keybind must persist after reload')

    await page.click('#help')
    await page.waitForSelector('#guide[open]')
    await page.$eval('#keybindDetails', d => { d.open = true })
    await page.click('#resetKeybinds')
    assert.equal(await page.evaluate(() => keybinds.toggleAuto), 'P')
    assert.equal(await page.evaluate(() => keybinds.restart), '')

    // Language packs UI renders safely (handles either live /api/models or graceful fallback)
    await page.waitForSelector('#langPacksCard')
    const packsState = await page.evaluate(async () => {
      await loadModels()
      return {
        packCount: document.querySelectorAll('#langPackList .pack-item').length,
        hasNotice: !$('modelsNotice').hidden,
        manualPacksHidden: !Array.from(document.querySelectorAll('#langPackList .pack-item'))
          .some(el => el.textContent.includes('Manual install')),
        enActive: Array.from(document.querySelectorAll('#langPackList .pack-item'))
          .some(el => el.textContent.includes('English') && el.textContent.includes('Active')),
      }
    })
    assert.ok(packsState.packCount > 0 || packsState.hasNotice, 'Speech model card must render current model or offline notice')
    if (packsState.packCount > 0) {
      assert.equal(packsState.enActive, true, 'Bundled English pack should be marked Active')
      assert.equal(packsState.manualPacksHidden, true, 'Uninstalled manual-install packs must be hidden')
    }
    await page.click('#close')

    // Removed Ad-libbing/Searching/Re-anchor UX: stays cleanly "Listening" while silently widening recovery window
    await setScript(page, 'Welcome to the studio broadcast.\n\nKeep reading smoothly on camera.\n\nThank you for watching today.')
    await page.evaluate(() => {
      session = { mock: true }
      paused = false
      missCount = 0
      status()
    })
    assert.equal(await page.locator('#reanchorBtn').count(), 0, 'Re-anchor button must be removed')
    assert.equal(await page.locator('[data-bind-action="reanchor"]').count(), 0, 'Re-anchor keybind must be removed')
    await say('banana giraffe submarine', true)
    await say('telescope pancake avalanche', true)
    await say('flamingo accordion labyrinth', true)
    assert.equal(await page.textContent('#status'), 'Listening', 'Status must remain Listening without Ad-libbing/Searching')
    assert.equal(await page.evaluate(() => main.classList.contains('searching')), false)
    assert.equal(await page.evaluate(() => missCount >= 3), true, 'Internal wide-window recovery must remain active')

    // Silent automatic recovery when returning to script
    await say('thank you for watching today', true)
    assert.equal(await page.evaluate(() => missCount), 0, 'Returning to script resets missCount silently')
    assert.equal(await page.evaluate(() => line), 2, 'Tracker silently jumps to matched line after off-script speech')

    // Fast continuous speech with repeated words and partial updates keeps advancing smoothly
    await setScript(page, 'Welcome how are you my friend.\n\nLet us have some blast tonight.')
    await page.evaluate(() => { pos = 0; show() })
    await say('welcome welcome how are you', false)
    assert.equal(await position(), 3, 'Repeated filler word must advance straight to "you" (index 3)')
    await say('welcome welcome how are you my friend let us have some blast', false)
    assert.equal(await page.evaluate(() => line), 1, 'Continuous fast partial speech must advance cleanly to next line')
    await page.evaluate(() => {
      session = null
      status()
    })

    // LAN remote preview strips raw [CUE], HOST:, ---, and **bold** markers safely
    const stripped = await page.evaluate(() => extractSpokenPreviewTokens('HOST: Hello [SMILE] **world**!\n---\nGUEST: Welcome back.'))
    assert.deepEqual(stripped, ['Hello', 'world!', 'Welcome', 'back.'])
  })

  await t.test('QR pairing UI tabs, modal gating, no auto-close, and end-to-end LAN remote', async () => {
    await page.click('#pair')
    await page.waitForSelector('#pairing[open]')

    // Wait for session address/QR to populate
    await page.waitForFunction(() => {
      const addr = document.querySelector('#address')
      return addr && /http:\/\/\d+\.\d+\.\d+\.\d+:\d+\/#(?:display|remote):/.test(addr.textContent || '')
    }, { timeout: 10000 })

    // Verify modal gating behind #pairing
    const posBeforePair = await position()
    await say('prompter bottom', true)
    assert.equal(await position(), posBeforePair, 'Voice commands must be gated while #pairing is open')

    // Switch between Display and Remote tabs
    await page.click('#tabDisplay')
    const displayUrl = (await page.textContent('#address')).trim()
    assert.match(displayUrl, /#display:/)

    await page.click('#tabRemote')
    await page.waitForFunction(() => (document.querySelector('#address')?.textContent || '').includes('#remote:'))
    const remoteUrl = (await page.textContent('#address')).trim()
    assert.match(remoteUrl, /#remote:/)

    // Open a LAN remote viewer in a separate browser context
    const lanContext = await browser.newContext({ viewport: { width: 412, height: 840 } })
    t.after(() => lanContext.close())
    const lanPage = await lanContext.newPage()
    lanPage.on('pageerror', err => errors.push(`lanRemote: ${err.message}`))
    await lanPage.goto(remoteUrl, { waitUntil: 'domcontentloaded' })
    await lanPage.waitForSelector('#lanRemote:not([hidden])', { timeout: 8000 })

    // Crucial: #pairing dialog MUST stay open when a viewer connects!
    await page.waitForTimeout(350)
    assert.equal(await page.evaluate(() => document.querySelector('#pairing').open), true,
      '#pairing must NOT auto-close when a device connects')

    // Save pairing screenshot showing tabs + live connected device list
    fs.mkdirSync(SCREENSHOT_DIR, { recursive: true })
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, 'pairing-dialog.png') })

    // Save LAN remote mobile screenshot
    await lanPage.screenshot({ path: path.join(SCREENSHOT_DIR, 'lan-remote.png') })

    // Close pairing dialog cleanly via Done button before dispatching remote edits
    // (Pace blocks remote mutations while any non-#review dialog is open on the PC.)
    await page.click('#donePair')
    await page.waitForFunction(() => !document.querySelector('#pairing').open)

    // Dispatch a command from LAN remote end-to-end (wait for WS welcome enabling controls)
    await lanPage.waitForSelector('#lanRemote [data-lan-action="up"]:not([disabled])', { timeout: 8000 })
    const testScript = 'First line from LAN.\n\nSecond line from LAN.\n\nThird line from LAN.'
    await lanPage.$eval('#lanEditor', d => { d.open = true })
    await lanPage.waitForSelector('#lanSend:not([disabled])', { timeout: 5000 })
    await lanPage.fill('#lanDraft', testScript)
    await lanPage.click('#lanSend')
    await page.waitForFunction(expected => script === expected, testScript, { timeout: 8000 })

    // Dispatch navigation command (↓ Para)
    await lanPage.click('#lanRemote [data-lan-action="para_down"]')
    await page.waitForFunction(() => pos > 0, null, { timeout: 5000 })

    // Verify LAN remote parity controls (WPM, Read all, Width)
    const startWpm = await page.evaluate(() => wpm)
    await lanPage.click('#lanRemote [data-lan-action="wpm_up"]')
    await page.waitForFunction(prev => wpm === prev + 10, startWpm, { timeout: 5000 })
    await lanPage.click('#lanRemote [data-lan-action="wpm_down"]')
    await page.waitForFunction(prev => wpm === prev, startWpm, { timeout: 5000 })

    await lanPage.click('#lanRemote [data-lan-action="read_all"]')
    await page.waitForFunction(() => readAllMode === true, null, { timeout: 5000 })
    await lanPage.click('#lanRemote [data-lan-action="read_all"]')
    await page.waitForFunction(() => readAllMode === false, null, { timeout: 5000 })

    await lanPage.click('#lanRemote [data-lan-action="width_lens"]')
    await page.waitForFunction(() => currentWidth === 'lens', null, { timeout: 5000 })
    await lanPage.click('#lanRemote [data-lan-action="width_wide"]')
    await page.waitForFunction(() => currentWidth === 'wide', null, { timeout: 5000 })

    // Save main reader screenshot with active script line highlighted
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, 'reader.png') })
  })

  assert.deepEqual(errors, [], `Unexpected page errors: ${errors.join(' | ')}`)
  assert.deepEqual(consoleErrors, [], `Unexpected console errors: ${consoleErrors.join(' | ')}`)
})
