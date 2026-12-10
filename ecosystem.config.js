// PM2 ecosystem file.
//
//   Local dev :   pm2 start ecosystem.config.js
//   Production:   pm2 start ecosystem.config.js --env production
//
// The `selection` gateway (port 3000) is the only PM2-managed process; it spawns
// each pipeline's Node UI (3001-3003) + Flask backend (5001-5003) on demand.
// Secrets and RAG_DATA_ROOT come from the repo-root .env (loaded by the app).
const path = require('path');

module.exports = {
    apps: [
        {
            name: 'chips-rag',
            cwd: path.resolve(__dirname, 'selection'),
            script: 'server.js',
            instances: 1,
            exec_mode: 'fork',
            autorestart: true,
            watch: false,
            max_memory_restart: '800M',
            kill_timeout: 10000,
            log_date_format: 'YYYY-MM-DD HH:mm:ss',
            out_file: path.resolve(__dirname, 'logs', 'selection-out.log'),
            error_file: path.resolve(__dirname, 'logs', 'selection-err.log'),
            // Default (local dev) env.
            env: {
                NODE_ENV: 'development',
                AUTO_LAUNCH_PIPELINES: 'chips,fg,fg2',
            },
            // `--env production` merges these on top.
            env_production: {
                NODE_ENV: 'production',
                AUTO_LAUNCH_PIPELINES: 'chips,fg,fg2',
            },
        },
    ],
};
