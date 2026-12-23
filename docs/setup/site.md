# The public site

The Worker serves a small static site from `cloud/public/` (Workers static assets), next to the JSON API:

| Path | Page |
| --- | --- |
| `/` | Catalog: one card per robot, how a run works, how to get access |
| `/inbox/` | The operator's inbox (D48): buyers' requests and sealed messages, behind the seller's approval credential; not linked from the other pages, `noindex` |
| `/robots/dobot_cr3a/` | The CR3A: live status, price calculator, joint limits, its last verified run, an order check |

- **Live data.** `assets/site.js` reads `/api/status` (status, queue; refreshed every 30 s while the tab is visible)
  and `/api/offers` (prices, delivery window, firmware, joint limits, task maxima). The order check posts to
  `/api/validate`, which the lab PC answers with the robot's own rules. The HTML carries the last known values,
  so the pages read fine without JavaScript or when the API is down.
- **Design:** variant D of the renders (showroom layout in the lab-instrument colours). It was chosen by the user
  on 2026-12-02.
  - **Colours:** in oklch, every text pair at least 4.5:1.
  - **Type:** Bricolage Grotesque, Inter and JetBrains Mono, self-hosted under `assets/fonts/` with their OFL
    licences, so no visitor's address goes to a font CDN.
- **Security.** No inline scripts or styles, so `_headers` sets a strict Content-Security-Policy (`'self'`
  only), plus `nosniff`, a referrer policy, a permissions policy and `frame-ancestors 'none'`.
- **Motion.** A short entrance and a view transition of the robot's photo between the catalog and the robot page.
  Both run only when the visitor has not asked for reduced motion.
- **The robot image** (`assets/img/cr3a.png`, cropped to the arm) is a product render of the DOBOT CR3A supplied by
  the user. A photo of the lab's own arm can replace it: same file name, any size. Update `width`/`height` in the
  two pages and the `aspect-ratio` in `site.css` if its proportions change.
- **Not yet:**
  - signing in and ordering from the site (orders go through Crow, by invitation, D27);
  - the automatic-run speed cap is written in the pages (75%), not read from the signed policy;
  - a page per robot is hand-written. With a second robot, generate them from the offers.
- **Check locally:** `cd cloud && npx wrangler dev`, then open `http://localhost:8787/`.
