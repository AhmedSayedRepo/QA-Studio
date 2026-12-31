// claude-phone — the last test run in Claude on the phone, with the PC off.
//
//   POST /claude-phone      — the app, with the signed-in user's own token:
//        {action: "connect"}     turns it on; returns a new key, once
//        {action: "save", run}   stores the summary of the last run
//        {action: "disconnect"}  deletes the key and the summary
//   POST /claude-phone/mcp  — Claude, with that key as the bearer token. Read
//        only (mcp.ts), and only the row the key belongs to.
//
// Users are taken from the verified token or the key, never from the body.
//
// Deploy: supabase functions deploy claude-phone --no-verify-jwt
// (Claude's key is not a JWT. Both ways in are checked here.)
import { createClient } from "npm:@supabase/supabase-js@2.121.0";
import { answer, validRun } from "./mcp.ts";

const MAX_BYTES = 1_000_000;
const KEY = /^qas_[0-9a-f]{64}$/;

function json(body: unknown, status = 200, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), {
    status, headers: { "Content-Type": "application/json", "Cache-Control": "no-store", ...headers },
  });
}

const hex = (bytes: Uint8Array) => [...bytes].map((b) => b.toString(16).padStart(2, "0")).join("");
const sha256 = async (s: string) =>
  hex(new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(s))));

/** The body as JSON; undefined when it is too large or not JSON. */
async function read(req: Request): Promise<any> {
  if (Number(req.headers.get("content-length") ?? 0) > MAX_BYTES) return undefined;
  const text = await req.text();
  if (new TextEncoder().encode(text).length > MAX_BYTES) return undefined;
  try {
    return JSON.parse(text);
  } catch {
    return undefined;
  }
}

/** Same rule as the app: not suspended or expired, and may open Automation. */
async function allowed(admin: any, user: any): Promise<boolean> {
  if (user.banned_until && Date.parse(user.banned_until) > Date.now()) return false;
  const caps = user.app_metadata?.caps;
  if (Array.isArray(caps) && !caps.includes("nav.automation")) return false;
  const { data, error } = await admin.from("user_lifecycle")
    .select("status,access_expires_at").eq("user_id", user.id).maybeSingle();
  if (error) return false;
  return !data || (data.status === "active" && (!data.access_expires_at || Date.parse(data.access_expires_at) > Date.now()));
}

async function mcp(req: Request, admin: any, token: string): Promise<Response> {
  const denied = json({ error: "Invalid key. Connect again from QA Studio's Settings." }, 401, { "WWW-Authenticate": "Bearer" });
  if (!KEY.test(token)) return denied;
  if (req.method !== "POST") return json({ error: "Method not allowed." }, 405, { Allow: "POST" });
  const { data: row, error } = await admin.from("claude_phone")
    .select("user_id,run,uploaded_at").eq("key_hash", await sha256(token)).maybeSingle();
  if (error) return json({ error: "Try again later." }, 503);
  if (!row) return denied;
  const { data: who, error: whoError } = await admin.auth.admin.getUserById(row.user_id);
  if (whoError || !who?.user || !await allowed(admin, who.user)) return denied;
  const message = await read(req);
  if (message === undefined) return json({ jsonrpc: "2.0", id: null, error: { code: -32700, message: "Parse error" } }, 400);
  await admin.from("claude_phone").update({ last_used_at: new Date().toISOString() }).eq("user_id", row.user_id);
  const reply = answer(message, row);
  return reply ? json(reply) : new Response(null, { status: 202 });
}

async function app(req: Request, admin: any, token: string): Promise<Response> {
  if (req.method !== "POST") return json({ error: "Method not allowed." }, 405, { Allow: "POST" });
  const { data: who, error: whoError } = token ? await admin.auth.getUser(token) : { data: null, error: true };
  if (whoError || !who?.user) return json({ error: "Invalid or expired token." }, 401);
  const id = who.user.id;
  const body = await read(req);
  const table = admin.from("claude_phone");
  // Turning it off always works, also for an account that lost the permission.
  if (body?.action === "disconnect") {
    const { error } = await table.delete().eq("user_id", id);
    return error ? json({ error: "Couldn't delete it. Try again." }, 500) : json({ ok: true });
  }
  if (!await allowed(admin, who.user)) return json({ error: "This account doesn't have permission for that." }, 403);
  if (body?.action === "connect") {
    const key = "qas_" + hex(crypto.getRandomValues(new Uint8Array(32)));
    const { error } = await table.upsert({ user_id: id, key_hash: await sha256(key), created_at: new Date().toISOString(),
      last_used_at: null });
    return error ? json({ error: "Couldn't connect. Try again." }, 500) : json({ ok: true, key });
  }
  if (body?.action === "save") {
    if (!validRun(body.run)) return json({ error: "Invalid run." }, 400);
    const { data, error } = await table.update({ run: body.run, uploaded_at: new Date().toISOString() })
      .eq("user_id", id).select("user_id");
    if (error) return json({ error: "Couldn't save the run." }, 500);
    return data.length ? json({ ok: true }) : json({ error: "Not connected." }, 409);
  }
  return json({ error: "Unknown action." }, 400);
}

Deno.serve(async (req: Request) => {
  const admin = createClient(Deno.env.get("SUPABASE_URL")!, Deno.env.get("SUPABASE_SERVICE_ROLE_KEY")!, {
    auth: { autoRefreshToken: false, persistSession: false },
  });
  const token = (req.headers.get("Authorization") ?? "").replace(/^Bearer\s+/i, "").trim();
  try {
    return new URL(req.url).pathname.replace(/\/+$/, "").endsWith("/mcp") ? await mcp(req, admin, token) : await app(req, admin, token);
  } catch (e) {
    console.error("claude-phone:", (e as Error)?.name);
    return json({ error: "Something went wrong." }, 500);
  }
});
