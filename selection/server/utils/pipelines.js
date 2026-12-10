'use strict';

const { spawn, execSync } = require('child_process');
const fs = require('fs');
const http = require('http');
const os = require('os');
const path = require('path');

const PROJECT_ROOT = path.resolve(__dirname, '..', '..', '..');

// Default to the project's uv venv interpreter so the stack launches without
// a system `python3` (Windows: .venv\Scripts\python.exe, POSIX: .venv/bin/python).
const IS_WIN = process.platform === 'win32';
const DEFAULT_PY = IS_WIN
    ? path.join(PROJECT_ROOT, '.venv', 'Scripts', 'python.exe')
    : path.join(PROJECT_ROOT, '.venv', 'bin', 'python');
const PYTHON_EXE = process.env.PYTHON_EXE || (fs.existsSync(DEFAULT_PY) ? DEFAULT_PY : 'python');

const SELECTION_PORT = 3000;

// Shared code lives in core/; per-pipeline settings come from the root registry.
const CORE_DIR = path.join(PROJECT_ROOT, 'core');
const CORE_NODE_DIR = path.join(CORE_DIR, '05_webui', 'nodejs');
const CORE_FLASK_DIR = path.join(CORE_DIR, '05_webui');
const CORE_SERVER_PATH = path.join(CORE_NODE_DIR, 'server.js');
const CORE_APP_PATH = path.join(CORE_FLASK_DIR, 'app.py');

const REGISTRY = JSON.parse(fs.readFileSync(path.join(PROJECT_ROOT, 'pipelines.json'), 'utf8'));

// Expand a leading ~ (unlike path.resolve, Node does NOT expand it — a value like
// RAG_DATA_ROOT=~/CHiPS-RAG/data would otherwise resolve to
// <cwd>/~/CHiPS-RAG/data). Mirrors Python's os.path.expanduser so this launcher and
// pipeline_config.py agree on the data root (this launcher also *overrides* the
// Flask Qdrant path via CHIPPY_QDRANT_LOCAL_PATH below, so it MUST get this right).
function expandHome(p) {
    if (p === '~') return os.homedir();
    if (p.startsWith('~/') || p.startsWith('~\\')) return path.join(os.homedir(), p.slice(2));
    return p;
}

// Base directory holding every pipeline's data. Must match pipeline_config.py's
// DATA_BASE. Defaults to <repo>/data for local dev; set RAG_DATA_ROOT (e.g.
// /data/rag_data) to keep data on a separate volume from the code.
const DATA_BASE = process.env.RAG_DATA_ROOT
    ? path.resolve(expandHome(process.env.RAG_DATA_ROOT))
    : path.join(PROJECT_ROOT, 'data');

// Build the pipeline table from the registry (single source of truth, shared with Python).
const PIPELINES = {};
for (const [name, cfg] of Object.entries(REGISTRY)) {
    PIPELINES[name] = {
        name,
        nodePort: cfg.nodePort,
        flaskPort: cfg.flaskPort,
        cwd: CORE_NODE_DIR,
        flaskCwd: CORE_FLASK_DIR,
        serverPath: CORE_SERVER_PATH,
        appPath: CORE_APP_PATH,
        dataRoot: path.resolve(DATA_BASE, cfg.dataRoot),
        qdrantLocalPath: path.resolve(DATA_BASE, cfg.dataRoot, 'db'),
        // Display metadata — the per-pipeline UI reads this so each workspace is
        // branded as itself rather than all three claiming to be "CHiPS-RAG".
        label: cfg.label || name,
        shortLabel: cfg.shortLabel || name,
        org: cfg.org || '',
        subtitle: cfg.subtitle || 'Document Assistant',
        logo: cfg.logo || '',
    };
}
// Back-compat alias used by the selection UI.
if (PIPELINES.fg && !PIPELINES.finance) PIPELINES.finance = PIPELINES.fg;

const PORTS = { selection: SELECTION_PORT };
const FLASK_PORTS = {};
for (const [name, p] of Object.entries(PIPELINES)) {
    PORTS[name] = p.nodePort;
    FLASK_PORTS[name] = p.flaskPort;
}

const PATHS = {
    selectionUrl: `http://127.0.0.1:${SELECTION_PORT}/select`,
    coreServer: CORE_SERVER_PATH,
    coreApp: CORE_APP_PATH,
};

const runningProcesses = new Map();

function getPipelineConfig(pipelineName) {
    return PIPELINES[pipelineName] || null;
}

// Kill any process listening on a specific port (cross-platform).
function killPortProcess(port) {
    try {
        if (IS_WIN) {
            const out = execSync(`netstat -ano -p tcp`, { encoding: 'utf8' });
            const pids = new Set();
            for (const line of out.split('\n')) {
                // columns: Proto  Local  Foreign  State  PID
                const m = line.match(/:(\d+)\s+\S+\s+LISTENING\s+(\d+)/i);
                if (m && Number(m[1]) === Number(port)) pids.add(m[2]);
            }
            if (pids.size === 0) return false;
            for (const pid of pids) {
                try { execSync(`taskkill /F /PID ${pid}`, { stdio: 'ignore' }); } catch (_) { }
            }
            return true;
        } else {
            const out = execSync(`lsof -ti:${port}`, { encoding: 'utf8' }).trim();
            if (!out) return false;
            for (const pid of out.split('\n').filter(Boolean)) {
                try { execSync(`kill -9 ${pid}`); } catch (_) { }
            }
            return true;
        }
    } catch (_) {
        // port not in use, or tool unavailable
    }
    return false;
}

// Wait for a port to be free after killing whatever holds it.
async function cleanupPort(port, maxWait = 5000) {
    console.log(`[cleanup] Ensuring port ${port} is free...`);
    killPortProcess(port);
    const startTime = Date.now();
    while (Date.now() - startTime < maxWait) {
        const stillKilled = killPortProcess(port);
        if (!stillKilled) {
            console.log(`[cleanup] Port ${port} is now free`);
            return true;
        }
        await new Promise(resolve => setTimeout(resolve, 200));
    }
    console.log(`[cleanup] Warning: Port ${port} may still be in use, proceeding anyway`);
    return false;
}

function isServerAlive(port, healthPath = '/health') {
    return new Promise((resolve) => {
        const req = http.get(`http://127.0.0.1:${port}${healthPath}`, (res) => {
            resolve(res.statusCode === 200);
        });
        req.on('error', () => resolve(false));
        req.setTimeout(2000, () => {
            req.destroy();
            resolve(false);
        });
    });
}

async function waitForServer(port, timeout = 30000, healthPath = '/health') {
    const startedAt = Date.now();
    while (Date.now() - startedAt < timeout) {
        if (await isServerAlive(port, healthPath)) {
            return true;
        }
        await new Promise((resolve) => setTimeout(resolve, 500));
    }
    return false;
}

function spawnNodePipeline(pipeline) {
    const logStream = fs.createWriteStream(path.join(pipeline.cwd, `server-${pipeline.name}.log`), { flags: 'a' });
    const child = spawn('node', ['server.js'], {
        cwd: pipeline.cwd,
        stdio: ['ignore', 'pipe', 'pipe'],
        env: {
            ...process.env,
            PIPELINE: pipeline.name,                          // so the UI can brand itself
            PORT: String(pipeline.nodePort),
            FLASK_PORT: String(pipeline.flaskPort),
            FLASK_URL: `http://127.0.0.1:${pipeline.flaskPort}`,
        },
    });
    if (child.stdout) child.stdout.on('data', (d) => logStream.write(d));
    if (child.stderr) child.stderr.on('data', (d) => logStream.write(d));
    child.on('exit', (code, signal) => {
        logStream.write(`[launcher] node exited code ${code} (signal ${signal})\n`);
        logStream.end();
        const running = runningProcesses.get(pipeline.name);
        if (running?.node === child) running.node = null;
        if (running && !running.node && !running.flask) runningProcesses.delete(pipeline.name);
    });
    child.on('error', (err) => {
        logStream.write(`[launcher] node failed to spawn: ${err.message}\n`);
        logStream.end();
        const running = runningProcesses.get(pipeline.name);
        if (running?.node === child) running.node = null;
        if (running && !running.node && !running.flask) runningProcesses.delete(pipeline.name);
    });
    return child;
}

function spawnFlaskPipeline(pipeline) {
    fs.mkdirSync(pipeline.qdrantLocalPath, { recursive: true });

    const logStream = fs.createWriteStream(path.join(pipeline.flaskCwd, `flask-${pipeline.name}.log`), { flags: 'a' });
    const child = spawn(PYTHON_EXE, ['app.py'], {
        cwd: pipeline.flaskCwd,
        stdio: ['ignore', 'pipe', 'pipe'],
        env: {
            ...process.env,
            PIPELINE: pipeline.name,                          // selects data/<pipeline> + key via pipeline_config
            // Bind the internal backend to loopback — the Node UI proxies to it over
            // 127.0.0.1, and it has no auth of its own, so it must not be reachable
            // off-box. Override with FLASK_HOST in the environment if ever needed.
            FLASK_HOST: process.env.FLASK_HOST || '127.0.0.1',
            FLASK_PORT: String(pipeline.flaskPort),
            CHIPPY_QDRANT_LOCAL_PATH: pipeline.qdrantLocalPath,
            PYTHONIOENCODING: 'utf-8',
            PYTHONUTF8: '1',
            // stdout is a pipe, which Python block-buffers: without this the log
            // lags by kilobytes and `tail -F flask-<bot>.log` shows nothing live.
            PYTHONUNBUFFERED: '1',
            KMP_DUPLICATE_LIB_OK: 'TRUE',
        },
    });
    if (child.stdout) child.stdout.on('data', (d) => logStream.write(d));
    if (child.stderr) child.stderr.on('data', (d) => logStream.write(d));
    child.on('exit', (code, signal) => {
        logStream.write(`[launcher] flask exited code ${code} (signal ${signal})\n`);
        logStream.end();
        const running = runningProcesses.get(pipeline.name);
        if (running?.flask === child) running.flask = null;
        if (running && !running.node && !running.flask) runningProcesses.delete(pipeline.name);
    });
    child.on('error', (err) => {
        logStream.write(`[launcher] flask failed to spawn: ${err.message}\n`);
        logStream.end();
        const running = runningProcesses.get(pipeline.name);
        if (running?.flask === child) running.flask = null;
        if (running && !running.node && !running.flask) runningProcesses.delete(pipeline.name);
    });
    return child;
}

// One launch per bot at a time. A bot counts as running only once its Flask backend
// answers (up to 3 min while the search models load); before this, a second click —
// or the startup auto-launch overlapping a user — saw "not running", killed whatever
// held the bot's ports (the instance still starting) and started another: with
// several users, an endless restart loop, each loading the models onto the GPU again.
// Concurrent calls now share the launch in progress.
const launching = new Map();

function launchPipeline(pipelineName) {
    const pipeline = getPipelineConfig(pipelineName);
    if (!pipeline) {
        return Promise.resolve({ success: false, error: `Unknown pipeline: ${pipelineName}` });
    }
    const key = pipeline.name;
    if (launching.has(key)) return launching.get(key);
    const p = _launch(pipeline).finally(() => launching.delete(key));
    launching.set(key, p);
    return p;
}

async function _launch(pipeline) {
    const processKey = pipeline.name;

    const running = runningProcesses.get(processKey);
    if (running?.node && running?.flask && !running.node.killed && !running.flask.killed) {
        return {
            success: true,
            url: `/pipeline/${pipeline.name}`,
            internalUrl: `http://127.0.0.1:${pipeline.nodePort}`,
        };
    }

    if (running) {
        running.node?.kill('SIGTERM');
        running.flask?.kill('SIGTERM');
        runningProcesses.delete(processKey);
    }

    await cleanupPort(pipeline.flaskPort);
    await cleanupPort(pipeline.nodePort);

    const flaskChild = spawnFlaskPipeline(pipeline);
    const flaskReady = await waitForServer(pipeline.flaskPort, 180000, '/api/health');
    if (!flaskReady) {
        flaskChild.kill('SIGTERM');
        runningProcesses.delete(processKey);
        return { success: false, error: 'Flask backend failed to start' };
    }

    const nodeChild = spawnNodePipeline(pipeline);
    runningProcesses.set(processKey, { node: nodeChild, flask: flaskChild });

    const ready = await waitForServer(pipeline.nodePort, 30000);
    if (!ready) {
        nodeChild.kill('SIGTERM');
        flaskChild.kill('SIGTERM');
        runningProcesses.delete(processKey);
        return { success: false, error: 'Pipeline failed to start' };
    }

    return {
        success: true,
        url: `/pipeline/${pipeline.name}`,
        internalUrl: `http://127.0.0.1:${pipeline.nodePort}`,
    };
}

function killAllPipelines() {
    for (const running of runningProcesses.values()) {
        running.node?.kill('SIGTERM');
        running.flask?.kill('SIGTERM');
    }
    runningProcesses.clear();
}

module.exports = {
    PROJECT_ROOT,
    PORTS,
    FLASK_PORTS,
    PATHS,
    PIPELINES,
    SELECTION_PORT,
    launchPipeline,
    killAllPipelines,
    runningProcesses,
};
