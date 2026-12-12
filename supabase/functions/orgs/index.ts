// orgs — Supabase Edge Function: organization directory + super-admin CRUD.
//
//   * SuperAdmin (app_metadata.role in {SuperAdmin, Admin}) — create / edit /
//     delete orgs, and read the full directory (incl. contact details).
//   * OrgManager — may READ only their OWN org (id + name, for display).
//
// Runs server-side with the service_role key (never shipped in the app). THIS
// FUNCTION IS THE SECURITY BOUNDARY. Deploy: supabase functions deploy orgs --no-verify-jwt

import { createClient } from "https://esm.sh/@supabase/supabase-js@2";

const CORS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": "authorization, content-type, apikey",
  "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
};
const SUPER_ROLES = ["SuperAdmin", "Admin"];

type AppUser = { app_metadata?: Record<string, unknown> };

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { ...CORS, "Content-Type": "application/json" } });
}
function roleOf(u: AppUser) {
  const role = u.app_metadata?.role;
  return typeof role === "string" ? role : "Viewer";
}
function orgOf(u: AppUser) {
  const orgId = u.app_metadata?.org_id;
  return typeof orgId === "string" ? orgId : "";
}
const isSuper = (role: string) => SUPER_ROLES.includes(role);

// A soft-revoked account has an explicit, empty capability list (Users screen
// "Revoke access"). Such an account holds no administrative authority, whatever
// its role still says.
function isRevoked(u: any): boolean {
  const caps = u?.app_metadata?.caps;
  return Array.isArray(caps) && caps.length === 0;
}

// Same lifecycle gate as tenant-admin and ai-usage: a suspended account, or one
// whose access has expired, may not act through this function.
async function isActive(admin: any, userId: string): Promise<boolean> {
  const { data, error } = await admin.from("user_lifecycle")
    .select("status,access_expires_at").eq("user_id", userId).maybeSingle();
  if (error || !data) return true; // legacy accounts are admitted until lifecycle backfill runs
  return data.status === "active" && (!data.access_expires_at || Date.parse(data.access_expires_at) > Date.now());
}

Deno.serve(async (req) => {
  if (req.method === "OPTIONS") return new Response("ok", { headers: CORS });

  const url = Deno.env.get("SUPABASE_URL")!;
  const serviceKey = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY")!;
  const anonKey = Deno.env.get("SUPABASE_ANON_KEY")!;

  const token = (req.headers.get("Authorization") || "").replace(/^Bearer\s+/i, "").trim();
  if (!token) return json({ error: "Missing access token." }, 401);
  const caller = createClient(url, anonKey);
  const { data: who, error: whoErr } = await caller.auth.getUser(token);
  if (whoErr || !who || !who.user) return json({ error: "Invalid or expired token." }, 401);

  const callerRole = roleOf(who.user);
  const callerOrg = orgOf(who.user);
  const callerIsSuper = isSuper(callerRole);
  const callerIsManager = callerRole === "OrgManager";
  if ((!callerIsSuper && !callerIsManager) || isRevoked(who.user)) return json({ error: "Admins only." }, 403);

  const admin = createClient(url, serviceKey, { auth: { autoRefreshToken: false, persistSession: false } });
  if (!await isActive(admin, who.user.id)) return json({ error: "Your account is suspended or expired." }, 403);

  try {
    if (req.method === "GET") {
      // Manager: only their own org (name for display). Super: the whole directory.
      if (callerIsManager) {
        if (!callerOrg) return json({ orgs: [] });
        const { data, error } = await admin.from("orgs").select("id,name").eq("id", callerOrg);
        if (error) return json({ error: error.message }, 500);
        return json({ orgs: data || [] });
      }
      const { data, error } = await admin.from("orgs")
        .select("id,name,contact_name,contact_email,contact_phone,created_at").order("name");
      if (error) return json({ error: error.message }, 500);
      return json({ orgs: data || [] });
    }

    if (req.method === "POST") {
      if (!callerIsSuper) return json({ error: "Only a super admin can manage organizations." }, 403);
      const body = await req.json().catch(() => ({}));
      const op = (body.op || "upsert").toString();

      if (op === "delete") {
        const id = (body.id || "").toString().trim();
        if (!id) return json({ error: "Organization id is required." }, 400);
        // Block deletion while users are still assigned to this org.
        // Check every page of users, not just the first 1000.
        let inUse = 0;
        for (let page = 1; page <= 1000; page++) {
          const { data: list, error: lErr } = await admin.auth.admin.listUsers({ page, perPage: 1000 });
          if (lErr) return json({ error: lErr.message }, 500);
          const users = list.users || [];
          inUse += users.filter((u) => {
            const am = (u.app_metadata) || {};
            return (typeof am.org_id === "string" ? am.org_id : "") === id;
          }).length;
          if (users.length < 1000) break;
        }
        if (inUse > 0) {
          return json({ error: inUse + " user(s) are still in this organization. Reassign them first." }, 409);
        }
        const { error } = await admin.from("orgs").delete().eq("id", id);
        if (error) return json({ error: error.message }, 500);
        return json({ ok: true, id, deleted: true });
      }

      // Upsert (create or edit). New organizations automatically inherit the
      // creating SuperAdmin's platform sender. This is an organisation default,
      // not a UI action: saving sender values for that org later materializes a
      // local override through org-settings.
      const id = (body.id || "").toString().trim();
      const name = (body.name || "").toString().trim();
      if (!id) return json({ error: "Organization id is required." }, 400);
      if (!name) return json({ error: "Organization name is required." }, 400);
      const { data: existing, error: existingError } = await admin
        .from("orgs").select("id").eq("id", id).maybeSingle();
      if (existingError) return json({ error: existingError.message }, 500);
      const row = {
        id,
        name,
        contact_name: (body.contact_name || "").toString().trim() || null,
        contact_email: (body.contact_email || "").toString().trim() || null,
        contact_phone: (body.contact_phone || "").toString().trim() || null,
        updated_at: new Date().toISOString(),
      };
      const { error } = await admin.from("orgs").upsert(row, { onConflict: "id" });
      if (error) return json({ error: error.message }, 500);
      let senderInherited = false;
      if (!existing && callerOrg && callerOrg !== id) {
        const { error: inheritError } = await admin.rpc("inherit_org_email_settings", {
          p_org_id: id, p_source_org_id: callerOrg, p_actor_id: who.user.id,
        });
        if (inheritError) {
          // Keep organization creation successful even if the optional default
          // could not be saved; the caller can retry after backend setup.
          return json({ ok: true, id, name, sender_inherited: false,
                        sender_inherit_warning: inheritError.message });
        }
        senderInherited = true;
      }
      return json({ ok: true, id, name, sender_inherited: senderInherited });
    }

    return json({ error: "Method not allowed." }, 405);
  } catch (e) {
    return json({ error: String(e) }, 500);
  }
});
