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
  const server = spawn(PYTHON, ['-m', 'app.server'], {
    cwd: ROOT,
    env: {
      ...process.env,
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
  page.on('pageerror', err => errors.push(err.message))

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

    // Read all persistence (replaced removed Mirror/Flip footer buttons)
    await page.click('#readAll')
    await page.reload({ waitUntil: 'domcontentloaded' })
    await page.waitForSelector('#readAll')
    assert.equal(await page.getAttribute('#readAll', 'aria-pressed'), 'true')
    await page.click('#readAll')
    // Camera toggle button exists and defaults off (Mirror/Flip buttons removed)
    assert.equal(await page.locator('#mirror').count(), 0)
    assert.equal(await page.locator('#vertical').count(), 0)
    assert.equal(await page.getAttribute('#camBtn', 'aria-pressed'), 'false')
    assert.equal(await page.locator('#camPane').isHidden(), true)
  })

  await t.test('local #remote page communicates via BroadcastChannel', async () => {
    const remote = await context.newPage()
    remote.on('pageerror', err => errors.push(`remote: ${err.message}`))
    await remote.goto(BASE_URL + '/#remote', { waitUntil: 'domcontentloaded' })
    await remote.fill('#draft', 'This is a new BroadcastChannel take.')
    await remote.click('#send')
    await page.waitForFunction(() => script === 'This is a new BroadcastChannel take.')
    assert.equal(await position(), 0)
    await remote.close()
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

    // Save main reader screenshot with active script line highlighted
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, 'reader.png') })
  })

  assert.deepEqual(errors, [], `Unexpected page errors: ${errors.join(' | ')}`)
})
