// Vorbix Clipper sign-in helper (Cloudflare Worker).
//
// The desktop app can't keep app secrets hidden, and some platforms only accept https return addresses, so
// sign-in goes through here:
//   app  -> GET /start/<platform>?port=<engine port>&nonce=<random>    (opened in the user's browser)
//   here -> platform sign-in page -> GET /callback/<platform>?code=...  (we swap the code for tokens)
//   here -> http://127.0.0.1:<port>/oauth/done#nonce=...&data=...      (tokens go straight back to the app)
// Tokens are never stored here. POST /refresh/<platform> renews short-lived tokens for YouTube, TikTok and X,
// since that also needs the app secret.
//
// Secrets (wrangler secret put NAME): STATE_KEY (any long random string) plus, per platform you set up,
// GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET, TIKTOK_CLIENT_KEY / TIKTOK_CLIENT_SECRET, META_APP_ID / META_APP_SECRET,
// LINKEDIN_CLIENT_ID / LINKEDIN_CLIENT_SECRET, X_CLIENT_ID / X_CLIENT_SECRET.

const GRAPH = "https://graph.facebook.com/v21.0";
const FLOW_TTL = 15 * 60; // seconds a sign-in may take

const PLATFORMS = {
  youtube: {
    keys: ["GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET"],
    authUrl: (env, redirect, state) => q("https://accounts.google.com/o/oauth2/v2/auth", {
      client_id: env.GOOGLE_CLIENT_ID, redirect_uri: redirect, response_type: "code", state,
      scope: "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly",
      access_type: "offline", prompt: "consent", include_granted_scopes: "true",
    }),
    async finish(env, code, redirect) {
      const t = await form("https://oauth2.googleapis.com/token", {
        code, client_id: env.GOOGLE_CLIENT_ID, client_secret: env.GOOGLE_CLIENT_SECRET, redirect_uri: redirect,
        grant_type: "authorization_code",
      });
      if (!t.refresh_token) throw new Error("Google didn't return a refresh token. Remove Vorbix Clipper at myaccount.google.com/permissions and connect again.");
      const ch = await getJson("https://www.googleapis.com/youtube/v3/channels?part=snippet&mine=true", t.access_token);
      const item = (ch.items || [])[0];
      if (!item) throw new Error("This Google account has no YouTube channel yet. Create one on YouTube, then connect again.");
      return [{ display_name: item.snippet.title, credentials: { refresh_token: t.refresh_token, channel_id: item.id } }];
    },
    async refresh(env, rt) {
      const t = await form("https://oauth2.googleapis.com/token", {
        client_id: env.GOOGLE_CLIENT_ID, client_secret: env.GOOGLE_CLIENT_SECRET, refresh_token: rt, grant_type: "refresh_token",
      });
      return { access_token: t.access_token, expires_at: now() + (t.expires_in || 3600) };
    },
  },

  tiktok: {
    keys: ["TIKTOK_CLIENT_KEY", "TIKTOK_CLIENT_SECRET"],
    authUrl: (env, redirect, state) => q("https://www.tiktok.com/v2/auth/authorize/", {
      client_key: env.TIKTOK_CLIENT_KEY, redirect_uri: redirect, response_type: "code", state,
      scope: "user.info.basic,video.publish",
    }),
    async finish(env, code, redirect) {
      const t = tiktokTokens(await form("https://open.tiktokapis.com/v2/oauth/token/", {
        client_key: env.TIKTOK_CLIENT_KEY, client_secret: env.TIKTOK_CLIENT_SECRET, code,
        grant_type: "authorization_code", redirect_uri: redirect,
      }));
      const u = await getJson("https://open.tiktokapis.com/v2/user/info/?fields=open_id,display_name", t.access_token);
      const name = u.data?.user?.display_name || "TikTok";
      return [{ display_name: name, credentials: t }];
    },
    async refresh(env, rt) {
      return tiktokTokens(await form("https://open.tiktokapis.com/v2/oauth/token/", {
        client_key: env.TIKTOK_CLIENT_KEY, client_secret: env.TIKTOK_CLIENT_SECRET, refresh_token: rt, grant_type: "refresh_token",
      }));
    },
  },

  // Facebook and Instagram share one Meta app. Page tokens made from a long-lived user token don't expire.
  facebook: meta("facebook"),
  instagram: meta("instagram"),

  linkedin: {
    keys: ["LINKEDIN_CLIENT_ID", "LINKEDIN_CLIENT_SECRET"],
    authUrl: (env, redirect, state) => q("https://www.linkedin.com/oauth/v2/authorization", {
      response_type: "code", client_id: env.LINKEDIN_CLIENT_ID, redirect_uri: redirect, state,
      scope: "openid profile w_member_social",
    }),
    async finish(env, code, redirect) {
      const t = await form("https://www.linkedin.com/oauth/v2/accessToken", {
        grant_type: "authorization_code", code, client_id: env.LINKEDIN_CLIENT_ID,
        client_secret: env.LINKEDIN_CLIENT_SECRET, redirect_uri: redirect,
      });
      const me = await getJson("https://api.linkedin.com/v2/userinfo", t.access_token);
      return [{ display_name: me.name || "LinkedIn", credentials: {
        access_token: t.access_token, author_urn: `urn:li:person:${me.sub}`,
        expires_at: now() + (t.expires_in || 5184000),
      } }];
    },
  },

  x: {
    keys: ["X_CLIENT_ID", "X_CLIENT_SECRET"],
    pkce: true,
    authUrl: (env, redirect, state, challenge) => q("https://x.com/i/oauth2/authorize", {
      response_type: "code", client_id: env.X_CLIENT_ID, redirect_uri: redirect, state,
      scope: "tweet.read tweet.write users.read media.write offline.access",
      code_challenge: challenge, code_challenge_method: "S256",
    }),
    async finish(env, code, redirect, verifier) {
      const t = xTokens(await form("https://api.x.com/2/oauth2/token", {
        code, grant_type: "authorization_code", redirect_uri: redirect, code_verifier: verifier, client_id: env.X_CLIENT_ID,
      }, basic(env.X_CLIENT_ID, env.X_CLIENT_SECRET)));
      const me = await getJson("https://api.x.com/2/users/me", t.access_token);
      return [{ display_name: "@" + (me.data?.username || "x"), credentials: t }];
    },
    async refresh(env, rt) {
      return xTokens(await form("https://api.x.com/2/oauth2/token", {
        refresh_token: rt, grant_type: "refresh_token", client_id: env.X_CLIENT_ID,
      }, basic(env.X_CLIENT_ID, env.X_CLIENT_SECRET)));
    },
  },
};

function meta(kind) {
  return {
    keys: ["META_APP_ID", "META_APP_SECRET"],
    authUrl: (env, redirect, state) => q("https://www.facebook.com/v21.0/dialog/oauth", {
      client_id: env.META_APP_ID, redirect_uri: redirect, state, response_type: "code",
      scope: kind === "instagram"
        ? "pages_show_list,pages_read_engagement,business_management,instagram_basic,instagram_content_publish"
        : "pages_show_list,pages_read_engagement,pages_manage_posts,business_management",
    }),
    async finish(env, code, redirect) {
      const short = await getJson(q(`${GRAPH}/oauth/access_token`, {
        client_id: env.META_APP_ID, client_secret: env.META_APP_SECRET, redirect_uri: redirect, code,
      }));
      const long = await getJson(q(`${GRAPH}/oauth/access_token`, {
        grant_type: "fb_exchange_token", client_id: env.META_APP_ID, client_secret: env.META_APP_SECRET,
        fb_exchange_token: short.access_token,
      }));
      const pages = await getJson(q(`${GRAPH}/me/accounts`, {
        fields: "id,name,access_token,instagram_business_account{id,username}", limit: "100", access_token: long.access_token,
      }));
      const list = pages.data || [];
      if (kind === "facebook") {
        if (!list.length) throw new Error("No Facebook Pages found. Posting needs a Page you manage, and you must tick it when Facebook asks which Pages to share.");
        return list.map((p) => ({ display_name: p.name, credentials: { access_token: p.access_token, page_id: p.id } }));
      }
      const ig = list.filter((p) => p.instagram_business_account);
      if (!ig.length) throw new Error("No Instagram professional account found. Switch your Instagram to a Business or Creator account and link it to a Facebook Page, then connect again.");
      return ig.map((p) => ({
        display_name: "@" + (p.instagram_business_account.username || p.name),
        credentials: { access_token: p.access_token, ig_user_id: p.instagram_business_account.id },
      }));
    },
  };
}

// ---------------------------------------------------------------- request handling
export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const [, action, platform] = url.pathname.split("/");
    try {
      if (request.method === "GET" && (url.pathname === "/" || action === "status")) return status(env);
      if (request.method === "GET" && action === "privacy") return page("Privacy", PRIVACY);
      if (request.method === "GET" && action === "start") return await start(url, env, platform);
      if (request.method === "GET" && action === "callback") return await callback(url, env, platform);
      if (request.method === "POST" && action === "refresh") return await refresh(request, env, platform);
      return new Response("Not found", { status: 404 });
    } catch (e) {
      return page("Sign-in problem", `<p>${esc(e.message || String(e))}</p>`, 400);
    }
  },
};

function configured(env, p) {
  return !!(PLATFORMS[p] && env.STATE_KEY && PLATFORMS[p].keys.every((k) => env[k]));
}

function status(env) {
  const ready = Object.fromEntries(Object.keys(PLATFORMS).map((p) => [p, configured(env, p)]));
  return new Response(JSON.stringify({ service: "vorbix-auth", ready }), {
    headers: { "content-type": "application/json", "access-control-allow-origin": "*" },
  });
}

async function start(url, env, p) {
  const port = Number(url.searchParams.get("port"));
  const nonce = url.searchParams.get("nonce") || "";
  if (!PLATFORMS[p]) throw new Error("Unknown platform.");
  if (!Number.isInteger(port) || port < 1024 || port > 65535 || !/^[A-Za-z0-9_-]{16,64}$/.test(nonce)) {
    throw new Error("This sign-in link is broken. Start again from the Connect button in Vorbix Clipper.");
  }
  if (!configured(env, p)) {
    throw new Error(`Sign-in for ${p} isn't set up on this server yet. The server owner needs to add the platform's app keys.`);
  }
  const flow = { p, port, nonce, exp: now() + FLOW_TTL };
  let challenge;
  if (PLATFORMS[p].pkce) {
    flow.v = b64url(crypto.getRandomValues(new Uint8Array(32)));
    challenge = b64url(new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(flow.v))));
  }
  const state = await seal(env, flow);
  return Response.redirect(PLATFORMS[p].authUrl(env, redirectUri(url, p), state, challenge), 302);
}

async function callback(url, env, p) {
  const flow = await unseal(env, url.searchParams.get("state") || "");
  if (!flow || flow.p !== p || flow.exp < now()) {
    throw new Error("This sign-in took too long or the link was changed. Start again from the Connect button in Vorbix Clipper.");
  }
  const back = (frag) => Response.redirect(`http://127.0.0.1:${flow.port}/oauth/done#${new URLSearchParams({ nonce: flow.nonce, ...frag })}`, 302);
  const denied = url.searchParams.get("error_description") || url.searchParams.get("error_message") || url.searchParams.get("error");
  if (denied) return back({ error: `Sign-in was cancelled or refused: ${denied}` });
  const code = url.searchParams.get("code");
  if (!code) return back({ error: "The platform didn't send a sign-in code back." });
  try {
    const accounts = await PLATFORMS[p].finish(env, code, redirectUri(url, p), flow.v);
    return back({ data: b64url(new TextEncoder().encode(JSON.stringify({ platform: p, accounts }))) });
  } catch (e) {
    return back({ error: e.message || String(e) });
  }
}

async function refresh(request, env, p) {
  const def = PLATFORMS[p];
  if (!def || !def.refresh || !configured(env, p)) return json({ error: "Refresh isn't available for this platform." }, 400);
  let body;
  try { body = await request.json(); } catch { body = {}; }
  if (typeof body.refresh_token !== "string" || !body.refresh_token) return json({ error: "refresh_token is required" }, 400);
  try {
    return json(await def.refresh(env, body.refresh_token));
  } catch (e) {
    return json({ error: e.message || String(e) }, 400);
  }
}

// ---------------------------------------------------------------- helpers
const now = () => Math.floor(Date.now() / 1000);
const redirectUri = (url, p) => `${url.origin}/callback/${p}`;
const q = (base, params) => `${base}?${new URLSearchParams(params)}`;
const basic = (id, secret) => ({ authorization: "Basic " + btoa(`${id}:${secret}`) });
const json = (x, s = 200) => new Response(JSON.stringify(x), { status: s, headers: { "content-type": "application/json" } });
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

function tiktokTokens(t) {
  return { access_token: t.access_token, refresh_token: t.refresh_token, open_id: t.open_id, expires_at: now() + (t.expires_in || 86400) };
}

function xTokens(t) {
  return { access_token: t.access_token, refresh_token: t.refresh_token, expires_at: now() + (t.expires_in || 7200) };
}

async function readJson(r) {
  const text = await r.text();
  let body;
  try { body = JSON.parse(text); } catch { body = { raw: text.slice(0, 300) }; }
  // TikTok wraps every reply in error:{code:"ok"} even on success.
  const failed = !r.ok || (body.error && body.error.code !== "ok");
  if (failed) {
    const msg = body.error_description || body.error?.message || body.message || body.error?.code ||
      (typeof body.error === "string" ? body.error : "") || `${r.status} ${body.raw || ""}`;
    throw new Error(`The platform said: ${msg}`.trim());
  }
  return body;
}

async function form(endpoint, params, headers = {}) {
  return readJson(await fetch(endpoint, {
    method: "POST", body: new URLSearchParams(params),
    headers: { "content-type": "application/x-www-form-urlencoded", accept: "application/json", ...headers },
  }));
}

async function getJson(endpoint, token) {
  return readJson(await fetch(endpoint, { headers: token ? { authorization: `Bearer ${token}` } : {} }));
}

function b64url(bytes) {
  let s = "";
  for (const b of bytes) s += String.fromCharCode(b);
  return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function unb64url(s) {
  const bin = atob(s.replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from(bin, (c) => c.charCodeAt(0));
}

// The sign-in state is encrypted so nobody can change where tokens are sent or read the X PKCE verifier.
async function key(env) {
  const raw = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(env.STATE_KEY));
  return crypto.subtle.importKey("raw", raw, "AES-GCM", false, ["encrypt", "decrypt"]);
}

async function seal(env, obj) {
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const ct = new Uint8Array(await crypto.subtle.encrypt({ name: "AES-GCM", iv }, await key(env), new TextEncoder().encode(JSON.stringify(obj))));
  return b64url(iv) + "." + b64url(ct);
}

async function unseal(env, state) {
  try {
    const [iv, ct] = state.split(".");
    const pt = await crypto.subtle.decrypt({ name: "AES-GCM", iv: unb64url(iv) }, await key(env), unb64url(ct));
    return JSON.parse(new TextDecoder().decode(pt));
  } catch {
    return null;
  }
}

function page(title, body, status = 200) {
  return new Response(`<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>${esc(title)} · Vorbix Clipper</title>
<style>body{font:16px/1.5 system-ui,sans-serif;background:#0b1020;color:#e6e9f5;max-width:680px;margin:48px auto;padding:0 20px}
h1{background:linear-gradient(90deg,#8b5cf6,#3b82f6);-webkit-background-clip:text;color:transparent}a{color:#93c5fd}</style>
<h1>${esc(title)}</h1>${body}`, { status, headers: { "content-type": "text/html; charset=utf-8" } });
}

const PRIVACY = `<p>Vorbix Clipper is a free, open-source app that runs on your own computer. This sign-in service exists only
so the app can connect to your social accounts when you click <b>Connect</b>.</p>
<ul><li>When you sign in, the platform sends a one-time code here. We swap it for access tokens and send them straight back
to the Vorbix Clipper app on your computer. We don't store, log, sell or share your tokens or any account data.</li>
<li>The app uses the tokens only to upload and publish the clips you choose to post, and to show which account is connected.</li>
<li>Your tokens are saved only on your computer. Click <b>Disconnect</b> in the app, or remove Vorbix Clipper from the
platform's connected-apps settings, to revoke access at any time.</li>
<li>To have any data removed, disconnect the app as above; nothing is kept on this server.</li></ul>
<p>Source code: <a href="https://github.com/DaVarnison/vorbix-clipper">github.com/DaVarnison/vorbix-clipper</a></p>`;
