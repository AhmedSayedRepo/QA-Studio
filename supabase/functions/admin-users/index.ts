// admin-users — Supabase Edge Function for QA Studio's in-app user management.
//
// Two-tier admin model:
//   * SuperAdmin (app_metadata.role === "SuperAdmin", or legacy "Admin"):
//       manages ALL users across every org; assigns org_id; may set any role.
//   * OrgManager (app_metadata.role === "OrgManager"):
//       manages ONLY users in their OWN org (app_metadata.org_id). May invite
//       users into that org and set them to OrgManager / Member / Viewer.
//       May NEVER touch a user in another org, promote anyone to SuperAdmin,
//       modify a SuperAdmin, or move a user to a different org.
//
// Runs server-side with the service_role key (never shipped in the app). THIS
// FUNCTION IS THE SECURITY BOUNDARY — the desktop client is untrusted, so every
// scope/escalation rule below is enforced here, not in the app.
//
// Deploy: supabase functions deploy admin-users --no-verify-jwt
//   (the function verifies the caller's JWT itself and rejects the unauthorized)

import { createClient } from "https://esm.sh/@supabase/supabase-js@2";

const CORS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": "authorization, content-type, apikey",
  "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
};

// Every assignable role. "Admin" is accepted as a legacy alias of SuperAdmin.
const ROLES = ["SuperAdmin", "OrgManager", "Member", "Viewer"];
const SUPER_ROLES = ["SuperAdmin", "Admin"];
// Roles an OrgManager is allowed to hand out (never SuperAdmin/Admin).
const MANAGER_ASSIGNABLE = ["OrgManager", "Member", "Viewer"];

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { ...CORS, "Content-Type": "application/json" },
  });
}

function roleOf(u: any): string {
  const am = (u && u.app_metadata) || {};
  return am.role || "Viewer";
}
function orgOf(u: any): string {
  const am = (u && u.app_metadata) || {};
  const o = am.org_id;
  return (typeof o === "string" && o) ? o : "";
}
const isSuper = (role: string) => SUPER_ROLES.includes(role);
const isManager = (role: string) => role === "OrgManager";

// A soft-revoked account has an explicit, empty capability list (Users screen
// "Revoke access"). Such an account holds no administrative authority, whatever
// its role still says.
function isRevoked(u: any): boolean {
  const caps = u?.app_metadata?.caps;
  return Array.isArray(caps) && caps.length === 0;
}
// A custom caps list (null = the role preset applies).
function capsOf(u: any): string[] | null {
  const caps = u?.app_metadata?.caps;
  return Array.isArray(caps) ? caps.filter((c: any) => typeof c === "string") : null;
}

// End every session of a user (GoTrue keeps refresh tokens through a ban or an
// admin password change). Best effort: the caller already changed the account.
async function revokeSessions(admin: any, userId: string) {
  try { await admin.rpc("admin_revoke_user_sessions", { p_user_id: userId }); } catch (_) { /* logged by caller's audit */ }
}

// Same lifecycle gate as tenant-admin and ai-usage: a suspended account, or one
// whose access has expired, may not act through this function.
async function isActive(admin: any, userId: string): Promise<boolean> {
  const { data, error } = await admin.from("user_lifecycle")
    .select("status,access_expires_at").eq("user_id", userId).maybeSingle();
  if (error || !data) return true; // legacy accounts are admitted until lifecycle backfill runs
  return data.status === "active" && (!data.access_expires_at || Date.parse(data.access_expires_at) > Date.now());
}

// Strong, human-friendly temporary password (skips ambiguous chars like O/0/l/1)
// using the Web Crypto RNG. 16 chars across 4 classes so it satisfies any
// Supabase password policy; the invitee is forced to change it on first sign-in.
function genTempPassword() {
  const upper = "ABCDEFGHJKLMNPQRSTUVWXYZ";
  const lower = "abcdefghijkmnopqrstuvwxyz";
  const digit = "23456789";
  const sym = "!@#$%*?";
  const all = upper + lower + digit + sym;
  const r = (n: number) => crypto.getRandomValues(new Uint32Array(1))[0] % n;
  const pick = (set: string) => set[r(set.length)];
  const out = [pick(upper), pick(lower), pick(digit), pick(sym)];
  for (let i = 0; i < 12; i++) out.push(pick(all));
  for (let i = out.length - 1; i > 0; i--) {   // Fisher–Yates shuffle
    const j = r(i + 1);
    [out[i], out[j]] = [out[j], out[i]];
  }
  return out.join("");
}

// Best-effort central audit. An audit outage must not turn a legitimate role
// correction into a locked-out support incident, but all normal mutations are
// recorded after the tenant-management migration is deployed.
async function audit(admin: any, orgId: string, actorId: string, targetId: string,
                     action: string, before: Record<string, unknown>, after: Record<string, unknown>) {
  const { error } = await admin.rpc("record_admin_audit", {
    p_org_id: orgId || null, p_actor_id: actorId, p_target_user_id: targetId || null,
    p_action: action, p_entity_type: "user", p_entity_id: targetId || null,
    p_before: before || {}, p_after: after || {}, p_details: {},
  });
  if (error && !/does not exist|relation/i.test(error.message || "")) throw error;
}

Deno.serve(async (req) => {
  if (req.method === "OPTIONS") return new Response("ok", { headers: CORS });

  const url = Deno.env.get("SUPABASE_URL");
  const serviceKey = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY");
  const anonKey = Deno.env.get("SUPABASE_ANON_KEY");

  // -- verify caller -----------------------------------------------------------
  const authHeader = req.headers.get("Authorization") || "";
  const token = authHeader.replace(/^Bearer\s+/i, "").trim();
  if (!token) return json({ error: "Missing access token." }, 401);

  const caller = createClient(url!, anonKey!);
  const { data: who, error: whoErr } = await caller.auth.getUser(token);
  if (whoErr || !who || !who.user) return json({ error: "Invalid or expired token." }, 401);

  const callerRole = roleOf(who.user);
  const callerOrg = orgOf(who.user);
  const callerIsSuper = isSuper(callerRole);
  const callerIsManager = isManager(callerRole);
  if ((!callerIsSuper && !callerIsManager) || isRevoked(who.user)) {
    return json({ error: "User management is restricted to admins." }, 403);
  }
  // A manager whose custom caps list does not grant user management (a
  // SuperAdmin narrowed it) has no user-management authority here either.
  const callerCaps = capsOf(who.user);
  if (callerIsManager && callerCaps && !callerCaps.includes("act.manage_users")) {
    return json({ error: "User management is restricted to admins." }, 403);
  }
  // An OrgManager with no org can't scope anything — refuse rather than leak.
  if (callerIsManager && !callerOrg) {
    return json({ error: "Your account has no organization assigned. Ask a super admin to set it." }, 403);
  }

  const admin = createClient(url!, serviceKey!, {
    auth: { autoRefreshToken: false, persistSession: false },
  });
  if (!await isActive(admin, who.user.id)) return json({ error: "Your account is suspended or expired." }, 403);

  // May the caller act on this target user?
  const inScope = (targetUser: any) => {
    if (callerIsSuper) return true;
    if (isSuper(roleOf(targetUser))) return false;   // manager can't touch a super
    return orgOf(targetUser) === callerOrg;           // ...only own-org users
  };

  try {
    if (req.method === "GET") {
      const { data, error } = await admin.auth.admin.listUsers({ page: 1, perPage: 200 });
      if (error) return json({ error: error.message }, 500);
      const { data: lifecycleRows, error: lifecycleError } = await admin
        .from("user_lifecycle").select("user_id,status,access_expires_at,suspended_at");
      if (lifecycleError && !/does not exist|relation/i.test(lifecycleError.message || "")) {
        return json({ error: lifecycleError.message }, 500);
      }
      const lifecycleByUser = new Map((lifecycleRows || []).map((row) => [row.user_id, row]));
      let users = data.users.map((u) => {
        const am = (u.app_metadata) || {};
        const lifecycle: Record<string, any> = lifecycleByUser.get(u.id) || {};
        return {
          id: u.id,
          email: u.email,
          role: am.role || "Viewer",
          org_id: (typeof am.org_id === "string" ? am.org_id : "") || "",
          caps: Array.isArray(am.caps) ? am.caps : null,
          name: ((u.user_metadata && (u.user_metadata.name || u.user_metadata.full_name)) || ""),
          created_at: u.created_at,
          last_sign_in_at: u.last_sign_in_at,
          confirmed: Boolean(u.email_confirmed_at || u.confirmed_at),
          status: lifecycle.status || (u.banned_until ? "suspended" : "active"),
          access_expires_at: lifecycle.access_expires_at || null,
          suspended_at: lifecycle.suspended_at || null,
        };
      });
      if (callerIsManager) users = users.filter((u) => u.org_id === callerOrg);
      return json({ users, caller: { role: callerRole, org_id: callerOrg } });
    }

    if (req.method === "POST") {
      const body = await req.json().catch(() => ({}));

      // -- ADD an ALREADY signed-up user to an org (no email invite) ----------
      // A manager may pull in an ORG-LESS signed-up user (their own org only),
      // never one already in another org (no poaching) and never a super admin.
      const addEmail = (body.add_existing_email || "").toString().trim().toLowerCase();
      if (addEmail) {
        const { data: list, error: lErr } = await admin.auth.admin.listUsers({ page: 1, perPage: 1000 });
        if (lErr) return json({ error: lErr.message }, 500);
        const target = (list.users || []).find((u) => (u.email || "").toLowerCase() === addEmail);
        // SECURITY: an Org Manager gets ONE answer for "no such user", "a
        // SuperAdmin" and "in another org", so this can't be used to probe
        // which emails exist on the platform or where they belong.
        const notAvailable = () => json({ error: "No user with that email is available to add to your organization." }, 404);
        if (!target) return callerIsManager ? notAvailable() : json({ error: "No signed-up user with that email was found." }, 404);
        const tOrg = orgOf(target);
        let addRole = (body.role || "Member").toString();
        if (callerIsManager) {
          if (isSuper(roleOf(target))) return notAvailable();
          if (tOrg === callerOrg) return json({ error: "That user is already in your organization." }, 409);
          if (tOrg) return notAvailable();
          if (!MANAGER_ASSIGNABLE.includes(addRole)) addRole = "Member";
          // joined_via marks an account that existed before this org added it:
          // only a SuperAdmin may issue recovery credentials for it (tenant-admin),
          // so adding someone can never be turned into taking over their account.
          const { error } = await admin.auth.admin.updateUserById(target.id, { app_metadata: { org_id: callerOrg, role: addRole, joined_via: "add_existing" } });
          if (error) return json({ error: error.message }, 500);
          await audit(admin, callerOrg, who.user.id, target.id, "user.organization_assigned", { org_id: tOrg, role: roleOf(target) }, { org_id: callerOrg, role: addRole });
          return json({ ok: true, id: target.id, email: addEmail, org_id: callerOrg, role: addRole });
        }
        // super admin: assign to a named org (blank leaves org unchanged)
        if (!ROLES.includes(addRole)) addRole = "Member";
        const sMeta: Record<string, any> = { role: addRole };
        const sOrg = (body.org_id || "").toString().trim();
        if (sOrg) sMeta.org_id = sOrg;
        const { error } = await admin.auth.admin.updateUserById(target.id, { app_metadata: sMeta });
        if (error) return json({ error: error.message }, 500);
        // Same as the update path: a move drops the old org's memberships and
        // ends the user's sessions.
        if (sOrg && tOrg && sOrg !== tOrg) {
          await admin.rpc("admin_detach_user_from_org", { p_user_id: target.id, p_org_id: tOrg });
        }
        if (sOrg && sOrg !== tOrg) await revokeSessions(admin, target.id);
        await audit(admin, sOrg || tOrg, who.user.id, target.id, "user.organization_assigned", { org_id: tOrg, role: roleOf(target) }, { org_id: sOrg || tOrg, role: addRole });
        return json({ ok: true, id: target.id, email: addEmail, org_id: sOrg, role: addRole });
      }

      // -- INVITE: create a confirmed account with a temp password -----------
      // The desktop app signs in with email+password (there's no web magic-link
      // landing), so instead of Supabase's invite link we CREATE a confirmed
      // account with a generated temporary password and flag must_reset, so the
      // invitee is forced to set their own password on first sign-in. The temp
      // password is returned so the app can email it to them.
      const inviteEmail = (body.invite_email || "").toString().trim().toLowerCase();
      if (inviteEmail) {
        if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(inviteEmail)) {
          return json({ error: "Enter a valid email address." }, 400);
        }
        const role = (body.role || "Viewer").toString();
        if (!ROLES.includes(role)) return json({ error: "Invalid role." }, 400);
        if (callerIsManager && !MANAGER_ASSIGNABLE.includes(role)) {
          return json({ error: "You can only invite Org Manager, Member or Viewer." }, 403);
        }
        // target org: a super admin may name it; a manager forces their own
        const org = callerIsSuper ? ((body.org_id || "").toString().trim()) : callerOrg;
        const fullName = (body.name || "").toString().trim();
        const tempPw = genTempPassword();
        const { data: created, error: cErr } = await admin.auth.admin.createUser({
          email: inviteEmail,
          password: tempPw,
          email_confirm: true,
          app_metadata: { role, org_id: org, must_reset: true },
          user_metadata: fullName ? { name: fullName, full_name: fullName } : {},
        });
        if (cErr || !created || !created.user) {
          const m = (cErr && cErr.message) || "";
          if (/registered|already|exists|duplicate/i.test(m)) {
            return json({ error: "That email already has an account. Use 'Add existing' to add them to an org." }, 409);
          }
          return json({ error: m || "Could not create the account." }, 500);
        }
        await audit(admin, org, who.user.id, created.user.id, "user.invited", {}, { email: inviteEmail, role, org_id: org });
        return json({ ok: true, id: created.user.id, invited: inviteEmail, role, org_id: org, name: fullName, temp_password: tempPw });
      }

      // -- DELETE an account for good ------------------------------------------
      // Its own key, not "user_id" + a flag: an older deployment that doesn't
      // know it answers with an error instead of treating it as an update.
      if (body.delete_user_id !== undefined) {
        const delId = (body.delete_user_id || "").toString();
        if (!/^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(delId)) return json({ error: "Invalid user id." }, 400);
        // Nobody deletes themselves, so a SuperAdmin always remains.
        if (delId.toLowerCase() === who.user.id.toLowerCase()) return json({ error: "You can't delete your own account." }, 403);
        const { data: del, error: delErr } = await admin.auth.admin.getUserById(delId);
        if (delErr || !del || !del.user) return json({ error: "User not found." }, 404);
        if (!inScope(del.user)) return json({ error: "That user isn't in your organization." }, 403);
        // The account existed before this org added it: not the manager's to destroy.
        if (callerIsManager && del.user.app_metadata?.joined_via === "add_existing") {
          return json({ error: "Only a SuperAdmin can delete this account. You can revoke its access." }, 403);
        }
        // Also proves the delete_user migration is there; without it the delete
        // would erase the organization's AI usage history. Stop if it fails.
        const { error: prepErr } = await admin.rpc("admin_prepare_user_delete", { p_user_id: delId });
        if (prepErr) return json({ error: prepErr.message }, 500);
        const { error: rmErr } = await admin.auth.admin.deleteUser(delId);
        if (rmErr) return json({ error: rmErr.message }, 500);
        // The account is gone: nothing below may report the delete as failed.
        try {
          await admin.storage.from("qa-studio-images").remove(["jpg", "png", "webp"].map((x) => `avatars/${delId}.${x}`));
        } catch (_) { /* an orphaned picture is harmless */ }
        const meta = del.user.user_metadata || {};
        try {
          // No target id: the audit row can't reference an account that no longer exists.
          const { error: auditErr } = await admin.rpc("record_admin_audit", {
            p_org_id: orgOf(del.user) || null, p_actor_id: who.user.id, p_target_user_id: null,
            p_action: "user.deleted", p_entity_type: "user", p_entity_id: delId,
            p_before: { email: del.user.email || "", name: meta.name || meta.full_name || "", role: roleOf(del.user), org_id: orgOf(del.user) },
            p_after: {}, p_details: { target_email: del.user.email || "" },
          });
          if (auditErr) console.error("user.deleted audit failed:", auditErr.message);
        } catch (e) { console.error("user.deleted audit failed:", String(e)); }
        return json({ ok: true, deleted: delId });
      }

      // -- UPDATE an existing user (role / caps / org) ------------------------
      const userId = (body.user_id || "").toString();
      if (!userId) return json({ error: "Provide user_id or invite_email." }, 400);

      const { data: tgt, error: tgtErr } = await admin.auth.admin.getUserById(userId);
      if (tgtErr || !tgt || !tgt.user) return json({ error: "User not found." }, 404);
      if (!inScope(tgt.user)) return json({ error: "That user isn't in your organization." }, 403);

      const meta: Record<string, any> = {};
      if (body.role !== undefined) {
        const newRole = body.role.toString();
        if (!ROLES.includes(newRole)) return json({ error: "Invalid role." }, 400);
        if (callerIsManager && !MANAGER_ASSIGNABLE.includes(newRole)) {
          return json({ error: "You can't grant that role." }, 403);
        }
        meta.role = newRole;
      }
      // A manager may not change their own role or capabilities.
      if (callerIsManager && userId === who.user.id && (body.role !== undefined || body.caps !== undefined)) {
        return json({ error: "You can't change your own role or permissions." }, 403);
      }
      if (body.caps !== undefined) {
        if (!Array.isArray(body.caps) || body.caps.length > 100 ||
            body.caps.some((c: any) => typeof c !== "string" || !/^[a-z]+\.[a-z_]{1,40}$/.test(c))) {
          return json({ error: "caps must be an array of permission keys." }, 400);
        }
        // A narrowed manager can't grant a permission they don't hold.
        if (callerIsManager && callerCaps && body.caps.some((c: string) => !callerCaps.includes(c))) {
          return json({ error: "You can't grant a permission you don't have." }, 403);
        }
        meta.caps = body.caps;
      }
      // org: only a super admin may (re)assign; a manager may never move a user
      if (body.org_id !== undefined) {
        if (!callerIsSuper) return json({ error: "Only a super admin can change a user's organization." }, 403);
        meta.org_id = (body.org_id || "").toString().trim();
      } else if (callerIsManager) {
        meta.org_id = callerOrg;   // defensive: pin org on every manager write
      }
      // Display name (user_metadata) — anyone who can manage this user (inScope,
      // checked above) may set it; may be the ONLY field in the update.
      const setName = (body.name !== undefined);
      const nm = (body.name || "").toString().trim();
      if (Object.keys(meta).length === 0 && !setName) {
        return json({ error: "Provide a role, caps, org_id and/or name to update." }, 400);
      }
      const updatePayload: Record<string, any> = {};
      if (Object.keys(meta).length) updatePayload.app_metadata = meta;
      if (setName) {
        updatePayload.user_metadata = { ...(tgt.user.user_metadata || {}), name: nm, full_name: nm };
      }
      const { data: upd, error: updErr } = await admin.auth.admin.updateUserById(userId, updatePayload);
      if (updErr) return json({ error: updErr.message }, 500);
      // Moving a user out of an org: drop their old project/team memberships.
      // Revoke or move: end their sessions so the old JWT claims stop at once.
      const oldOrg = orgOf(tgt.user);
      const orgChanged = meta.org_id !== undefined && meta.org_id !== oldOrg;
      if (orgChanged && oldOrg) {
        await admin.rpc("admin_detach_user_from_org", { p_user_id: userId, p_org_id: oldOrg });
      }
      if (orgChanged || (Array.isArray(meta.caps) && meta.caps.length === 0)) {
        await revokeSessions(admin, userId);
      }
      await audit(admin, (meta.org_id !== undefined ? meta.org_id : orgOf(tgt.user)), who.user.id, userId,
                  "user.updated", { role: roleOf(tgt.user), org_id: orgOf(tgt.user), caps: tgt.user.app_metadata?.caps || null, name: tgt.user.user_metadata?.name || tgt.user.user_metadata?.full_name || "" },
                  { role: meta.role !== undefined ? meta.role : roleOf(tgt.user), org_id: meta.org_id !== undefined ? meta.org_id : orgOf(tgt.user), caps: meta.caps !== undefined ? meta.caps : tgt.user.app_metadata?.caps || null, name: setName ? nm : tgt.user.user_metadata?.name || tgt.user.user_metadata?.full_name || "" });
      return json({ ok: true, id: upd.user.id, ...meta, ...(setName ? { name: nm } : {}) });
    }

    return json({ error: "Method not allowed." }, 405);
  } catch (e) {
    return json({ error: String(e) }, 500);
  }
});
