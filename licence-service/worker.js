// ProjectIQ licence service — a Cloudflare Worker (free plan is plenty).
//
// What it does:
//   GET  /checkout?install=…&plan=monthly|yearly[&email=…]  → creates a Dodo Payments checkout for this PC
//   POST /webhook                                                    → Dodo tells us a payment / subscription changed
//   GET  /thanks?install=…[&payment_id=…|&subscription_id=…]         → page the buyer lands on after paying
//   GET  /status?install=…                                           → the app asks "has this PC paid?"
//   POST /activate {install, key}                                    → licence key from the purchase e-mail (new PC)
//
// The app only trusts tokens signed with ProjectIQ's private key, which lives here as a secret — so nobody can
// forge a purchase, and a token from one PC doesn't unlock another.
//
// Settings (Cloudflare dashboard → your Worker → Settings → Variables and Secrets):
//   SIGNING_KEY_PKCS8     secret  ProjectIQ signing key (from the setup kit)
//   DODO_API_KEY          secret  Dodo Payments → Developer → API Keys
//   DODO_WEBHOOK_SECRET   secret  Dodo Payments → Developer → Webhooks (starts with whsec_)
//   DODO_API_BASE         text    https://live.dodopayments.com   (https://test.dodopayments.com while testing)
//   PRODUCT_MONTHLY       text    Dodo product id of the $15/month subscription
//   PRODUCT_YEARLY        text    Dodo product id of the $144/year subscription
//   PRODUCT_LIFETIME      text    (optional, legacy) one-time product — not sold any more
//   ANTHROPIC_API_KEY     secret  your Claude key (console.anthropic.com) — powers ProjectIQ's AI for everyone
//   OPENAI_API_KEY        secret  (optional) OpenAI key — only for image creation in the Assistant
//   FREE_MODEL / PRO_MODEL text   (optional) Claude models; defaults below
// KV namespace binding:  LICENSES
//
//   POST /ai        {feature, install, token?, trial?, system?, messages, images?, max_tokens?} → {ok, text}
//   POST /ai/image  {install, token?, trial?, prompt, size, quality, reference?}            → {ok, b64}
// Free AI features use prompts that live HERE (so the relay can't be used as a free general chatbot);
// Pro features need a valid signed licence (or the 7-day trial, tracked here per PC).

const GRACE = 3 * 86400;          // keep Pro a few days past a renewal date while the payment goes through
const TOKEN_DAYS = 8;             // subscription tokens are short-lived; the app refreshes them
const LIFETIME_TOKEN_DAYS = 30;
const INSTALL_RE = /^piq_[0-9a-f]{32}$/;
const PLANS = ["monthly", "yearly"];          // lifetime is no longer sold (AI is included, so it has running costs)

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    try {
      if (url.pathname === "/checkout" && request.method === "GET") return await checkout(url, env);
      if (url.pathname === "/webhook" && request.method === "POST") return await webhook(request, env);
      if (url.pathname === "/thanks" && request.method === "GET") return await thanks(url, env);
      if (url.pathname === "/status" && request.method === "GET") return await status(url, env);
      if (url.pathname === "/activate" && request.method === "POST") return await activate(request, env);
      if (url.pathname === "/ai" && request.method === "POST") return await aiChat(request, env);
      if (url.pathname === "/ai/image" && request.method === "POST") return await aiImage(request, env);
      if (url.pathname === "/" ) return json({ ok: true, service: "ProjectIQ licence service",
                                               ai: Boolean(env.ANTHROPIC_API_KEY) });
      return json({ error: "Not found" }, 404);
    } catch (e) {
      return json({ error: "The licence service had a problem. Please try again." , detail: String(e && e.message || e) }, 500);
    }
  },
};

// ------------------------------------------------------------------ helpers
function json(obj, status = 200) {
  return new Response(JSON.stringify(obj), { status, headers: { "content-type": "application/json" } });
}
function apiBase(env) { return (env.DODO_API_BASE || "https://live.dodopayments.com").replace(/\/+$/, ""); }
function productFor(env, plan) {
  return { monthly: env.PRODUCT_MONTHLY, yearly: env.PRODUCT_YEARLY, lifetime: env.PRODUCT_LIFETIME }[plan];
}
function planForProduct(env, productId) {
  if (!productId) return null;
  if (productId === env.PRODUCT_MONTHLY) return "monthly";
  if (productId === env.PRODUCT_YEARLY) return "yearly";
  if (productId === env.PRODUCT_LIFETIME) return "lifetime";
  return null;
}
async function dodo(env, path, init = {}) {
  const r = await fetch(apiBase(env) + path, {
    ...init,
    headers: { "Authorization": `Bearer ${env.DODO_API_KEY}`, "Content-Type": "application/json", ...(init.headers || {}) },
  });
  const text = await r.text();
  let body = {};
  try { body = text ? JSON.parse(text) : {}; } catch { body = { raw: text }; }
  if (!r.ok) throw new Error(`Dodo ${path} → ${r.status}: ${text.slice(0, 300)}`);
  return body;
}
const now = () => Math.floor(Date.now() / 1000);
const toEpoch = (v) => (v ? Math.floor(new Date(v).getTime() / 1000) : null);
const b64url = (bytes) => btoa(String.fromCharCode(...new Uint8Array(bytes))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const b64dec = (s) => Uint8Array.from(atob(s.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));

async function getRec(env, install) {
  const raw = await env.LICENSES.get("lic:" + install);
  return raw ? JSON.parse(raw) : null;
}
async function putRec(env, install, rec) {
  rec.updated = now();
  await env.LICENSES.put("lic:" + install, JSON.stringify(rec));
}

// ------------------------------------------------------------------ granting
// Applies what we learnt about a payment / subscription to the PC (install) that bought it.
async function apply(env, install, info) {
  if (!INSTALL_RE.test(install || "")) return;
  const rec = (await getRec(env, install)) || { install };
  if (info.plan) rec.plan = info.plan;
  if (info.subscription_id) rec.subscription_id = info.subscription_id;
  if (info.payment_id) {
    rec.payments = Array.from(new Set([...(rec.payments || []), info.payment_id])).slice(-50);
    await env.LICENSES.put("pay:" + info.payment_id, install);
  }
  if (info.email) rec.email = info.email;
  if (info.status) rec.status = info.status;
  if (info.valid_until !== undefined) rec.valid_until = info.valid_until;
  if (info.revoked !== undefined) rec.revoked = info.revoked;
  await putRec(env, install, rec);
}

function subscriptionValidUntil(plan, nextBilling) {
  const nb = toEpoch(nextBilling);
  if (nb) return nb + GRACE;
  return now() + (plan === "yearly" ? 370 : 35) * 86400;   // provisional until the subscription event arrives
}

function isActive(rec) {
  if (!rec || rec.revoked) return false;
  if (rec.plan === "lifetime") return rec.status === "active";
  return (rec.valid_until || 0) > now();
}

async function signToken(env, payload) {
  const der = b64dec(env.SIGNING_KEY_PKCS8.trim());
  const key = await crypto.subtle.importKey("pkcs8", der, { name: "Ed25519" }, false, ["sign"]);
  const body = new TextEncoder().encode(JSON.stringify(payload));
  const sig = await crypto.subtle.sign({ name: "Ed25519" }, key, body);
  return "PIQ-" + b64url(body) + "." + b64url(sig);
}

async function tokenFor(env, rec) {
  const lifetime = rec.plan === "lifetime";
  const exp = lifetime ? now() + LIFETIME_TOKEN_DAYS * 86400 : Math.min(rec.valid_until, now() + TOKEN_DAYS * 86400);
  return signToken(env, {
    type: "store", install: rec.install, plan: rec.plan || "monthly", iat: now(), exp,
    ...(lifetime ? {} : { renews: rec.valid_until - GRACE }),
  });
}

// ------------------------------------------------------------------ routes
async function checkout(url, env) {
  const install = url.searchParams.get("install") || "";
  const plan = url.searchParams.get("plan") || "";
  const email = url.searchParams.get("email") || "";
  if (!INSTALL_RE.test(install)) return json({ error: "Invalid installation id." }, 400);
  if (!PLANS.includes(plan) || !productFor(env, plan)) return json({ error: "Unknown plan." }, 400);
  const body = {
    product_cart: [{ product_id: productFor(env, plan), quantity: 1 }],
    metadata: { install_id: install, plan },
    return_url: `${url.origin}/thanks?install=${install}`,
  };
  if (email && /.+@.+\..+/.test(email)) body.customer = { email };
  const res = await dodo(env, "/checkouts", { method: "POST", body: JSON.stringify(body) });
  if (!res.checkout_url) return json({ error: "The checkout couldn't be created." }, 502);
  await env.LICENSES.put("pending:" + install, JSON.stringify({ plan, session: res.session_id, at: now() }),
                         { expirationTtl: 3 * 86400 });
  return json({ checkout_url: res.checkout_url });
}

// Standard Webhooks signature: base64(HMAC-SHA256(secret, `${id}.${timestamp}.${body}`)), header "v1,<sig> …"
async function verifyWebhook(request, env, raw) {
  const id = request.headers.get("webhook-id");
  const ts = request.headers.get("webhook-timestamp");
  const sigs = (request.headers.get("webhook-signature") || "").split(" ");
  if (!id || !ts || !sigs.length) return false;
  if (Math.abs(now() - parseInt(ts, 10)) > 300) return false;
  let secret = env.DODO_WEBHOOK_SECRET || "";
  const keyBytes = secret.startsWith("whsec_") ? b64dec(secret.slice(6)) : new TextEncoder().encode(secret);
  const key = await crypto.subtle.importKey("raw", keyBytes, { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const mac = await crypto.subtle.sign("HMAC", key, new TextEncoder().encode(`${id}.${ts}.${raw}`));
  const expected = btoa(String.fromCharCode(...new Uint8Array(mac)));
  return sigs.some((s) => {
    const v = s.split(",")[1] || "";
    if (v.length !== expected.length) return false;
    let diff = 0;
    for (let i = 0; i < v.length; i++) diff |= v.charCodeAt(i) ^ expected.charCodeAt(i);
    return diff === 0;
  });
}

function productIdOf(d) {
  if (d.product_id) return d.product_id;
  const cart = d.product_cart || [];
  return cart.length ? cart[0].product_id : null;
}

async function webhook(request, env) {
  const raw = await request.text();
  if (!(await verifyWebhook(request, env, raw))) return json({ error: "bad signature" }, 401);
  const evt = JSON.parse(raw);
  const once = "evt:" + request.headers.get("webhook-id");
  if (await env.LICENSES.get(once)) return json({ ok: true, duplicate: true });
  await env.LICENSES.put(once, "1", { expirationTtl: 7 * 86400 });
  const d = evt.data || {};
  const md = d.metadata || {};
  let install = md.install_id;
  const plan = md.plan || planForProduct(env, productIdOf(d));
  const email = (d.customer && d.customer.email) || undefined;
  const type = evt.type || "";

  if (type === "payment.succeeded") {
    if (!install && d.subscription_id) install = await env.LICENSES.get("sub:" + d.subscription_id);
    if (!install) return json({ ok: true, ignored: "no installation" });
    if (d.subscription_id) await env.LICENSES.put("sub:" + d.subscription_id, install);
    const isLifetime = plan === "lifetime" && !d.subscription_id;
    await apply(env, install, {
      plan: plan || "monthly", payment_id: d.payment_id, subscription_id: d.subscription_id || undefined, email,
      status: "active", revoked: false,
      ...(isLifetime ? {} : { valid_until: Math.max((await getRec(env, install) || {}).valid_until || 0,
                                                    subscriptionValidUntil(plan, null)) }),
    });
  } else if (type.startsWith("subscription.")) {
    const subId = d.subscription_id;
    if (!install && subId) install = await env.LICENSES.get("sub:" + subId);
    if (!install) return json({ ok: true, ignored: "no installation" });
    if (subId) await env.LICENSES.put("sub:" + subId, install);
    if (["subscription.active", "subscription.renewed", "subscription.updated", "subscription.plan_changed",
         "subscription.unpaused"].includes(type) && (d.status || "active") === "active") {
      await apply(env, install, { plan, subscription_id: subId, email, status: "active", revoked: false,
                                  valid_until: subscriptionValidUntil(plan, d.next_billing_date) });
    } else if (type === "subscription.cancelled") {
      // paid until the end of the current period, then it simply isn't renewed
      await apply(env, install, { subscription_id: subId, status: "cancelled" });
    } else if (["subscription.expired", "subscription.failed"].includes(type)) {
      await apply(env, install, { subscription_id: subId, status: "expired", valid_until: now() });
    } else if (["subscription.on_hold", "subscription.past_due", "subscription.paused"].includes(type)) {
      await apply(env, install, { subscription_id: subId, status: type.split(".")[1] });
    }
  } else if (type === "refund.succeeded") {
    const pid = d.payment_id;
    const who = install || (pid && (await env.LICENSES.get("pay:" + pid)));
    if (who) await apply(env, who, { status: "refunded", revoked: true, valid_until: now() });
  }
  return json({ ok: true });
}

// After checkout the buyer lands here. If Dodo passes the payment / subscription id we verify it straight away
// (so Pro unlocks even before the webhook arrives); either way the page tells them to return to the app.
async function thanks(url, env) {
  const install = url.searchParams.get("install") || "";
  const paymentId = url.searchParams.get("payment_id");
  const subId = url.searchParams.get("subscription_id");
  if (INSTALL_RE.test(install)) {
    try {
      if (subId) {
        const s = await dodo(env, "/subscriptions/" + encodeURIComponent(subId));
        if ((s.metadata || {}).install_id === install && s.status === "active") {
          const plan = (s.metadata || {}).plan || planForProduct(env, s.product_id);
          await env.LICENSES.put("sub:" + subId, install);
          await apply(env, install, { plan, subscription_id: subId, status: "active", revoked: false,
                                      valid_until: subscriptionValidUntil(plan, s.next_billing_date) });
        }
      } else if (paymentId) {
        const p = await dodo(env, "/payments/" + encodeURIComponent(paymentId));
        if ((p.metadata || {}).install_id === install && p.status === "succeeded") {
          const plan = (p.metadata || {}).plan || planForProduct(env, productIdOf(p));
          const sub = p.subscription_id;
          await apply(env, install, { plan, payment_id: paymentId, subscription_id: sub || undefined,
                                      status: "active", revoked: false,
                                      ...(plan === "lifetime" && !sub ? {} : { valid_until: subscriptionValidUntil(plan, null) }) });
        }
      }
    } catch (e) { /* the webhook will still unlock it */ }
  }
  const html = `<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>ProjectIQ Pro</title>
<body style="margin:0;min-height:100vh;display:grid;place-items:center;font-family:Segoe UI,system-ui,sans-serif;
background:linear-gradient(135deg,#eef0ff,#fde9f5);color:#16171d">
<div style="background:rgba(255,255,255,.75);padding:40px 44px;border-radius:24px;max-width:460px;text-align:center;
box-shadow:0 20px 60px rgba(60,40,120,.18)">
<div style="font-size:44px">✓</div><h1 style="margin:.2em 0">Thank you!</h1>
<p style="color:#525563;line-height:1.5">Your payment is being confirmed. Go back to <b>ProjectIQ</b> — Pro unlocks
automatically within a few seconds. You can close this tab.</p></div></body>`;
  return new Response(html, { headers: { "content-type": "text/html; charset=utf-8" } });
}

async function status(url, env) {
  const install = url.searchParams.get("install") || "";
  if (!INSTALL_RE.test(install)) return json({ error: "Invalid installation id." }, 400);
  let rec = await getRec(env, install);
  // licence-key activations are re-checked with Dodo when their short validity runs out
  if (rec && rec.license_key && !rec.revoked && (rec.valid_until || 0) <= now()) {
    if (await keyValid(env, rec.license_key)) {
      rec.valid_until = now() + 7 * 86400;
      rec.status = "active";
      await putRec(env, install, rec);
    }
  }
  if (isActive(rec)) return json({ status: "active", plan: rec.plan, token: await tokenFor(env, rec) });
  return json({ status: rec ? (rec.status || "expired") : "none" });
}

async function keyValid(env, key) {
  try {
    const r = await fetch(apiBase(env) + "/licenses/validate", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ license_key: key }),
    });
    if (!r.ok) return false;
    const b = await r.json();
    return b.valid === true;
  } catch { return false; }
}

async function activate(request, env) {
  let body = {};
  try { body = await request.json(); } catch { /* empty */ }
  const install = body.install || "";
  const key = (body.key || "").trim();
  if (!INSTALL_RE.test(install) || !key) return json({ error: "Enter the licence key from your purchase e-mail." }, 400);
  const r = await fetch(apiBase(env) + "/licenses/activate", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ license_key: key, name: install }),
  });
  if (!r.ok) {
    const t = await r.text();
    return json({ error: /limit/i.test(t) ? "This key is already active on the maximum number of PCs."
                                          : "That licence key isn't valid." }, 400);
  }
  await apply(env, install, { plan: "key", status: "active", revoked: false, valid_until: now() + 7 * 86400 });
  const rec = await getRec(env, install);
  rec.license_key = key;
  await putRec(env, install, rec);
  return json({ status: "active", token: await tokenFor(env, rec) });
}


// =============================================================================================== AI relay
const PUBLIC_KEY_B64 = "Cdn9CyGwmmK+N2+N3cgGRIDGOTwb3P3IR4xDy5+3Lko=";   // same key the app checks licences with
const TRIAL_DAYS = 7;
const FREE_PER_DAY = 40;          // fair use per PC — far beyond normal use, stops scripts draining the account
const PRO_PER_DAY = 400;
const MAX_BODY = 12 * 1024 * 1024;
const FREE_FEATURES = {
  perf_advice: {
    max_tokens: 1400,
    system: "You are a technical director who tunes workstations for Blender, DaVinci Resolve, After Effects and " +
      "Unreal Engine. You get a recorded session: peak and average CPU %, system RAM, GPU % and VRAM, the PC's " +
      "totals and GPU name, and the hardware profile. Explain in plain words what limited the session (CPU, RAM, " +
      "GPU or VRAM — or nothing), with the numbers, then give 3–6 specific, practical fixes in order of impact " +
      "(settings in the apps, not 'buy hardware' unless it's truly the only fix). Markdown, short headings, no " +
      "preamble. Only discuss the session data you were given."
  },
  palette_mood: {
    max_tokens: 900,
    system: "You are a colourist and lighting artist. You get a colour palette (hex, share, names) and its measured " +
      "warmth, saturation and contrast, and sometimes the image it came from. Describe the mood in one line, then " +
      "give: complementary accent colours (hex), a grading direction for Resolve (wheels/temperature), and " +
      "lighting colours for Blender (key / fill / rim hex and rough Kelvin). Markdown, short, no preamble. Only " +
      "discuss the palette you were given."
  },
};
const PRO_FEATURES = ["ai_analysis", "scene_doctor_ai", "assistant", "colour_assistant", "expression_ai",
                      "scene_enhance_pro", "test"];

function b64std(s) {
  s = s.replace(/-/g, "+").replace(/_/g, "/");
  while (s.length % 4) s += "=";
  return s;
}

async function verifyLicence(token) {
  try {
    const [p, sig] = token.trim().replace(/^PIQ-/, "").split(".");
    const payload = Uint8Array.from(atob(b64std(p)), (c) => c.charCodeAt(0));
    const signature = Uint8Array.from(atob(b64std(sig)), (c) => c.charCodeAt(0));
    const raw = Uint8Array.from(atob(PUBLIC_KEY_B64), (c) => c.charCodeAt(0));
    const key = await crypto.subtle.importKey("raw", raw, { name: "Ed25519" }, false, ["verify"]);
    if (!(await crypto.subtle.verify({ name: "Ed25519" }, key, signature, payload))) return null;
    const data = JSON.parse(new TextDecoder().decode(payload));
    if (data.exp && Date.now() / 1000 > Number(data.exp)) return null;
    return data;
  } catch (e) {
    return null;
  }
}

async function isPro(env, install, token, trial) {
  if (token) {
    const d = await verifyLicence(token);
    if (d && (d.plan === "owner" || d.plan === "pro" || d.type === "store")) {
      if (d.type === "store" && d.install !== install) return false;
      return true;
    }
  }
  if (trial) {                      // the 7-day trial: the first AI use on this PC starts the clock here too
    const k = "trial:" + install;
    let started = Number(await env.LICENSES.get(k));
    if (!started) {
      started = Math.floor(Date.now() / 1000);
      await env.LICENSES.put(k, String(started));
    }
    return Date.now() / 1000 - started < TRIAL_DAYS * 86400;
  }
  return false;
}

async function allow(env, install, pro) {
  const day = new Date().toISOString().slice(0, 10);
  const k = `ai:${install}:${day}`;
  const n = Number(await env.LICENSES.get(k)) || 0;
  if (n >= (pro ? PRO_PER_DAY : FREE_PER_DAY)) return false;
  await env.LICENSES.put(k, String(n + 1), { expirationTtl: 2 * 86400 });
  return true;
}

async function aiChat(request, env) {
  if (!env.ANTHROPIC_API_KEY) return json({ ok: false, error: "ProjectIQ's AI isn't switched on yet (the owner needs to add ANTHROPIC_API_KEY to the service)." }, 503);
  const raw = await request.text();
  if (raw.length > MAX_BODY) return json({ ok: false, error: "That request is too large." }, 413);
  let b;
  try { b = JSON.parse(raw); } catch (e) { return json({ ok: false, error: "Bad request." }, 400); }
  const install = String(b.install || "");
  if (!INSTALL_RE.test(install)) return json({ ok: false, error: "Bad request." }, 400);
  const free = FREE_FEATURES[b.feature];
  let pro = false;
  if (!free) {
    if (!PRO_FEATURES.includes(b.feature)) return json({ ok: false, error: "Unknown AI feature." }, 400);
    pro = await isPro(env, install, b.token, b.trial);
    if (!pro) return json({ ok: false, error: "This AI feature is part of ProjectIQ Pro.", pro_required: true }, 402);
  }
  if (!(await allow(env, install, pro))) {
    return json({ ok: false, error: "You've reached today's fair-use limit for AI on this PC. It resets tomorrow." }, 429);
  }
  const msgs = (Array.isArray(b.messages) ? b.messages : []).slice(-16).map((m, i, all) => {
    const content = [];
    if (i === all.length - 1 && m.role === "user") {
      for (const img of (b.images || []).slice(0, pro ? 6 : 2)) {
        content.push({ type: "image", source: { type: "base64", media_type: img.media_type, data: img.data } });
      }
    }
    content.push({ type: "text", text: String(m.content || "").slice(0, 120000) });
    return { role: m.role === "assistant" ? "assistant" : "user", content };
  });
  if (!msgs.length) return json({ ok: false, error: "Bad request." }, 400);
  const body = {
    model: free ? (env.FREE_MODEL || "claude-haiku-5-5") : (env.PRO_MODEL || "claude-sonnet-5-5"),
    max_tokens: Math.min(Number(b.max_tokens) || 1500, free ? free.max_tokens : 4000),
    system: free ? free.system : String(b.system || "").slice(0, 20000),
    messages: msgs,
  };
  let r;
  for (let attempt = 0; attempt < 3; attempt++) {
    r = await fetch("https://api.anthropic.com/v1/messages", {
      method: "POST",
      headers: { "x-api-key": env.ANTHROPIC_API_KEY, "anthropic-version": "2023-06-01", "content-type": "application/json" },
      body: JSON.stringify(body),
    });
    if (![429, 500, 502, 503, 529].includes(r.status)) break;
    await new Promise((res) => setTimeout(res, 1500 * (attempt + 1)));
  }
  const j = await r.json().catch(() => ({}));
  if (!r.ok) return json({ ok: false, error: "The AI service is busy or unavailable right now. Try again in a minute." }, 502);
  const text = (j.content || []).filter((c) => c.type === "text").map((c) => c.text).join("");
  return json({ ok: true, text, model: body.model });
}

async function aiImage(request, env) {
  if (!env.OPENAI_API_KEY) return json({ ok: false, error: "Image creation isn't switched on yet (the owner needs to add OPENAI_API_KEY to the service)." }, 503);
  const raw = await request.text();
  if (raw.length > MAX_BODY) return json({ ok: false, error: "That request is too large." }, 413);
  const b = JSON.parse(raw);
  const install = String(b.install || "");
  if (!INSTALL_RE.test(install)) return json({ ok: false, error: "Bad request." }, 400);
  if (!(await isPro(env, install, b.token, b.trial))) return json({ ok: false, error: "Image creation is part of ProjectIQ Pro.", pro_required: true }, 402);
  if (!(await allow(env, install, true))) return json({ ok: false, error: "You've reached today's fair-use limit for AI on this PC." }, 429);
  const model = b.model || "gpt-image-2";
  let r;
  if (b.reference) {
    const fd = new FormData();
    fd.append("model", model);
    fd.append("prompt", String(b.prompt || "").slice(0, 4000));
    fd.append("size", b.size || "1024x1024");
    fd.append("n", "1");
    const bytes = Uint8Array.from(atob(b.reference.data), (c) => c.charCodeAt(0));
    fd.append("image[]", new Blob([bytes], { type: b.reference.media_type || "image/png" }), "reference.png");
    r = await fetch("https://api.openai.com/v1/images/edits", { method: "POST",
      headers: { authorization: "Bearer " + env.OPENAI_API_KEY }, body: fd });
  } else {
    r = await fetch("https://api.openai.com/v1/images/generations", { method: "POST",
      headers: { authorization: "Bearer " + env.OPENAI_API_KEY, "content-type": "application/json" },
      body: JSON.stringify({ model, prompt: String(b.prompt || "").slice(0, 4000), size: b.size || "1024x1024",
                             quality: b.quality || "auto", n: 1 }) });
  }
  const j = await r.json().catch(() => ({}));
  if (!r.ok || !j.data || !j.data[0]) return json({ ok: false, error: "The image service couldn't make that image." }, 502);
  return json({ ok: true, b64: j.data[0].b64_json || null, url: j.data[0].url || null,
                prompt: j.data[0].revised_prompt || b.prompt });
}
