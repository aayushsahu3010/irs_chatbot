#!/usr/bin/env node

/**
 * Diagnostic script to check the selection server setup
 * Run: node diagnose.js
 */

const fs = require('fs');
const path = require('path');

const rootDir = __dirname;

console.log('\n═══════════════════════════════════════════════════════════');
console.log('  Selection Gateway Diagnostic');
console.log('═══════════════════════════════════════════════════════════\n');

// Check 1: Files exist
console.log('✓ Checking files...');
const requiredFiles = [
    'routes/select.js',
    'server/utils/pipelines.js',
    'public/select.html',
    'README.md',
];

let filesOk = true;
requiredFiles.forEach(file => {
    const filePath = path.join(rootDir, file);
    if (fs.existsSync(filePath)) {
        console.log(`  ✅ ${file}`);
    } else {
        console.log(`  ❌ ${file} NOT FOUND`);
        filesOk = false;
    }
});

if (!filesOk) {
    console.log('\n❌ Some files are missing! Regenerate them.');
    process.exit(1);
}

// Check 2: Dependencies installed
console.log('\n✓ Checking npm dependencies...');
try {
    const pkg = JSON.parse(fs.readFileSync(path.join(rootDir, 'package.json'), 'utf8'));
    const required = ['express', 'bcryptjs', 'dotenv', 'cookie-parser'];

    required.forEach(dep => {
        if (pkg.dependencies[dep]) {
            console.log(`  ✅ ${dep}@${pkg.dependencies[dep]}`);
        } else {
            console.log(`  ❌ ${dep} NOT IN package.json`);
        }
    });
} catch (err) {
    console.log(`  ❌ Error reading package.json: ${err.message}`);
    process.exit(1);
}

// Check 3: .env file
console.log('\n✓ Checking .env configuration...');
try {
    const envPath = path.join(rootDir, '.env');
    if (fs.existsSync(envPath)) {
        const env = fs.readFileSync(envPath, 'utf8');
        const hasSecret = /^(SESSION_SECRET|JWT_SECRET)=/m.test(env);

        // The gateway has no login of its own any more — it's a public launcher.
        // It only needs the shared signing secret to mint the internal auto-init token.
        if (hasSecret) console.log('  ✅ SESSION_SECRET/JWT_SECRET found (used to sign internal init token)');
        else console.log('  ⚠️  no SESSION_SECRET/JWT_SECRET found (auto-init of bots will fail)');
    } else {
        console.log('  ⚠️  .env file not found (will use defaults)');
    }
} catch (err) {
    console.log(`  ❌ Error reading .env: ${err.message}`);
}