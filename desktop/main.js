'use strict'

const { app, BrowserWindow, dialog } = require('electron')
const { spawn } = require('child_process')
const http = require('http')
const path = require('path')
const fs = require('fs')

const HOST = '127.0.0.1'
const PORT = 8765
const APP_URL = `http://${HOST}:${PORT}`
const HEALTH_URL = `${APP_URL}/health`
const HEALTH_TIMEOUT_MS = 90000
const HEALTH_POLL_MS = 400

/** Project root: parent of desktop/ */
const PROJECT_ROOT = path.resolve(__dirname, '..')

let mainWindow = null
let deskProcess = null
let shuttingDown = false

function pythonBin() {
  const candidates =
    process.platform === 'win32'
      ? [
          path.join(PROJECT_ROOT, '.venv', 'Scripts', 'python.exe'),
          path.join(PROJECT_ROOT, 'venv', 'Scripts', 'python.exe')
        ]
      : [
          path.join(PROJECT_ROOT, '.venv', 'bin', 'python'),
          path.join(PROJECT_ROOT, 'venv', 'bin', 'python')
        ]
  for (const candidate of candidates) {
    if (fs.existsSync(candidate)) return candidate
  }
  return null
}

function deskModuleArgs() {
  return ['-m', 'app.local_ui']
}

function isLocalAppUrl(url) {
  try {
    const parsed = new URL(url)
    if (parsed.protocol !== 'http:') return false
    if (parsed.hostname !== HOST) return false
    return (parsed.port || '80') === String(PORT)
  } catch {
    return false
  }
}

function waitForHealth(timeoutMs) {
  const started = Date.now()
  return new Promise((resolve, reject) => {
    const attempt = () => {
      if (shuttingDown) {
        reject(new Error('Startup cancelled'))
        return
      }
      const req = http.get(HEALTH_URL, (res) => {
        res.resume()
        if (res.statusCode && res.statusCode >= 200 && res.statusCode < 500) {
          resolve()
          return
        }
        retry()
      })
      req.on('error', retry)
      req.setTimeout(1500, () => {
        req.destroy()
        retry()
      })
    }
    const retry = () => {
      if (Date.now() - started > timeoutMs) {
        reject(
          new Error(
            `Veritaxon local server did not become ready at ${APP_URL} within ${Math.round(timeoutMs / 1000)}s.`
          )
        )
        return
      }
      setTimeout(attempt, HEALTH_POLL_MS)
    }
    attempt()
  })
}

function startDesk() {
  const python = pythonBin()
  if (!python) {
    throw new Error(
      'Python virtualenv not found. Create .venv in the project root and install requirements.'
    )
  }

  const env = {
    ...process.env,
    PYTHONPATH: PROJECT_ROOT,
    VERITAXON_DESK_PORT: String(PORT)
  }

  deskProcess = spawn(python, deskModuleArgs(), {
    cwd: PROJECT_ROOT,
    env,
    stdio: ['ignore', 'pipe', 'pipe']
  })

  deskProcess.stdout.on('data', (chunk) => {
    process.stdout.write(`[desk] ${chunk}`)
  })
  deskProcess.stderr.on('data', (chunk) => {
    process.stderr.write(`[desk] ${chunk}`)
  })

  deskProcess.on('exit', (code, signal) => {
    deskProcess = null
    if (!shuttingDown && mainWindow && !mainWindow.isDestroyed()) {
      dialog.showErrorBox(
        'Veritaxon local server stopped',
        `The local UI process exited (code=${code}, signal=${signal || 'none'}).`
      )
    }
  })

  return deskProcess
}

function stopDesk() {
  if (!deskProcess || deskProcess.killed) {
    deskProcess = null
    return
  }
  const child = deskProcess
  deskProcess = null
  try {
    if (process.platform === 'win32') {
      spawn('taskkill', ['/pid', String(child.pid), '/f', '/t'])
    } else {
      child.kill('SIGTERM')
      setTimeout(() => {
        try {
          if (!child.killed) child.kill('SIGKILL')
        } catch {
          /* ignore */
        }
      }, 2000)
    }
  } catch {
    /* ignore */
  }
}

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1440,
    height: 900,
    minWidth: 1100,
    minHeight: 700,
    title: 'Veritaxon',
    backgroundColor: '#12140f',
    show: false,
    autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      webSecurity: true,
      allowRunningInsecureContent: false
    }
  })

  mainWindow.once('ready-to-show', () => {
    mainWindow?.show()
  })

  mainWindow.webContents.setWindowOpenHandler(() => ({ action: 'deny' }))

  mainWindow.webContents.session.webRequest.onBeforeRequest(
    { urls: ['http://*/*', 'https://*/*'] },
    (details, callback) => {
      callback({ cancel: !isLocalAppUrl(details.url) })
    }
  )

  mainWindow.webContents.on('will-navigate', (event, url) => {
    if (!isLocalAppUrl(url)) {
      event.preventDefault()
    }
  })

  mainWindow.webContents.on('will-redirect', (event, url) => {
    if (!isLocalAppUrl(url)) {
      event.preventDefault()
    }
  })

  mainWindow.loadURL(APP_URL)

  mainWindow.on('closed', () => {
    mainWindow = null
  })
}

async function boot() {
  try {
    startDesk()
    await waitForHealth(HEALTH_TIMEOUT_MS)
    createWindow()
  } catch (err) {
    const message = err instanceof Error ? err.message : String(err)
    dialog.showErrorBox(
      'Veritaxon failed to start',
      `${message}\n\nPrerequisites:\n• Python venv at ${path.join(PROJECT_ROOT, '.venv')}\n• pip install -r requirements.txt\n• Ollama optional but required for analysis`
    )
    stopDesk()
    app.quit()
  }
}

app.whenReady().then(() => {
  boot()

  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0 && !shuttingDown) {
      if (deskProcess) {
        createWindow()
      } else {
        boot()
      }
    }
  })

  // Deny permission prompts that could reach outside the local desk.
  const { session } = require('electron')
  session.defaultSession.setPermissionRequestHandler((_wc, _permission, callback) => {
    callback(false)
  })
})

app.on('window-all-closed', () => {
  if (process.platform === 'darwin') {
    // Keep app alive on macOS; stop UI server until the window is reopened.
    stopDesk()
    return
  }
  shuttingDown = true
  stopDesk()
  app.quit()
})

app.on('before-quit', () => {
  shuttingDown = true
  stopDesk()
})

app.on('will-quit', (event) => {
  if (deskProcess) {
    event.preventDefault()
    shuttingDown = true
    stopDesk()
    setTimeout(() => app.exit(0), 300)
  }
})
