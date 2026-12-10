'use strict';

const path = require('path');
const http = require('http');
const express = require('express');
const { launchPipeline, PORTS, PIPELINES } = require('../server/utils/pipelines');

const router = express.Router();

// The selection page and launch endpoint are PUBLIC: there is no gateway login any
// more. Picking a bot launches it and sends the browser there, where that bot's own
// standalone login takes over.

/**
 * Public URL the browser should navigate to for a launched pipeline.
 *
 * Behind a reverse proxy set PIPELINE_PUBLIC_URL to a template with {name}/{port}:
 *   PIPELINE_PUBLIC_URL=https://{name}.rag.example.gov      (subdomain per pipeline)
 *   PIPELINE_PUBLIC_URL=https://rag.example.gov:{port}      (port per pipeline)
 * Behind deploy/nginx-subpath.conf nothing needs setting (X-Pipeline-Base header).
 * Otherwise (local dev) we fall back to devPipelineUrl() below.
 */
function publicPipelineUrl(req, pipeline) {
  const tmpl = process.env.PIPELINE_PUBLIC_URL;
  if (tmpl) {
    return tmpl.replace(/\{name\}/g, pipeline.name).replace(/\{port\}/g, String(pipeline.nodePort));
  }
  // Behind deploy/nginx-subpath.conf the gateway is told where the bots live
  // (X-Pipeline-Base: /pipeline/). A relative URL then works on whatever address
  // the browser used — this machine's own, or another VM's nginx forwarding here
  // (apply-nginx.sh --upstream) — with nothing to configure on this machine.
  const base = String(req.headers['x-pipeline-base'] || '');
  if (/^\/[A-Za-z0-9/_-]*\/$/.test(base)) return `${base}${pipeline.name}/`;
  return undefined;
}

/**
 * Local-dev pipeline URL, built from the SAME host the browser used to reach the
 * gateway (req.hostname) — not a hardcoded 127.0.0.1. This matters because the
 * session cookie is host-scoped: sending the user to `localhost:<port>` after they
 * logged in on `localhost:3000` lets the cookie ride along (cookies ignore port),
 * whereas jumping to `127.0.0.1:<port>` would drop it and bounce them to login.
 */
function devPipelineUrl(req, pipeline) {
  const proto = req.headers['x-forwarded-proto'] || req.protocol || 'http';
  return `${proto}://${req.hostname}:${pipeline.nodePort}`;
}

/**
 * GET /select
 * Pipeline selection page (static, self-contained — no CDN dependencies).
 */
router.get('/', (req, res) => {
  res.sendFile(path.join(__dirname, '..', 'public', 'select.html'));
});

/**
 * GET /select/pipelines
 * Public display metadata straight from pipelines.json. The selection cards read
 * their emblem from here so they can never disagree with the one each bot's own
 * login page and app shell get from /api/branding — same registry, one answer.
 * Display strings only; no ports, paths or secrets.
 */
router.get('/pipelines', (_req, res) => {
  const out = {};
  for (const [name, p] of Object.entries(PIPELINES)) {
    out[name] = {
      label: p.label,
      shortLabel: p.shortLabel,
      org: p.org,
      subtitle: p.subtitle,
      logo: p.logo,
    };
  }
  res.json(out);
});

/**
 * GET /select/departments
 * The department assistants to list beside the bots: the active departments the
 * CHiPS admin switched on for the launcher, from the bot that hosts them (PLATFORM_PIPELINE, default
 * chips; its public GET /dept/). Name + where to open it. An empty list when that
 * bot is not running or has none — the page then shows no section.
 */
function getJson(url, timeoutMs) {
  return new Promise((resolve, reject) => {
    const req = http.get(url, { timeout: timeoutMs }, (res) => {
      let data = '';
      res.on('data', (c) => { data += c; });
      res.on('end', () => { try { resolve(JSON.parse(data)); } catch (e) { reject(e); } });
    });
    req.on('timeout', () => req.destroy(new Error('timeout')));
    req.on('error', reject);
  });
}

router.get('/departments', async (req, res) => {
  const host = PIPELINES[(process.env.PLATFORM_PIPELINE || 'chips').toLowerCase()];
  if (!host) return res.json({ success: true, departments: [] });
  try {
    const list = await getJson(`http://127.0.0.1:${host.nodePort}/dept/`, 3000);
    const base = (publicPipelineUrl(req, host) || devPipelineUrl(req, host)).replace(/\/+$/, '');
    const departments = (Array.isArray(list && list.departments) ? list.departments : [])
      .filter((d) => d && typeof d.name === 'string' && /^[a-z][a-z0-9-]{1,30}$/.test(d.slug || ''))
      .map((d) => ({ name: d.name, url: `${base}/dept/${d.slug}/` }));
    return res.json({ success: true, departments });
  } catch (_) {
    return res.json({ success: true, departments: [] });
  }
});

/**
 * POST /select/launch
 * Launch a pipeline for the current session.
 * Body: { pipeline: "chips" | "fg" | "fg2" }  (any name in pipelines.json, plus aliases)
 * Response: { success: true, url, port } or { success: false, error }
 */
router.post('/launch', (req, res) => {
  const { pipeline } = req.body || {};

  if (!pipeline || typeof pipeline !== 'string') {
    return res.status(400).json({ success: false, error: 'Pipeline name is required' });
  }

  // Validate against the registry (single source of truth) instead of a hardcoded list.
  if (!PIPELINES[pipeline]) {
    return res.status(400).json({ success: false, error: 'Unknown pipeline' });
  }

  launchPipeline(pipeline)
    .then((result) => {
      if (!result.success) {
        return res.status(503).json({ success: false, error: result.error || 'Pipeline failed to start' });
      }

      return res.json({
        success: true,
        // Public URL behind a reverse proxy (PIPELINE_PUBLIC_URL), else a same-host
        // dev URL so the session cookie follows the user to the pipeline.
        url: publicPipelineUrl(req, PIPELINES[pipeline]) || devPipelineUrl(req, PIPELINES[pipeline]),
        port: PORTS[pipeline],
      });
    })
    .catch((err) => {
      console.error(`[select] Error launching ${pipeline}:`, err.message);
      return res.status(503).json({ success: false, error: 'Pipeline failed to start' });
    });
});

module.exports = router;
