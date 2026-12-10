'use strict';

const path = require('path');
// Single source of truth for secrets/config: the repo-root .env.
const rootEnv = require('dotenv').config({ path: path.join(__dirname, '..', '.env') }).parsed || {};
// PM2 retains inherited variables across restarts. The saved chat mode must win
// over those cached values, including blank model/key values in the root .env.
for (const key of ['LLM_PROVIDER', 'LLM_BASE_URL', 'LLM_MODEL', 'LLM_API_KEY']) {
    if (Object.prototype.hasOwnProperty.call(rootEnv, key)) process.env[key] = rootEnv[key];
}
console.log(`[llm-config] provider=${process.env.LLM_PROVIDER || 'sarvam'} (root .env takes precedence)`);

const express = require('express');
const cookieParser = require('cookie-parser');
const morgan = require('morgan');
const http = require('http');
const { URL } = require('url');

const PORT = process.env.PORT || 3000;
const IS_PROD = process.env.NODE_ENV === 'production';

const selectRouter = require('./routes/select');
const { launchPipeline, killAllPipelines } = require('./server/utils/pipelines');
const { issueToken } = require('../shared/webAuth');

const app = express();

// ─── Logging ────────────────────────────────────────────────────────────────
app.use(morgan(IS_PROD ? 'combined' : 'dev'));

// ─── Security headers ───────────────────────────────────────────────────────
app.use((_req, res, next) => {
    res.setHeader('X-Content-Type-Options', 'nosniff');
    res.setHeader('X-Frame-Options', 'DENY');
    res.setHeader('Referrer-Policy', 'strict-origin-when-cross-origin');
    next();
});

// ─── Cookie parsing ─────────────────────────────────────────────────────────
app.use(cookieParser());

// ─── Static assets ──────────────────────────────────────────────────────────
app.use(express.static(path.join(__dirname, 'public'), {
    maxAge: IS_PROD ? '7d' : 0,
    etag: true,
    index: false,
}));

// ─── Health check ───────────────────────────────────────────────────────────
app.get('/health', (_req, res) => {
    res.status(200).json({ success: true, status: 'ok' });
});

// ─── Pipeline Selection routes (/select, /select/launch) ────────────────────
// The gateway is now just a PUBLIC launcher — no login here. Each bot enforces its
// own standalone login after the user picks it. Home simply lands on the selection.
app.use('/select', express.json(), selectRouter);

// ─── Home / fallback → selection ─────────────────────────────────────────────
app.get('*', (_req, res) => res.redirect('/select'));

// ─── Start ───────────────────────────────────────────────────────────────────
const server = app.listen(PORT, '0.0.0.0', () => {
    console.log('');
    console.log('═══════════════════════════════════════════════════════════');
    console.log('  CHiPS-RAG  –  Selection & Auth Server');
    console.log('═══════════════════════════════════════════════════════════');
    console.log(`  URL     →  http://0.0.0.0:${PORT}`);
    console.log(`  Mode    →  ${IS_PROD ? 'production' : 'development'}`);
    console.log(`  Auth    →  none (public launcher; each bot logs in separately)`);
    console.log('═══════════════════════════════════════════════════════════');
    console.log('');
});

// Auto-launch pipelines and initialize them when selection server starts
async function autoLaunchAndInit() {
    const list = process.env.AUTO_LAUNCH_PIPELINES || 'chips,fg,fg2';
    const pipelines = list.split(',').map(s => s.trim()).filter(Boolean);

    for (const p of pipelines) {
        try {
            console.log(`[auto-launch] Launching pipeline: ${p}`);
            const res = await launchPipeline(p);
            if (!res.success) {
                console.error(`[auto-launch] Failed to launch ${p}: ${res.error}`);
                continue;
            }

            await new Promise(r => setTimeout(r, 1000));

            const initUrl = new URL('/api/init', res.internalUrl).toString();
            console.log(`[auto-launch] Initializing pipeline via ${initUrl}`);

            // The pipeline's /api is gateway-session protected, so this internal
            // server-to-server init call carries a short-lived signed service token.
            const serviceToken = issueToken({ sub: 'internal', svc: 'auto-init' }, 300);

            await new Promise((resolve) => {
                const req = http.request(initUrl, {
                    method: 'POST',
                    timeout: 120000,
                    headers: { Authorization: `Bearer ${serviceToken}` },
                }, (resp) => {
                    let data = '';
                    resp.on('data', (chunk) => data += chunk);
                    resp.on('end', () => {
                        console.log(`[auto-launch] Init response for ${p}: ${resp.statusCode}`);
                        resolve();
                    });
                });
                req.on('error', (err) => {
                    console.error(`[auto-launch] Init request failed for ${p}: ${err.message}`);
                    resolve();
                });
                req.on('timeout', () => {
                    req.destroy();
                    console.error(`[auto-launch] Init request timed out for ${p}`);
                    resolve();
                });
                req.end();
            });

        } catch (err) {
            console.error(`[auto-launch] Error launching ${p}: ${err.message}`);
        }
    }
}

autoLaunchAndInit().catch(err => console.error('[auto-launch] Unexpected error:', err));

// ─── Graceful shutdown ───────────────────────────────────────────────────────
function shutdown(sig) {
    console.log(`[server] ${sig} received. Shutting down gracefully...`);
    try { killAllPipelines(); } catch (_) {}
    server.close(() => process.exit(0));
}
process.on('SIGTERM', () => shutdown('SIGTERM'));
process.on('SIGINT', () => shutdown('SIGINT'));
