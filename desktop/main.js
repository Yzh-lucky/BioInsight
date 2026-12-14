'use strict';

const { app, BrowserWindow, dialog, ipcMain, shell } = require('electron');
const { spawn } = require('node:child_process');
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');

const APP_TITLE = 'BioInsight';
const REQUIRED_SETTINGS = ['LLM_BASE_URL', 'LLM_MODEL', 'LLM_API_KEY', 'NCBI_EMAIL'];
const READY_PATTERN = /BIOINSIGHT_READY (\d+)/;
const STARTUP_TIMEOUT_MS = 120_000;
const HEALTH_INTERVAL_MS = 250;
const HEALTH_REQUEST_TIMEOUT_MS = 2_000;

const projectRoot = path.resolve(__dirname, '..');

let mainWindow = null;
let setupWindow = null;
let sidecarProcess = null;
let serverPort = null;
let logStream = null;
let quitting = false;
let starting = false;
let setupCompleted = false;

function settingsFile() {
  return path.join(app.getPath('userData'), '.env');
}

function logFilePath() {
  return path.join(app.getPath('userData'), 'logs', 'sidecar.log');
}

function logLine(message) {
  try {
    const dir = path.join(app.getPath('userData'), 'logs');
    fs.mkdirSync(dir, { recursive: true });
    fs.appendFileSync(path.join(dir, 'main.log'), `${new Date().toISOString()} ${message}\n`);
  } catch {
    // 日志不可写时不影响启动
  }
}

function readSettings() {
  const file = settingsFile();
  if (!fs.existsSync(file)) return {};
  const values = {};
  for (const rawLine of fs.readFileSync(file, 'utf8').split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line || line.startsWith('#')) continue;
    const separator = line.indexOf('=');
    if (separator <= 0) continue;
    const key = line.slice(0, separator).trim();
    let value = line.slice(separator + 1).trim();
    if (value.length > 1 && (value.startsWith('"') || value.startsWith("'"))) {
      const quote = value[0];
      if (value.endsWith(quote)) value = value.slice(1, -1);
    }
    values[key] = value;
  }
  return values;
}

function missingSettings(values = readSettings()) {
  return REQUIRED_SETTINGS.filter((key) => !values[key]);
}

function writeSettings(values) {
  const file = settingsFile();
  fs.mkdirSync(path.dirname(file), { recursive: true });
  const existing = readSettings();
  const merged = { ...existing, ...values };
  const known = new Set([
    'BIOINSIGHT_ENV',
    'LOG_LEVEL',
    'LLM_PROVIDER',
    'LLM_BASE_URL',
    'LLM_MODEL',
    'LLM_API_KEY',
    'NCBI_EMAIL',
    'NCBI_API_KEY',
    'NCBI_TOOL',
  ]);
  const lines = [
    '# BioInsight 桌面版配置，由应用设置页生成；请勿提交到版本库。',
    `BIOINSIGHT_ENV=${existing.BIOINSIGHT_ENV || 'production'}`,
    `LOG_LEVEL=${existing.LOG_LEVEL || 'INFO'}`,
    `LLM_PROVIDER=${existing.LLM_PROVIDER || 'deepseek'}`,
    `LLM_BASE_URL=${merged.LLM_BASE_URL || ''}`,
    `LLM_MODEL=${merged.LLM_MODEL || ''}`,
    `LLM_API_KEY=${merged.LLM_API_KEY || ''}`,
    `NCBI_EMAIL=${merged.NCBI_EMAIL || ''}`,
    `NCBI_API_KEY=${merged.NCBI_API_KEY || ''}`,
    `NCBI_TOOL=${existing.NCBI_TOOL || 'bioinsight'}`,
  ];
  for (const [key, value] of Object.entries(existing)) {
    if (!known.has(key)) lines.push(`${key}=${value}`);
  }
  lines.push('');
  fs.writeFileSync(file, lines.join('\n'), { encoding: 'utf8', mode: 0o600 });
}

function sidecarLaunch() {
  const env = { BIOINSIGHT_DATA_DIR: app.getPath('userData') };
  const binaryName = process.platform === 'win32' ? 'bioinsight-sidecar.exe' : 'bioinsight-sidecar';
  const binary = path.join(process.resourcesPath, 'sidecar', binaryName);
  if (fs.existsSync(binary)) {
    return { command: binary, args: [], cwd: path.dirname(app.getPath('exe')), env };
  }
  // 未打包后端时回落到仓库内 venv 的 Python 入口
  const python = process.platform === 'win32'
    ? path.join(projectRoot, '.venv', 'Scripts', 'python.exe')
    : path.join(projectRoot, '.venv', 'bin', 'python');
  return {
    command: python,
    args: ['-m', 'bioinsight.desktop_server'],
    cwd: projectRoot,
    env: { ...env, PYTHONPATH: path.join(projectRoot, 'src') },
  };
}

function waitForHealth(port) {
  return new Promise((resolve, reject) => {
    const deadline = Date.now() + STARTUP_TIMEOUT_MS;
    const probe = () => {
      const request = http.get(
        { host: '127.0.0.1', port, path: '/health', timeout: HEALTH_REQUEST_TIMEOUT_MS },
        (response) => {
          response.resume();
          if (response.statusCode === 200) {
            resolve();
            return;
          }
          retry();
        },
      );
      request.on('timeout', () => request.destroy());
      request.on('error', retry);
    };
    const retry = () => {
      if (Date.now() > deadline) {
        reject(new Error('后端健康检查超时'));
        return;
      }
      setTimeout(probe, HEALTH_INTERVAL_MS);
    };
    probe();
  });
}

function startSidecar() {
  return new Promise((resolve, reject) => {
    const launch = sidecarLaunch();
    logLine(`spawn ${launch.command} ${launch.args.join(' ')}`);
    if (!fs.existsSync(launch.command)) {
      reject(new Error(`未找到后端可执行文件：${launch.command}`));
      return;
    }
    const logFile = logFilePath();
    fs.mkdirSync(path.dirname(logFile), { recursive: true });
    logStream = fs.createWriteStream(logFile, { flags: 'a' });
    logStream.write(`\n===== ${new Date().toISOString()} 启动后端 =====\n`);

    const child = spawn(launch.command, launch.args, {
      cwd: launch.cwd,
      env: { ...process.env, ...launch.env },
      windowsHide: true,
      stdio: ['ignore', 'pipe', 'pipe'],
    });
    sidecarProcess = child;

    let settled = false;
    let buffer = '';
    const fail = (error) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      reject(error);
    };
    const timer = setTimeout(() => fail(new Error('后端启动超时')), STARTUP_TIMEOUT_MS);

    child.stdout.on('data', (chunk) => {
      if (logStream) logStream.write(chunk);
      if (settled) return;
      buffer += chunk.toString('utf8');
      const match = buffer.match(READY_PATTERN);
      if (!match) return;
      serverPort = Number(match[1]);
      logLine(`ready port=${serverPort}`);
      settled = true;
      clearTimeout(timer);
      waitForHealth(serverPort).then(resolve, reject);
    });
    child.stderr.on('data', (chunk) => {
      if (logStream) logStream.write(chunk);
    });
    child.on('error', (error) => fail(error));
    child.on('exit', (code) => {
      sidecarProcess = null;
      if (!settled) {
        fail(new Error(`后端进程已退出（代码 ${code}）`));
        return;
      }
      if (!quitting) handleSidecarExit(code);
    });
  });
}

function stopSidecar() {
  const child = sidecarProcess;
  sidecarProcess = null;
  if (!child || child.exitCode !== null) return;
  try {
    if (process.platform === 'win32') {
      spawn('taskkill', ['/pid', String(child.pid), '/T', '/F'], { windowsHide: true });
    } else {
      child.kill('SIGTERM');
    }
  } catch {
    child.kill();
  }
}

function handleSidecarExit(code) {
  if (!mainWindow) return;
  dialog
    .showMessageBox(mainWindow, {
      type: 'error',
      title: '后端已停止',
      message: `BioInsight 后端进程已退出（代码 ${code}）。`,
      detail: `日志：${logFilePath()}`,
      buttons: ['打开设置', '退出应用'],
      defaultId: 0,
      cancelId: 1,
    })
    .then(({ response }) => {
      if (response === 0) openSetupWindow();
      else app.quit();
    });
}

function createMainWindow() {
  logLine(`create window url=http://127.0.0.1:${serverPort}/app/`);
  mainWindow = new BrowserWindow({
    width: 1440,
    height: 900,
    minWidth: 1040,
    minHeight: 640,
    show: false,
    frame: false,
    backgroundColor: '#0c0f11',
    title: APP_TITLE,
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      spellcheck: false,
    },
  });

  mainWindow.once('ready-to-show', () => {
    if (!mainWindow || mainWindow.isDestroyed()) return;
    mainWindow.show();
  });
  mainWindow.on('closed', () => {
    mainWindow = null;
  });
  mainWindow.on('maximize', () => sendToMainWindow('window:maximized-changed', true));
  mainWindow.on('unmaximize', () => sendToMainWindow('window:maximized-changed', false));
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:/i.test(url) || /^mailto:/i.test(url)) shell.openExternal(url);
    return { action: 'deny' };
  });
  mainWindow.loadURL(`http://127.0.0.1:${serverPort}/app/`);
}

function sendToMainWindow(channel, payload) {
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send(channel, payload);
  }
}

function openSetupWindow() {
  if (setupWindow) {
    setupWindow.show();
    setupWindow.focus();
    return;
  }
  setupWindow = new BrowserWindow({
    width: 620,
    height: 720,
    resizable: false,
    minimizable: false,
    maximizable: false,
    backgroundColor: '#0c0f11',
    title: 'BioInsight 设置',
    webPreferences: {
      preload: path.join(__dirname, 'setup-preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });
  setupWindow.setMenuBarVisibility(false);
  setupWindow.loadFile(path.join(__dirname, 'setup.html'));
  setupWindow.on('closed', () => {
    setupWindow = null;
    if (!mainWindow && !starting && !setupCompleted) app.quit();
  });
}

async function startApp() {
  if (starting || mainWindow) return;
  starting = true;
  try {
    if (!serverPort || !sidecarProcess) await startSidecar();
    createMainWindow();
  } catch (error) {
    stopSidecar();
    const message = error instanceof Error ? error.message : String(error);
    logLine(`start failed: ${message}`);
    const { response } = await dialog.showMessageBox({
      type: 'error',
      title: 'BioInsight 启动失败',
      message,
      detail: `日志：${logFilePath()}`,
      buttons: ['打开设置', '退出应用'],
      defaultId: 0,
      cancelId: 1,
    });
    if (response === 0) openSetupWindow();
    else app.quit();
  } finally {
    starting = false;
  }
}

function registerIpc() {
  const windowOf = (event) => BrowserWindow.fromWebContents(event.sender);

  ipcMain.handle('window:minimize', (event) => windowOf(event)?.minimize());
  ipcMain.handle('window:toggle-maximize', (event) => {
    const target = windowOf(event);
    if (!target) return false;
    if (target.isMaximized()) target.unmaximize();
    else target.maximize();
    return target.isMaximized();
  });
  ipcMain.handle('window:close', (event) => windowOf(event)?.close());
  ipcMain.handle('window:is-maximized', (event) => windowOf(event)?.isMaximized() ?? false);

  ipcMain.handle('setup:load', () => readSettings());
  ipcMain.handle('setup:save', (_event, values) => {
    const cleaned = {};
    for (const key of ['LLM_BASE_URL', 'LLM_MODEL', 'LLM_API_KEY', 'NCBI_EMAIL', 'NCBI_API_KEY']) {
      if (values && typeof values[key] === 'string') cleaned[key] = values[key].trim();
    }
    const missing = missingSettings(cleaned);
    if (missing.length > 0) return { ok: false, missing };
    writeSettings(cleaned);
    logLine('settings saved, starting backend');
    setupCompleted = true;
    if (setupWindow) setupWindow.close();
    startApp();
    return { ok: true };
  });
  ipcMain.handle('setup:cancel', () => app.quit());
}

const gotLock = app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
} else {
  app.on('second-instance', () => {
    const target = mainWindow || setupWindow;
    if (!target) return;
    if (target.isMinimized()) target.restore();
    target.show();
    target.focus();
  });

  app.whenReady().then(() => {
    registerIpc();
    const missing = missingSettings();
    logLine(`bootstrap missing=${missing.join(',') || 'none'} packaged=${app.isPackaged}`);
    process.on('unhandledRejection', (reason) => logLine(`unhandledRejection ${reason}`));
    if (missing.length > 0) openSetupWindow();
    else startApp();
    app.on('activate', () => {
      if (BrowserWindow.getAllWindows().length === 0) startApp();
    });
  });

  app.on('window-all-closed', () => {
    if (process.platform === 'darwin') return;
    // 首启保存配置后设置窗口会先关闭，此时主窗口仍在启动中，不能直接退出
    if (starting) return;
    app.quit();
  });

  app.on('before-quit', () => {
    quitting = true;
    stopSidecar();
  });
}
