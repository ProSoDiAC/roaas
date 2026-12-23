// ROaaS job API (Cloudflare Worker). Routes:
//   public        GET /api/status, GET /api/offers, POST /api/validate {orderText}, GET /t/<job>.enc (encrypted telemetry),
//                 GET /api/proposals/<orderSha256> (a price proposal's state, D30)
//   operator      GET|POST /p/<token> (the one-time link in a proposal's email), /r/<token> (a request from Crow's
//                 inbox, D35), /j/<token> (a funded job: approve, decline, pause the lab; D35)
//   operator      the page /inbox (public/inbox/): GET /api/inbox, POST /api/inbox/requests/<id>/approve|decline,
//                 POST /api/inbox/notes/<id>/reply|dismiss (Authorization: Bearer <INBOX_APPROVER>; D48)
//   Crow adapter  POST /api/crow/quote, POST /api/crow/jobs, GET /api/crow/jobs/<id>/result   (header X-ROaaS-Key)
//   lab agent     GET /api/lab/ws (WebSocket), PUT /api/lab/jobs/<id>/telemetry|episode, GET /api/lab/jobs
//                 (Authorization: Bearer <LAB_TOKEN>)
//   anything else: the static site in public/
import { Lab } from './lab';
import { sameSecret } from './order';
import { deviceFiles } from './devices';

export { Lab };

export interface Env {
  LAB: DurableObjectNamespace<Lab>;
  ASSETS: Fetcher;
  ADAPTER_KEY?: string;
  LAB_TOKEN?: string;
  ADMIN_TOKEN?: string;      // publishes the robot's signed policy (D28, D29); held only by the administration workflow
  OPERATORS: string;
  ROBOT_ID: string;
  MAX_QUEUE: string;
  QUOTES_PER_HOUR: string;
  QUOTE_VALID_SEC: string;
  PRICING_JSON?: string;
  SKIP_HELD_CHECK?: string;
  PUBLIC_BASE?: string;
  RETENTION_DAYS?: string;
  RESEND_API_KEY?: string;
  RESEND_URL?: string;       // local tests only: where the emails go instead of Resend
  NOTES_EVERY_SEC?: string;          // how often the seller Worker is asked for new messages (default 300)
  AGENT_GONE_SEC?: string;           // how long the agent may be silent, on duty, before one email (default 300)
  NOTIFY_TO: string;
  NOTIFY_FROM: string;
  LOG_NOTIFY_BODY?: string;  // local tests only: log each notification's text, links included
  SELLER_URL?: string;       // D35: the Crow seller Worker whose /requests the operator approves by email
  INBOX_APPROVER?: string;   // D35: a credential of that Worker's INBOX_APPROVERS (a secret)
  TIMEZONE?: string;         // the times in the operator's emails (default Europe/Rome)
}

const deny = (status: number, error: string) =>
  new Response(JSON.stringify({ error }), { status, headers: { 'content-type': 'application/json' } });

export default {
  async fetch(req: Request, env: Env): Promise<Response> {
    const url = new URL(req.url);
    const p = url.pathname;
    const lab = () => env.LAB.get(env.LAB.idFromName(env.ROBOT_ID));
    const forward = (path: string) => lab().fetch(new Request(new URL(path, url.origin), req));

    if (p === '/api/status' && req.method === 'GET') return forward('/status');
    if (p === '/api/offers' && req.method === 'GET') return Response.json(deviceFiles(env.ROBOT_ID).offers);
    if (p === '/api/validate' && req.method === 'POST') return forward('/validate');
    if (/^\/api\/proposals\/[0-9a-f]{64}$/.test(p) && req.method === 'GET') return forward(p.slice(4));
    if (/^\/p\/[A-Za-z0-9_-]{43}$/.test(p) && (req.method === 'GET' || req.method === 'POST')) return forward('/proposal-link/' + p.slice(3));
    if (/^\/[rj]\/[A-Za-z0-9_-]{43}$/.test(p) && (req.method === 'GET' || req.method === 'POST')) {
      return forward((p[1] === 'r' ? '/request-link/' : '/job-link/') + p.slice(3));
    }

    if (/^\/t\/job-[0-9a-f]{24}\.enc$/.test(p) && req.method === 'GET') return forward('/file' + p);

    if (p === '/api/inbox' || p.startsWith('/api/inbox/')) {
      // The operator's page (D48): the same credential as the seller Worker's own /inbox page.
      const auth = req.headers.get('authorization') ?? '';
      if (!sameSecret(auth.startsWith('Bearer ') ? auth.slice(7) : null, env.INBOX_APPROVER)) return deny(401, 'unauthorized');
      return forward(p.slice(4));
    }

    if (p.startsWith('/api/crow/')) {
      if (!sameSecret(req.headers.get('x-roaas-key'), env.ADAPTER_KEY)) return deny(401, 'unauthorized');
      if (p === '/api/crow/quote' && req.method === 'POST') return forward('/crow/quote');
      if (p === '/api/crow/jobs' && req.method === 'POST') return forward('/crow/jobs');
      if (/^\/api\/crow\/jobs\/[A-Za-z0-9-]{1,80}\/result$/.test(p) && req.method === 'GET') return forward(p.slice(4));
      return deny(404, 'not found');
    }

    if (p === '/api/lab/policy') {
      // Publishing a policy needs the administrator's token, not the lab's; reading it, either. The policy is signed,
      // so neither token can forge one: this only keeps the lab PC from replacing it.
      const auth = req.headers.get('authorization') ?? '';
      const token = auth.startsWith('Bearer ') ? auth.slice(7) : null;
      const admin = sameSecret(token, env.ADMIN_TOKEN);
      if (req.method === 'PUT' ? !admin : !(admin || sameSecret(token, env.LAB_TOKEN))) return deny(401, 'unauthorized');
      return forward('/lab/policy');
    }

    if (p.startsWith('/api/lab/')) {
      const auth = req.headers.get('authorization') ?? '';
      if (!sameSecret(auth.startsWith('Bearer ') ? auth.slice(7) : null, env.LAB_TOKEN)) return deny(401, 'unauthorized');
      return forward(p.slice(4));
    }

    return env.ASSETS.fetch(req);
  },
} satisfies ExportedHandler<Env>;
