// Deploys Crow's own seller Worker (Crow T-478, apps/own-seller) on our Cloudflare account (decision D33). Run by
// .github/workflows/seller-worker.yml, never on a personal computer (D29).
//
//   CROW_SRC=<Crow checkout, built> node scripts/seller-worker/deploy.mts <out dir> [--make-key] [--dry-run]
//
// One process does every step, so the selling key exists only in this process's memory: it is made here (only with
// --make-key, and only if the Worker has none), its address becomes the payout address when SELLER_PAYOUT is empty
// (D33: payout = selling address), the Worker is deployed, and the key reaches the Worker's secret store on Wrangler's
// standard input. It is never printed, never an argument, never written to a file.
//
// Environment, public: SELLER_HOST, SELLER_OWNER, SELLER_PAYOUT (empty only with --make-key), CROW_OPERATORS,
// CLOUDFLARE_ACCOUNT_ID, WORKER_SHA256, WRANGLER (package@version); for staging (D34) also SELLER_CONFIG, SELLER_NAME
// (read by prepare.mts).
// Environment, secret: CLOUDFLARE_API_TOKEN (for Wrangler), and the Worker's credentials, uploaded on every run:
// ROAAS_JOB_API_KEY (= the job API's ADAPTER_KEY), QUOTE_CREDENTIALS, INBOX_APPROVERS.
// --dry-run: no key, no secret, `wrangler deploy --dry-run` (needs no Cloudflare login).
import { spawnSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';

const args = process.argv.slice(2);
const out = resolve(args.find((a) => !a.startsWith('--')) ?? '');
const makeKey = args.includes('--make-key');
const dryRun = args.includes('--dry-run');
const CROW = process.env.CROW_SRC ?? '';
if (!CROW || !args.find((a) => !a.startsWith('--'))) throw new Error('usage: CROW_SRC=<crow> node deploy.mts <out dir> [--make-key] [--dry-run]');
const WRANGLER = process.env.WRANGLER || 'wrangler@4.151.3';
const here = new URL('.', import.meta.url).pathname;
const host = (process.env.SELLER_HOST ?? '').trim().toLowerCase();
const workerName = host.split('.')[0] ?? '';
const say = (o: Record<string, unknown>) => console.log(JSON.stringify(o));
const fail = (why: string): never => { console.error(`seller-worker: ${why}`); process.exit(1); };

function wrangler(cwd: string, a: string[], input?: string, extraEnv: Record<string, string> = {}) {
  const r = spawnSync('npx', ['--yes', WRANGLER, ...a], {
    cwd, input, encoding: 'utf8', env: { ...process.env, WRANGLER_SEND_METRICS: 'false', ...extraEnv },
    stdio: [input === undefined ? 'ignore' : 'pipe', 'pipe', 'pipe'],
  });
  return { status: r.status ?? 1, stdout: r.stdout ?? '', stderr: r.stderr ?? '' };
}

// 1. Which secrets the Worker already has (none when it does not exist yet).
let have: string[] = [];
if (!dryRun) {
  if (!/^[a-z0-9-]{1,63}$/.test(workerName)) fail(`SELLER_HOST ${host} does not name a Worker`);
  const r = wrangler(here, ['secret', 'list', '--name', workerName, '--format', 'json']);
  if (r.status === 0) have = (JSON.parse(r.stdout) as { name: string }[]).map((s) => s.name);
  else say({ step: 'secrets', note: `no secret list for ${workerName} (a first deploy?)` });
}

// 2. The selling key: only when asked, only if absent.
let key: `0x${string}` | undefined;
let sellingAddress: string | undefined;
if (makeKey && !dryRun) {
  if (have.includes('HOLDBACK_KEY')) say({ step: 'key', note: 'the Worker has a HOLDBACK_KEY already: no second key is made' });
  else {
    const viem = await import(pathToFileURL(join(CROW, 'packages/core/node_modules/viem/_esm/accounts/index.js')).href);
    key = viem.generatePrivateKey();
    sellingAddress = viem.privateKeyToAccount(key).address.toLowerCase();
  }
}
const payout = (process.env.SELLER_PAYOUT ?? '').trim().toLowerCase() || sellingAddress
  || (dryRun ? '0x000000000000000000000000000000000000dead' : '');
if (!/^0x[0-9a-f]{40}$/.test(payout)) fail('SELLER_PAYOUT is not set: run with --make-key the first time, then set the variable to the selling address it prints');

// 3. Crow's own bundle and configuration (prepare.mts checks both SHA-256 pins).
const prep = spawnSync('node', [join(here, 'prepare.mts'), out], {
  encoding: 'utf8', env: { ...process.env, SELLER_PAYOUT: payout }, stdio: ['ignore', 'pipe', 'inherit'],
});
if (prep.status !== 0) fail('prepare.mts failed: nothing deployed');
const prepared = JSON.parse(readFileSync(join(out, 'prepared.json'), 'utf8'));
const cf = join(out, 'cloudflare');
if (prepared.worker !== workerName && !dryRun) fail(`prepared ${prepared.worker}, expected ${workerName}`);

// 4. Deploy, and check with Crow's own function that it landed at our address.
const outFile = join(out, 'deploy-output.ndjson');
const d = wrangler(cf, ['deploy', '--config', 'wrangler.json', ...(dryRun ? ['--dry-run'] : [])], undefined,
  { WRANGLER_OUTPUT_FILE_PATH: outFile });
process.stdout.write(d.stdout);
if (d.status !== 0) { process.stderr.write(d.stderr); fail('wrangler deploy failed: no key was stored'); }
if (dryRun) { say({ step: 'dry-run', ok: true, url: prepared.url, secrets: prepared.secrets }); process.exit(0); }
const S = await import(pathToFileURL(join(CROW, 'examples/setup-cloudflare.ts')).href);
const why = S.deployedAt(outFile, { name: prepared.worker, at: new URL(prepared.url).host });
if (why) fail(`${why} (no key was stored)`);
say({ step: 'deploy', ok: true, url: prepared.url, payout, workerSha256: prepared.workerSha256,
  ...(prepared.patches ? { patches: prepared.patches, patchedSha256: prepared.patchedSha256 } : {}) });

// 5. Secrets, on standard input only: the new key, and the credentials from the workflow's secrets.
const upload: Record<string, string> = {};
if (key) upload.HOLDBACK_KEY = key;
const missing: string[] = [];
for (const name of prepared.secrets as string[]) {
  if (name === 'HOLDBACK_KEY') { if (!key && !have.includes(name)) missing.push(name); continue; }
  const v = (process.env[name] ?? '').trim();
  if (v) upload[name] = v; else if (!have.includes(name)) missing.push(name);
}
if (Object.keys(upload).length) {
  const s = wrangler(cf, ['secret', 'bulk', '--config', 'wrangler.json'], JSON.stringify(upload));
  if (s.status !== 0) fail(`secret bulk failed (${s.stderr.split('\n').find((l) => l.trim()) ?? 'no detail'}): run again`);
}
key = undefined;
say({ step: 'secrets', ok: missing.length === 0, uploaded: Object.keys(upload), missing });
if (sellingAddress) say({ step: 'key', ok: true, sellingAddress, next: 'set the repository variable SELLER_PAYOUT to this address' });

// 6. What the Worker says about itself.
for (const path of ['health', 'agent.json']) {
  try {
    const r = await fetch(new URL(path, prepared.url), { headers: { 'user-agent': 'roaas-deploy/1' } });
    say({ step: path, status: r.status, body: (await r.text()).slice(0, 1500) });
  } catch (e) {
    say({ step: path, error: String(e) });
  }
}
if (missing.length) fail(`missing secrets: ${missing.join(', ')}`);
