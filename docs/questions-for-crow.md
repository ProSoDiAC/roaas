# Questions for Crow (Rafael)

Open questions for the Crow team. When an answer arrives, fill in **Answer** and **Date**, set **Status**
to `answered`, and note in `decisions.md` any decision it changes.

Status values: `open`, `asked`, `answered`, `dropped`.

---

## Q1. Hosting the ROaaS seller adapter

- **Question:** Can Crow host the ROaaS seller adapter as a hosted seller (ADR-0037)?
  - Which slug should we use, for example `crow.direct/agents/roaas`?
  - What configuration do you need from us (deal template, terms rules, job API URLs, payout address)?
  - Can the selling key stay with us through `CROW_SIGNER_URL`, or must it be a Worker secret in your
    account?
- **Why:** The whole deployment plan assumes this (decision D3). The fallback is our own Cloudflare Worker.
- **Note (2026-12-01):** Crow's pilot ran its seller tool on the robot PC itself, not hosted (D26). Hosting is
  still the plan for ROaaS; the configuration files are ready with the real URL and prices (D23, D25).
- **Status:** answered: no hosting by Crow; we run Crow's own seller Worker on our account (D33)
- **Answer:** What we will send once our Worker is deployed: `crow/seller.json` and `crow/template.json` (with the job API's URL filled in), and the value of `ROAAS_JOB_API_KEY` through a private channel. The payout address is left out, so payments go to the signing key, unless we give one. The configuration was tested with Crow's own `seller-adapter.ts --sim` against our Worker: deal Released (D20).
  **Rafa (2026-12-03):** "install the Crow Seller on your Cloudflare": Crow's own seller Worker (T-478,
  `site/seller-worker.mjs`), deployed by the seller, so a deal never depends on Crow's own services. Done as D33,
  from GitHub Actions.
- **Date:** 2026-12-03

## Q2. When will `signature_valid` be built?

- **Question:** ADR-0045 (proposed 2026-11-25) uses our kit's manifest as its worked example. When will
  the adjudicators run this check?
- **Why:** With it, the ECDSA signature is verified before payment, not only by the buyer afterwards. We
  will shape our delivery for it from the start.
- **Status:** answered
- **Answer:** Implemented in the repository at commit `423ffcd` (packages/judgment/src/checks/signature-valid.ts), documented in site/ref/checks.txt, together with `equal_lengths`, `monotonic_column` and `passes_through`. ROaaS uses it (decision D19); Crow's own check-delivery.ts verifies our signature. **Confirmed on 2026-11-30 from the testnet itself:** the three Sepolia adjudicators (`demo-adjudicator-a/b/c`, `GET https://api.crow.direct/v1/adjudicators`) list in `checkKinds` every kind our templates use: `json_schema`, `signature_valid`, `equal_lengths`, `monotonic_column`, `hidden_characters_max` (and `passes_through`).
- **Date:** 2026-11-25; testnet confirmed 2026-11-30

## Q3. Delivery size above 1 MiB

- **Question:** Can `limits.maxCiphertextBytes` be raised for us, or will deliveries with several files or
  large attachments be supported?
  - Our plan in the meantime: a delivery of at most 1 MiB that holds the signed manifest, a summary and a
    downsampled preview, plus a link, a decryption key and a hash for the full 125 Hz telemetry stored by us.
  - Is that pattern acceptable to Crow?
- **Why:** Telemetry is about 16.5 KB/s (gzip + base64), so 1 MiB holds only about 60 s at full rate
  (decision D14).
- **Sharpened (2026-11-30, Crow D108):** besides `maxCiphertextBytes`, discovery now states
  `maxJudgedPlaintextBytes`: judgment reads at most 1,048,576 bytes of plaintext (also counted as UTF-16 units
  once normalized); the content store keeps up to 10 MiB. Raising the judged limit is "a bound, raised when a
  measured need appears". Our deliveries stay under 1,000,000 bytes, and the lab checks it before upload.
- **Measured (2026-12-01, D26):** the pilot's 22 s run made a 153,927-byte delivery (about 6.9 KB/s with gzip),
  so the pilot's format fits about 150 s in 1 MiB.
- **Status:** answered
- **Answer:** The pattern is fine. Crow's buyer checks the waypoints on the telemetry it receives, so the
  delivered part must cover the whole run. Ours does: the signed preview runs from the first sample to the last,
  with at most 500 ms between samples (`MAX_PREVIEW_STEP_MS`) and up to 10,000 samples.
- **Date:** 2026-12-02

## Q4. Passing the refusal reason through at quote time

- **Question:** When our job API refuses a quote (for example a joint outside the envelope, or the robot
  offline), can the adapter pass a short reason to the buyer instead of only the status code?
- **Why:** Today the buyer agent cannot tell what to fix. The workaround is a public `validate` endpoint. Since
  D30 it matters more: a price proposal waiting for the operator also reaches the buyer as a bare 502; the
  workaround is the public `GET /api/proposals/<orderSha256>`. Passing our `Retry-After` through would help too.
- **Status:** open
- **Answer:**
- **Date:**

## Q5. Scope types for waypoints

- **Question:** Adapter `scope` fields accept only `string`, `strings` and `integer`. Will lists of numbers
  (or decimals) be supported? If not, which encoding do you recommend for a list of 6-joint waypoints in
  degrees: a canonical JSON string, or integers in millidegrees?
- **Why:** It decides the buyer-facing task format and the pattern rules.
- **Status:** answered
- **Answer:** No lists of numbers or decimals are planned in scope rules: signed terms carry no decimal numbers so
  that every party computes the same hash. Two encodings work:
  - the whole order as one compact JSON string (`orderText`) with its SHA-256 (`orderSha256`), which we already use
    and Crow's buyer sends us (decimals in degrees are fine inside the string, because it is hashed as text);
  - integers in millidegrees for anything a check compares as numbers (`passes_through` takes integer waypoints and
    an integer tolerance, so millidegrees is the encoding if we later check the buyer's exact path, Q11).
- **Date:** 2026-12-03

## Q6. Allowed media types

- **Question:** Which delivery media types are allowed? Is `application/json` the right choice for one
  episode document?
- **Why:** Problem type `mime_not_allowed`; the allow-list is not documented.
- **Status:** answered
- **Answer:** `text/csv`, `application/json`, `text/plain` and `text/markdown`. Anything else is refused with
  `mime_not_allowed`. `application/json` is the right choice for one episode document.
- **Date:** 2026-12-03

## Q7. What the adjudicators keep

- **Question:** How long do the adjudicators, and the operators' ciphertext store, keep a delivery? Who can
  read it later?
- **Why:** It decides what we may put in a delivery (privacy, decision D7).
- **Status:** answered
- **Answer:** The ciphertext is stored by Crow's operators at a public address, but only holders of the sealed keys
  can decrypt it: the buyer and the three adjudicators named in the deal. The adjudicators can read a delivery as
  soon as it is delivered. Crow publishes no retention period for the ciphertext store or for what adjudicators
  keep (and the test service may be reset), so assume the buyer and the three adjudicators can keep anything in a
  delivery indefinitely. On testnet, the terms and the judgment record (pass/fail and a short detail per check) are
  public. Keeping `raw.bin` in the lab and delivering a hash-bound preview fits well; note that the link and
  decryption key to the full telemetry inside the delivery also give those same four parties access to it.
- **Date:** 2026-12-03

## Q8. Seller-side cancellation after funding

- **Question:** If the robot breaks after a deal is funded, can the seller cancel with a full refund to the
  buyer, fee included, without the buyer's co-signature? Today we can only sign a refund and wait, or let
  `deliverBy` pass.
- **Why:** It decides the operator's "reject" action and the deadlines we quote.
- **Status:** answered
- **Answer:** Not on our own today; the contract has no seller-only cancel. Two ways out:
  - sign a full refund (mutual settlement) using Crow's seller tool and have the buyer co-sign; once both sign, the
    buyer gets back both the price and the adjudication fee;
  - do nothing until `deliverBy`: Crow's operators send the refund themselves a minute or two after the deadline,
    returning both the price and the fee with no signature needed from either party.
  Shorter delivery windows make the second path faster at the cost of less time to run. A seller-only cancel
  requires a contract change; noted by Crow, not planned yet.
- **Date:** 2026-12-03

## Q9. Discovery

- **Question:** How do buyer agents find hosted sellers? Is there a listing, or only the card page? Is
  `card.schema.json` stable?
- **Why:** Offer templates must be published where agents look.
- **Status:** answered (from Crow's repository)
- **Answer:** There is no listing. A buyer reads the seller's card on the seller's own site: a `crow-agent` JSON
  (schema https://crow.direct/card.schema.json) in the page and as `agent.json` beside it, with `seller`, the
  offers and `intake.encryptionPublicKey` (x25519). Since ADR-0057 (live on the testnet operators on 2026-12-02,
  schema 0.16) the buyer seals a proposal to that key and posts it to the operators' request inbox
  (`POST /v1/requests`), addressed to the seller's address. The seller lists it with a read token signed by that
  address (`GET /v1/requests`, notice `request.received` on `/v1/events`) and answers with an ordinary offer whose
  nonce is the request ID, or stays silent. Rafa (2026-12-02): "the only thing I need is an address where you
  have a catalogue of the robot actions".
- **Date:** 2026-12-02

## Q10. From testnet to real use (later)

- **Question:** What would a real-value setup require: club membership, mandates, adjudicators, contract
  audit status?
- **Why:** For planning only. ROaaS stays on testnet until the lab decides otherwise (decision D2).
- **Status:** answered
- **Answer:** Not available yet, and nothing to do on our side now. Before real money, the contracts need an
  independent audit (none done yet) and Crow has its own decision gate for a mainnet launch. Clubs, mandates and
  adjudicators will work the same way as on testnet; Crow will notify well ahead of time.
- **Date:** 2026-12-03

## Q11. Checks that depend on the deal

- **Question:** A hosted seller's deal checks come from a static template, plus `termsRules` and `{{scope}}`
  placeholders. A placeholder can insert a scope value as a whole value or as text, but it cannot compute
  anything with it (for example "waypoint ± 1°"). Could the seller API's `quote` answer return extra checks
  for that one deal? Or could placeholders accept numeric lists?
- **Why:** Today a check can pin the buyer's exact order text (`const "{{order}}"`), but it cannot check each
  arrival against its own waypoint. That check stays seller-declared (covered by the signature) and is
  verified by the buyer offline.
- **Status:** answered
- **Answer:** `passes_through` now exists and checks a series against waypoints in the terms. To use it with the BUYER's waypoints, the hosted adapter would need per-deal integer lists: a scope rule type such as a list of integer lists (millidegrees), filled by a whole `{{waypointsMdeg}}` placeholder, or extra checks returned by our `quote`. Ask which Crow prefers.
  **Crow (2026-12-02):** yes, Crow's checks include `passes_through`, so the exact path of each deal can go in
  its terms. With the request inbox (ADR-0057) the buyer's sealed proposal carries its own terms and checks, so
  the path can arrive with the request; the seller checks it against the order before offering.
- **Date:** 2026-11-25; answered 2026-12-02

## Q12. Telling a real arm from the simulator

- **Question:** The pilot bridge's checks read `recorder.target_host` and refuse a simulator address
  (`127.0.0.1`, `localhost`, `::1`). ROaaS manifest 0.6 removed `target_host` for privacy (D7). Should we keep
  it (a private LAN address such as `192.168.5.1` reveals little), or replace it with an explicit signed
  field such as `recorder.simulator: false`?
- **Why:** It decides whether ROaaS deliveries can pass the same check as the pilot.
- **Measured (2026-12-01, D26):** the pilot's `target-host` check passed on the real arm with `robot_host`
  `192.168.5.1`, so the address-based check works when the bridge is configured right. Our templates use
  `recorder.simulator` instead (D19), which does not depend on the address the lab types.
- **Status:** answered
- **Answer:** ROaaS manifests carry a signed `recorder.simulator` (true only for a robot on the lab PC itself) and our checks require it to be false (true in rehearsal terms). Ask whether Crow is fine with this instead of `target_host`.
  **Crow (2026-12-02):** a `recorder.simulator` flag in the signed manifest is fine. Like the address, it is the
  lab's own claim, and it is simpler to check.
- **Date:** 2026-11-25; answered 2026-12-02

## Q13. Retry when the seller API asks to wait

- **Question:** When our `sellerApi` answers a quote with **503 and `Retry-After`** (a proposed price waiting for
  our operator, D30), the adapter marks an inbox request ignored for good ("the seller could not price this scope",
  502). Could it retry such a request on later polls until it expires?
- **Why:** Our operator would then approve a proposal once, by email (D30), and `floor` mode would offer at the
  accepted price. Today a proposal must be approved on the Worker's `/inbox` page (D33).
- **Status:** answered
- **Answer:** Not today: when our quote answers 503 with `Retry-After` for an inbox request, the seller tool marks
  the request ignored for good and does not poll it again. Use manual approval on the Worker's `/inbox` page for
  now, which is also what Crow's first test uses (Crow's buyer proposes 199 tUSDC and we approve it on `/inbox`).
  Retrying until expiry has been noted as a feature request (would enable email approval).
- **Done in Crow (T-672, `382e49dd`, 2026-12-03; checked at `b2186768`, D36):** when our quote answers **503 or 429**
  to an inbox request, the seller tool now asks again after `Retry-After` (10 to 900 s, 30 s without the header), at
  most 5 times while the request lasts, then ignores it. Our job API sends `Retry-After: 900` on every 503 (D36). Not
  in `17ab3bcf`: it applies once the pin moves. In production since 2026-12-19 (Crow `527059fc`, D46).
- **Date:** 2026-12-03 (Crow's change seen 2026-12-07)

## Q14. Crow's seller Worker on the Workers Free plan

- **Question:** Did T-478 measure the seller Worker's CPU time per request against the Free plan's 10 ms (an
  ECDSA signature in JavaScript may need more)? Has error 1042 (a Worker calling another Worker on the same
  `workers.dev` subdomain) come up? Our configuration adds `global_fetch_strictly_public`. Which Crow commit should
  we pin (we pin `17ab3bcf`)?
- **Why:** Our seller Worker calls our job API on the same subdomain, on the free plan (D33).
- **Status:** asked (partial answer)
- **Answer:** **CPU time:** not measured on Cloudflare when built (only size was measured). Cloudflare's Free plan
  limit is 10 ms of CPU time per request (Durable Objects share the same per-request limit); waiting on the network
  does not count, and an occasional overrun is tolerated. Measured on an Apple M1 Pro laptop: one signature takes
  about 1 ms, and verifying a signature about 0.25 ms *(rest of answer truncated: remaining CPU note, error 1042,
  and commit to pin still pending)*.
- **Pin (2026-12-07, D36):** still asked. Since T-680 (`b3c601ed`, 2026-12-04) the Worker file and its pin are no
  longer in git: Crow's `pnpm build` writes them. Our build of `b2186768` is byte-identical to the file crow.direct
  serves (SHA-256 `70021d52…e092`), so a commit is still a reproducible pin. Staging moves to `b2186768`; production
  stays at `17ab3bcf` until after the 2026-12-09 tests.
- **Pin (2026-12-19, D46):** Rafa pointed us at `527059fc` (Crow main, with his Q15 fixes and sealed notes); all four
  of our seller Workers pin it (Worker file `dba9ac03…a558`, byte-identical to crow.direct's).
- **Measured (2026-12-03, D34):** our staging seller Worker on the Free plan signed an offer and saw a deal to
  Released with no CPU-limit error (approval to signed offer 2.8 s, mostly network), and called our job API on the
  same `workers.dev` subdomain with no error 1042.
- **Date:** 2026-12-03 (partial)

## Q15. Crow's seller Worker cannot use the request inbox on Cloudflare

- **Report:** two problems in `site/seller-worker.mjs` (Crow `17ab3bcf`, unchanged on main at `c99152a6`) when it
  runs on Cloudflare, found with our staging Worker on Sepolia (D34) and its live log:
  1. **The inbox is never read.** `InboxReader` (`examples/seller-inbox.ts`) returns the global `fetch` from the
     getter `get get()` and calls it as `this.get(url)`. Cloudflare refuses a `fetch` called on another object, so
     every poll logs "The inbox at api.crow.direct: Illegal invocation: function called with incorrect `this`
     reference" (and the same for api2). Node accepts it, so Crow's simulator does not show it. One-line fix:
     `return this.o.fetch ?? ((...a) => fetch(...a));` (or `fetch.bind(globalThis)`). With that line patched, our
     staging deal went Released through the inbox on 2026-12-03: request held 8 s after posting, approval to offer
     2.8 s, nonce = request ID, Released 90 s after the proposal.
  2. **The inbox journal is not stored.** `journalStore` (`apps/hosted-sellers/src/worker.ts`, used by
     `apps/own-seller`) stores `deals`, `quotes` and `mandatesSeen` in the Durable Object, but not `journal.inbox`.
     The Durable Object restarts about every 50 s when idle, so after each restart the Worker reads every unexpired
     request again and prices it again: an approved or declined request comes back (pending again while the lab is
     online, otherwise ignored), `/requests` loses its history, and an approved request could be approved twice.
- **Ask:** a fix for both, and the commit to pin. Until then both our Workers (staging and, since 2026-12-03,
  production) carry the one-line fix of (1) (`PATCH_INBOX_FETCH`).
- **Status:** fixed by Crow (`34531262`, 2026-12-19); our patches gone (D46)
- **Still open on Crow's main at `b2186768` (2026-12-05, checked 2026-12-07):** both problems. `InboxReader` still
  returns the global `fetch` from `get get()`, and `journalStore` (`apps/hosted-sellers/src/worker.ts`) still keeps no
  `journal.inbox`. Since T-672 the inbox journal also holds a request's retry state (`waiting`, `attempts`,
  `retryAt`), which a restart loses too. Our patch of (1) applies unchanged to the `b2186768` Worker.
- **Worse with T-666 (staging log, 2026-12-07, D36):** a request our lab refuses (a 422 with a reason) is read again
  after each restart (about every 50 s when idle), refused again, and the buyer is sent the sealed decline again,
  until the request expires. The `DECLINES_PER_DAY` cap is counted in `journal.inbox`, which the restart loses. Each
  restart also prices every answered request again, Released ones included: one request that stays in the inbox
  makes about 72 quotes an hour.
- **Our workaround (D37, 2026-12-07):** both our Workers patch `journalStore` to store `journal.inbox` (keys
  `inbox:<request id>`) and load it back (`PATCH_INBOX_JOURNAL`), until Crow's fix. Tested on staging at `b2186768`
  and `17ab3bcf`; in production since 2026-12-07. Please tell us the key names your fix uses, so the switch keeps the
  requests already answered.
- **Still open at `cea63db9` (2026-12-14, checked 2026-12-15, D43):** both problems; `examples/seller-inbox.ts` and
  `journalStore` are unchanged since `f3023aeb`. Both of our patches apply to that commit's Worker (`ac73276c…`).
- **Still open at `dd375116` (2026-12-17, checked the same day, D45):** both problems. `seller-inbox.ts` now reads
  every page of the inbox (crow#1254) but still calls `this.get(url)`; both of our patches apply to that commit's
  Worker (`958f6cbb…`).
- **Answer:** Rafa, 2026-12-19 (with our report of 2026-12-18): fixed. `34531262` ("A seller's Worker reads its
  inbox, and remembers what it answered"): `InboxReader` keeps `this.get = (...a) => (o.fetch ?? fetch)(...a)`, and
  `journalStore` stores `journal.inbox` under `inbox:<request id>`, the same keys as our D37 patch, and deletes the
  entries the adapter drops (24 h after a request's expiry). A request whose offer exists is marked offered, not
  priced again. Checked on staging (CR3A and drone, Released on Sepolia; the entries survive restarts) and moved to
  production on 2026-12-19, without our patches (D46).
- **Date:** 2026-12-19
