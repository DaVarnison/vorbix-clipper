# Social sign-in setup

The **Connect** buttons in Vorbix Clipper's Social scheduler sign in through this small Cloudflare Worker
(`vorbix-auth`). It holds each platform's developer-app keys, swaps the sign-in code for tokens and sends them
straight back to the app on the user's computer. Nothing is stored on the server.

- Live at: **https://vorbix-auth.varnison.workers.dev** (`/status` shows which platforms are set up)
- Privacy policy for the platform forms: **https://vorbix-auth.varnison.workers.dev/privacy**

A platform's button stays greyed out ("Not set up yet") until its two keys are added to the worker.

## Adding keys to the worker

Cloudflare dashboard → **Workers & Pages** → **vorbix-auth** → **Settings** → **Variables and Secrets** →
**Add** → type **Secret**. Use exactly these names:

| Platform | Secret names |
|---|---|
| YouTube | `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` |
| TikTok | `TIKTOK_CLIENT_KEY`, `TIKTOK_CLIENT_SECRET` |
| Instagram + Facebook | `META_APP_ID`, `META_APP_SECRET` |
| LinkedIn | `LINKEDIN_CLIENT_ID`, `LINKEDIN_CLIENT_SECRET` |
| X | `X_CLIENT_ID`, `X_CLIENT_SECRET` |

`STATE_KEY` is already set (a random key that protects the sign-in links). Don't remove it.

## Redirect (callback) URLs

Each platform asks for the address it sends people back to after they sign in. Paste the matching one:

```
https://vorbix-auth.varnison.workers.dev/callback/youtube
https://vorbix-auth.varnison.workers.dev/callback/tiktok
https://vorbix-auth.varnison.workers.dev/callback/facebook
https://vorbix-auth.varnison.workers.dev/callback/instagram
https://vorbix-auth.varnison.workers.dev/callback/linkedin
https://vorbix-auth.varnison.workers.dev/callback/x
```

## YouTube (Google Cloud)

1. Go to console.cloud.google.com and create a project, for example "Vorbix Clipper".
2. **APIs & Services → Library**: enable **YouTube Data API v3**.
3. **Google Auth Platform** (OAuth consent screen): set it up as **External**. Enter the app name, your support
   email and the privacy policy URL above.
4. **Data access**: add the scopes `.../auth/youtube.upload` and `.../auth/youtube.readonly`.
5. **Audience**: while the app is in **Testing**, add the Google accounts that may connect (you and your
   friends). There's a limit of 100.
6. **Clients → Create client**: choose **Web application** and add the YouTube redirect URL. Copy the
   **Client ID** and **Client secret** into the worker.

Limits while Google hasn't verified the app:
- In Testing, sign-ins expire after 7 days.
- Switching to **In production** removes that expiry, but users see an "unverified app" warning until Google
  verifies the app.
- YouTube may keep uploads private until the project passes YouTube's API audit (a form in the Google Cloud
  console).

## TikTok

1. Go to developers.tiktok.com → **Manage apps** → create an app. Fill in its details, including the privacy
   policy URL above and a terms of service URL.
2. Add **Login Kit**: choose platform **Web** and add the TikTok redirect URL.
3. Add **Content Posting API** and turn on **Direct Post**.
4. Scopes: `user.info.basic` and `video.publish`.
5. Copy the **Client key** and **Client secret** into the worker.

While the app is unaudited, only accounts added as sandbox or target users can connect, and posts are private
(`SELF_ONLY`). Submit the app for review to post publicly.

## Instagram and Facebook (one Meta app)

1. Go to developers.facebook.com → **My Apps → Create app**. Pick the use cases for managing a Facebook Page and
   publishing to Instagram, or the **Business** type.
2. Add **Facebook Login** (or **Facebook Login for Business**). Under **Valid OAuth Redirect URIs**, add both
   the facebook and instagram redirect URLs.
3. **App settings → Basic**: add the privacy policy URL, then copy the **App ID** and **App secret** into the
   worker.
4. The permissions the app asks for are `pages_show_list`, `pages_read_engagement`, `pages_manage_posts`,
   `business_management`, `instagram_basic` and `instagram_content_publish`.

In Development mode, only people with a role on the app can connect: add friends under **App roles** as testers.
For everyone else, switch the app to Live after **App Review** for those permissions (Meta also asks for business
verification).

Requirements:
- Instagram must be a **Business or Creator** account linked to a Facebook Page.
- Facebook posting needs a **Page**, not a personal profile.

## LinkedIn

1. Go to linkedin.com/developers/apps → **Create app**. LinkedIn requires a LinkedIn Page to attach it to; you
   can create one.
2. **Products**: add **Sign In with LinkedIn using OpenID Connect** and **Share on LinkedIn**.
3. **Auth**: add the LinkedIn redirect URL, then copy the **Client ID** and **Primary Client Secret** into the
   worker.

LinkedIn sign-ins last 60 days. The app shows how many days are left; connecting again renews it.

## X

1. Go to developer.x.com → **Projects & Apps** → your app → **User authentication settings → Set up**.
2. Choose **Read and write** permissions and **Web App, Automated App or Bot** (a confidential client). Add the
   X redirect URL and a website URL.
3. **Keys and tokens**: copy the **OAuth 2.0 Client ID** and **Client Secret** into the worker.

How many posts and video uploads you get depends on your X API plan, so check its limits.

## Redeploying the worker

The code is in `src/index.js`. To deploy changes (Node required):

```
cd auth-worker
npx wrangler login
npx wrangler deploy
```

Deploying keeps the secrets that are already set. If you host your own copy, set `VORBIX_AUTH_URL` when running
the app to point it at your worker.
