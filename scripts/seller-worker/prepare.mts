// Prepares Crow's own seller Worker (T-478, apps/own-seller) for our Cloudflare account, with Crow's own functions
// (examples/setup-cloudflare.ts: bundleFrom, addressOf, wranglerConfigFor) at a pinned Crow commit. Run by
// .github/workflows/seller-worker.yml, never on a personal computer (D29). Writes no key and reads none.
//
//   CROW_SRC=<Crow checkout, built> node scripts/seller-worker/prepare.mts <out dir>
// Environment (public values): SELLER_HOST, SELLER_OWNER, SELLER_PAYOUT, CROW_OPERATORS, CLOUDFLARE_ACCOUNT_ID,
// QUOTES_PER_DAY (default 20), WORKER_SHA256 (the Worker file's SHA-256 we pin), STRICT_PUBLIC_FETCH (default 1),
// SELLER_CONFIG (default crow/seller.json; staging/crow/seller.json for staging, D34; another device's files in
// crow/devices/<id>/, D42), SELLER_NAME (the card's name, default roaas-cr3a), PATCH_INBOX_FETCH (see 1b),
// PATCH_INBOX_JOURNAL (see 1c). The robot and its task types come from the configuration and its template.
//
// Our crow/seller.json (or SELLER_CONFIG) is the input; its template is the file it names, beside it. Crow's bundleFrom refuses quoteAuth and quoteRateLimit (it writes them itself:
// QUOTE_CREDENTIALS, and a daily offer limit), so the copy it reads leaves them out, and adds the inbox block:
// manual approval, so a person approves every proposal on the Worker's GET /inbox page. With a Crow that offers private
// deals (T-207, from 2026-12-11), the copy also says `disclosure: "public"` (D43): our job API reads the order in the
// funded deal's terms, which a private deal seals.
import { createHash } from 'node:crypto';
import { copyFileSync, existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';

const CROW = process.env.CROW_SRC ?? '';
const out = resolve(process.argv[2] ?? '');
const need = (k: string): string => {
  const v = (process.env[k] ?? '').trim();
  if (!v) throw new Error(`${k} is not set`);
  return v;
};
if (!CROW || !process.argv[2]) throw new Error('usage: CROW_SRC=<crow> node prepare.mts <out dir>');
const repo = resolve(new URL('../..', import.meta.url).pathname);
const S = await import(pathToFileURL(join(CROW, 'examples/setup-cloudflare.ts')).href);
// Crow's pin of its Worker file: examples/seller-worker-pin.ts up to 17ab3bcf; since T-680 (b3c601ed, 2026-12-04) the
// Worker file and its pin leave git, and Crow's `pnpm build` writes both (examples/seller-worker-pin.mjs).
const pinFile = ['examples/seller-worker-pin.mjs', 'examples/seller-worker-pin.ts'].map((f) => join(CROW, f)).find((f) => existsSync(f));
if (!pinFile) throw new Error(`${CROW} has no examples/seller-worker-pin.mjs or .ts: is Crow built?`);
const { SELLER_WORKER_SHA256 } = await import(pathToFileURL(pinFile).href);

// 1. The Worker file: the one Crow's commit pins, and the one we pin.
const worker = readFileSync(join(CROW, 'site/seller-worker.mjs'));
const sha = createHash('sha256').update(worker).digest('hex');
if (sha !== SELLER_WORKER_SHA256 || sha !== need('WORKER_SHA256')) {
  throw new Error(`site/seller-worker.mjs is ${sha}; Crow's pin is ${SELLER_WORKER_SHA256}, ours ${process.env.WORKER_SHA256}: nothing written`);
}

// 1b. For a Crow from before 34531262 (2026-12-19, Crow's own fix, D46): no workflow sets it since then. Crow's InboxReader returns the global fetch from a getter and
// calls it as a method (`this.get(url)`); Cloudflare refuses a fetch called on another object ("Illegal invocation"),
// so the Worker never reads the inbox (found on 2026-12-03 with the staging log). PATCH_INBOX_FETCH=1 replaces that one
// line with a plain call. The pin above is checked on Crow's file first; the patched file's hash is reported.
let body: Buffer = worker;
const patched = process.env.PATCH_INBOX_FETCH === '1';
if (patched) {
  const from = 'get get() {\n\t\treturn this.o.fetch ?? fetch;';
  const to = 'get get() {\n\t\treturn this.o.fetch ?? ((...a) => fetch(...a));';
  const text = worker.toString('utf8');
  if (text.includes('this.get = (...a) => (o.fetch ?? fetch)(...a);')) throw new Error('PATCH_INBOX_FETCH: this Worker file calls fetch correctly already (Crow 34531262): drop the patch (D46)');
  if (text.split(from).length !== 2) throw new Error('PATCH_INBOX_FETCH: the line to patch is not (once) in this Worker file: nothing written');
  body = Buffer.from(text.replace(from, to), 'utf8');
}
// 1c. WORKAROUND for Q15 (2) on a Crow from before 34531262 (D37). Since 34531262 Crow stores the inbox journal itself,
// under the same "inbox:<request id>" keys, so a Durable Object keeps its entries across the move; no workflow sets
// it since then (D46). Before that, Crow's journalStore
// (apps/hosted-sellers/src/worker.ts, used by apps/own-seller) keeps deals, quotes and mandatesSeen in the Durable Object,
// but not journal.inbox. The object restarts about every 50 s when idle, so every unexpired request is read and priced
// again: an answered request comes back pending, a refused one is declined to the buyer again (T-666), and the quotes
// pile up against the job API's hourly limit. PATCH_INBOX_JOURNAL=1 stores each inbox entry under "inbox:<request id>"
// and loads them back, beside the deals. Three exact anchors, each found once, or nothing is written: when Crow changes
// that code (or fixes it), the deploy stops here, and the patch goes (D37).
const journalPatched = process.env.PATCH_INBOX_JOURNAL === '1';
if (journalPatched) {
  let text = body.toString('utf8');
  if (text.includes('prefix: "inbox:"') || text.includes('const INBOX = "inbox:";')) throw new Error('PATCH_INBOX_JOURNAL: this Worker file already reads "inbox:" keys: Crow may store the inbox now; check and drop the patch (D37)');
  const edits: Array<[string, string]> = [
    ['if (deals.size === 0 && quotes.size === 0 && mandates === void 0) return void 0;',
      'const inboxRows = await storage.list({ prefix: "inbox:" }); /* ROaaS D37 */\n' +
      '\t\t\tif (deals.size === 0 && quotes.size === 0 && mandates === void 0 && inboxRows.size === 0) return void 0;'],
    ['if (mandates !== void 0) written.set(MANDATES, JSON.stringify(mandates));',
      'if (mandates !== void 0) written.set(MANDATES, JSON.stringify(mandates));\n' +
      '\t\t\tif (inboxRows.size > 0) { journal.inbox = {}; for (const [k, e] of inboxRows) { journal.inbox[k.slice(6)] = e; written.set(k, JSON.stringify(e)); } } /* ROaaS D37 */'],
    ['if (journal.mandatesSeen !== void 0) consider(MANDATES, journal.mandatesSeen);',
      'if (journal.mandatesSeen !== void 0) consider(MANDATES, journal.mandatesSeen);\n' +
      '\t\t\tfor (const [id, e] of Object.entries(journal.inbox ?? {})) consider(`inbox:${id}`, e); /* ROaaS D37 */'],
  ];
  for (const [from, to] of edits) {
    if (text.split(from).length !== 2) throw new Error(`PATCH_INBOX_JOURNAL: "${from.slice(0, 60)}…" is not (once) in this Worker file: nothing written (D37)`);
    text = text.replace(from, () => to);
  }
  body = Buffer.from(text, 'utf8');
}
const bodySha = createHash('sha256').update(body).digest('hex');

// 2. The adapter configuration Crow's bundleFrom reads: ours, without the two fields it writes, with the inbox.
const src = join(out, 'config');
mkdirSync(src, { recursive: true });
const configFile = join(repo, process.env.SELLER_CONFIG || 'crow/seller.json');
const config = JSON.parse(readFileSync(configFile, 'utf8'));
delete config.quoteAuth;
delete config.quoteRateLimit;
// The device and its task types, read from our own files (D41): the template's `order` check names the robot, the
// configuration's scope rule lists the tasks (for the DOBOT CR3A: dobot_cr3a, joint_waypoints|repeatability).
const templateDoc = JSON.parse(readFileSync(join(dirname(configFile), String(config.template)), 'utf8'));
const orderCheck = (templateDoc.checks ?? []).find((c: { id?: string }) => c.id === 'order');
const robot: string = orderCheck?.schema?.properties?.manifest?.properties?.task?.properties?.robot?.const ?? '';
const tasks: string[] = (/^\^\((.+)\)\$$/.exec(String(config.scope?.task?.pattern ?? ''))?.[1] ?? '').split('|').filter(Boolean);
if (!/^[a-z][a-z0-9_]{0,31}$/.test(robot) || !tasks.length) throw new Error(`no robot or task types in ${configFile}`);
config.inbox = {
  approve: 'manual',                                           // every proposal waits for the operator (D30's rule)
  approveAuth: { kind: 'bearer', env: 'INBOX_APPROVERS' },
  offers: tasks.map((t) => ({ id: `${robot}.${t}` })),
};
// D43: public terms only. Since T-207 (Crow, 2026-12-11) a buyer's quote may ask for a private deal, and Crow's own
// buyer tools ask for one first; the adapter grants it unless its configuration says `disclosure: "public"`. A private
// deal seals the deliverable, so our job API finds no order in the funded terms and refuses the start, and the buyer's
// payment waits for deliverBy. With "public", the adapter answers 400 to such an ask, and Crow's buyer tools ask again
// for public terms. A Crow from before T-207 (17ab3bcf, b2186768) offers public terms only and refuses the field.
const { FILE_KEYS } = await import(pathToFileURL(join(CROW, 'examples/seller-adapter-core.ts')).href);
if (!Array.isArray(FILE_KEYS)) throw new Error(`${CROW}'s seller adapter lists no FILE_KEYS: nothing written`);
const publicOnly = FILE_KEYS.includes('disclosure');
if (publicOnly) config.disclosure = 'public';
writeFileSync(join(src, 'seller.json'), `${JSON.stringify(config, null, 2)}\n`);
copyFileSync(join(dirname(configFile), String(config.template)), join(src, String(config.template)));

// 3. Crow's own bundle, address rules and Wrangler configuration.
const made = S.bundleFrom(join(src, 'seller.json'), {
  name: process.env.SELLER_NAME || 'roaas-cr3a', offerId: robot, owner: need('SELLER_OWNER').toLowerCase(), payout: need('SELLER_PAYOUT').toLowerCase(),
  access: 'credential', quotesPerDay: Number(process.env.QUOTES_PER_DAY || 20),
});
const where = S.addressOf(need('SELLER_HOST'), false);
if (!where.workersDev && !process.env.ALLOW_CUSTOM_HOST) throw new Error(`${where.host} is not a workers.dev address`);
const operators = need('CROW_OPERATORS').split(',').map((s) => s.trim()).filter(Boolean);
const wrangler = S.wranglerConfigFor({ ...where, account: need('CLOUDFLARE_ACCOUNT_ID'), operators });
// Our job API is a Worker on the same workers.dev subdomain. Without this flag, a Worker's fetch to another Worker on
// its own zone is refused (Cloudflare error 1042); Crow's configuration does not set it. Not Crow's default.
if ((process.env.STRICT_PUBLIC_FETCH ?? '1') === '1') wrangler.compatibility_flags = [...wrangler.compatibility_flags, 'global_fetch_strictly_public'];

const cf = join(out, 'cloudflare');
mkdirSync(cf, { recursive: true });
writeFileSync(join(cf, S.CF_FILES.worker), body);
writeFileSync(join(cf, S.CF_FILES.bundle), `${JSON.stringify(made.bundle, null, 2)}\n`);
writeFileSync(join(cf, S.CF_FILES.config), `${JSON.stringify(wrangler, null, 2)}\n`);
writeFileSync(join(out, 'prepared.json'), `${JSON.stringify({
  worker: where.name, url: where.url, workerSha256: sha, ...(patched || journalPatched ? { patchedSha256: bodySha, patches: [...(patched ? ['PATCH_INBOX_FETCH'] : []), ...(journalPatched ? ['PATCH_INBOX_JOURNAL'] : [])] } : {}), configSha256: made.configSha256, dropped: made.dropped,
  disclosure: publicOnly ? 'public (set by us, D43)' : 'public (this Crow offers no other)',
  secrets: ['HOLDBACK_KEY', ...made.credentialVars], wranglerVersion: S.WRANGLER_VERSION,
}, null, 2)}\n`);
console.log(JSON.stringify({ prepared: cf, worker: where.name, url: where.url, workerSha256: sha, ...(patched || journalPatched ? { patchedSha256: bodySha, patches: [...(patched ? ['PATCH_INBOX_FETCH'] : []), ...(journalPatched ? ['PATCH_INBOX_JOURNAL'] : [])] } : {}), configSha256: made.configSha256,
  secrets: ['HOLDBACK_KEY', ...made.credentialVars] }));
