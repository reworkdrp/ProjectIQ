// Runs the real licence-service code (licence-service/worker.js) against an in-memory KV store and a simulated
// Dodo Payments API, and prints the tokens it issues as JSON for the Python test to verify with the app's code.
// Usage: node tests/licence_service_test.mjs <pkcs8-base64-test-key>
import worker from "../licence-service/worker.js";
import crypto from "node:crypto";

const [pkcs8] = process.argv.slice(2);
const kv = new Map();
const env = {
  SIGNING_KEY_PKCS8: pkcs8,
  DODO_API_KEY: "sk_test_x",
  DODO_WEBHOOK_SECRET: "whsec_" + Buffer.from("super-secret-webhook-key-0123456789").toString("base64"),
  DODO_API_BASE: "https://test.dodopayments.com",
  PRODUCT_MONTHLY: "pdt_month", PRODUCT_YEARLY: "pdt_year", PRODUCT_LIFETIME: "pdt_life",
  LICENSES: {
    get: async (k) => (kv.has(k) ? kv.get(k) : null),
    put: async (k, v) => { kv.set(k, v); },
  },
};
const dodo = { checkouts: [], payments: {}, subscriptions: {}, validKeys: new Set(["LIC-GOOD"]) };
globalThis.fetch = async (url, init = {}) => {
  const u = new URL(url);
  const auth = (init.headers || {})["Authorization"];
  const res = (status, obj) => new Response(JSON.stringify(obj), { status, headers: { "content-type": "application/json" } });
  if (u.pathname === "/checkouts") {
    if (auth !== "Bearer sk_test_x") return res(401, { error: "unauthorised" });
    const b = JSON.parse(init.body);
    dodo.checkouts.push(b);
    return res(200, { session_id: "cks_" + dodo.checkouts.length, checkout_url: "https://test.checkout.dodopayments.com/session/cks_" + dodo.checkouts.length });
  }
  if (u.pathname.startsWith("/payments/")) return res(200, dodo.payments[u.pathname.split("/")[2]] || {});
  if (u.pathname.startsWith("/subscriptions/")) return res(200, dodo.subscriptions[u.pathname.split("/")[2]] || {});
  if (u.pathname === "/licenses/activate") {
    const b = JSON.parse(init.body);
    return dodo.validKeys.has(b.license_key) ? res(201, { id: "lki_1" }) : res(404, { message: "not found" });
  }
  if (u.pathname === "/licenses/validate") {
    const b = JSON.parse(init.body);
    return res(200, { valid: dodo.validKeys.has(b.license_key) });
  }
  return res(404, {});
};

const base = "https://piq-licence.example.workers.dev";
const call = async (path, init) => {
  const r = await worker.fetch(new Request(base + path, init), env);
  const ct = r.headers.get("content-type") || "";
  return { status: r.status, body: ct.includes("json") ? await r.json() : await r.text() };
};
const sign = (id, ts, body, secret = env.DODO_WEBHOOK_SECRET) => {
  const key = Buffer.from(secret.slice(6), "base64");
  return "v1," + crypto.createHmac("sha256", key).update(`${id}.${ts}.${body}`).digest("base64");
};
let evtN = 0;
const hook = async (type, data, opts = {}) => {
  const body = JSON.stringify({ business_id: "bus_1", type, timestamp: new Date().toISOString(), data });
  const id = opts.id || "msg_" + (++evtN);
  const ts = String(opts.ts || Math.floor(Date.now() / 1000));
  return call("/webhook", { method: "POST", body, headers: {
    "webhook-id": id, "webhook-timestamp": ts, "webhook-signature": opts.sig || sign(id, ts, body) } });
};

const out = { checks: {} };
const A = "piq_" + "a".repeat(32), B = "piq_" + "b".repeat(32), C = "piq_" + "c".repeat(32), D = "piq_" + "d".repeat(32);
const ok = (name, cond) => { out.checks[name] = !!cond; };

// 1. checkout for PC A, yearly
let r = await call(`/checkout?install=${A}&plan=yearly&email=a@b.co`);
ok("checkout_url", r.status === 200 && r.body.checkout_url.includes("checkout.dodopayments.com"));
ok("checkout_metadata", dodo.checkouts[0].metadata.install_id === A && dodo.checkouts[0].metadata.plan === "yearly"
   && dodo.checkouts[0].product_cart[0].product_id === "pdt_year" && dodo.checkouts[0].customer.email === "a@b.co");
ok("checkout_bad_install", (await call(`/checkout?install=evil&plan=yearly`)).status === 400);
ok("checkout_bad_plan", (await call(`/checkout?install=${A}&plan=free`)).status === 400);

// 2. not paid yet
r = await call(`/status?install=${A}`);
ok("status_none_before_payment", r.body.status === "none" && !r.body.token);

// 3. forged / stale webhooks are rejected and change nothing
const fake = { payment_id: "pay_fake", subscription_id: "sub_fake", metadata: { install_id: A, plan: "yearly" } };
ok("webhook_bad_signature", (await hook("payment.succeeded", fake, { sig: "v1,AAAA" })).status === 401);
ok("webhook_wrong_secret", (await hook("payment.succeeded", fake, {
  sig: sign("x", String(Math.floor(Date.now() / 1000)), "{}", "whsec_" + Buffer.from("other").toString("base64")) })).status === 401);
ok("webhook_stale", (await hook("payment.succeeded", fake, { ts: Math.floor(Date.now() / 1000) - 3600 })).status === 401);
ok("still_unpaid_after_forgery", (await call(`/status?install=${A}`)).body.status === "none");

// 4. real payment + subscription activation for A
const next = new Date(Date.now() + 365 * 86400e3).toISOString();
r = await hook("payment.succeeded", { payment_id: "pay_1", subscription_id: "sub_1", status: "succeeded",
  customer: { email: "a@b.co" }, metadata: { install_id: A, plan: "yearly" }, product_cart: [{ product_id: "pdt_year", quantity: 1 }] });
ok("webhook_accepted", r.status === 200);
await hook("subscription.active", { subscription_id: "sub_1", status: "active", product_id: "pdt_year",
  next_billing_date: next, metadata: { install_id: A, plan: "yearly" } });
r = await call(`/status?install=${A}`);
ok("status_active_after_payment", r.body.status === "active" && r.body.token && r.body.plan === "yearly");
out.token_A = r.body.token;
ok("other_pc_not_unlocked", (await call(`/status?install=${B}`)).body.status === "none");

// 5. duplicate delivery is ignored
const dupBody = { subscription_id: "sub_1", status: "active", metadata: { install_id: A } };
await hook("subscription.cancelled", dupBody, { id: "msg_dup" });
const afterFirst = JSON.parse(kv.get("lic:" + A)).status;
await hook("subscription.active", { ...dupBody, next_billing_date: next }, { id: "msg_dup" });
ok("duplicate_ignored", JSON.parse(kv.get("lic:" + A)).status === afterFirst && afterFirst === "cancelled");
// cancelled = still paid until period end
ok("cancelled_keeps_until_period_end", (await call(`/status?install=${A}`)).body.status === "active");
// expired = revoked (events without metadata are matched by subscription id)
await hook("subscription.expired", { subscription_id: "sub_1", status: "expired" });
r = await call(`/status?install=${A}`);
ok("expired_revokes", r.body.status === "expired" && !r.body.token);
// renewed again
await hook("subscription.renewed", { subscription_id: "sub_1", status: "active", next_billing_date: next });
ok("renewal_restores", (await call(`/status?install=${A}`)).body.status === "active");

// 6. lifetime purchase for B, then refund
await hook("payment.succeeded", { payment_id: "pay_life", subscription_id: null, status: "succeeded",
  metadata: { install_id: B, plan: "lifetime" }, product_cart: [{ product_id: "pdt_life", quantity: 1 }] });
r = await call(`/status?install=${B}`);
ok("lifetime_active", r.body.status === "active" && r.body.plan === "lifetime");
out.token_B = r.body.token;
await hook("refund.succeeded", { payment_id: "pay_life", refund_id: "ref_1" });
ok("refund_revokes", (await call(`/status?install=${B}`)).body.status === "refunded");

// 7. thank-you page verifies with Dodo directly (webhook not yet arrived) for C
dodo.payments["pay_c"] = { payment_id: "pay_c", status: "succeeded", subscription_id: null,
  metadata: { install_id: C, plan: "lifetime" }, product_cart: [{ product_id: "pdt_life" }] };
r = await call(`/thanks?install=${C}&payment_id=pay_c&status=succeeded`);
ok("thanks_page", r.status === 200 && r.body.includes("Thank you"));
ok("thanks_unlocks", (await call(`/status?install=${C}`)).body.status === "active");
// a payment that belongs to someone else can't be claimed through the thank-you page
dodo.payments["pay_other"] = { payment_id: "pay_other", status: "succeeded", metadata: { install_id: A, plan: "lifetime" } };
await call(`/thanks?install=${D}&payment_id=pay_other`);
ok("thanks_cannot_steal", (await call(`/status?install=${D}`)).body.status === "none");

// 8. licence key activation on a new PC (D)
ok("activate_bad_key", (await call("/activate", { method: "POST", body: JSON.stringify({ install: D, key: "LIC-BAD" }) })).status === 400);
r = await call("/activate", { method: "POST", body: JSON.stringify({ install: D, key: "LIC-GOOD" }) });
ok("activate_good_key", r.status === 200 && r.body.token);
out.token_D = r.body.token;

out.installs = { A, B, C, D };
console.log(JSON.stringify(out));
