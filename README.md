# Bookmarklet Lab V3 — Verified Website & JavaScript Studio

A small, private Render web service. Chromium renders a page on the server and sends JPEG screenshots to the UI; mouse and scrolling actions can be sent back. No iframe, no extensions or local browser developer tools. Built-in retro themes and a cosmetic CSS editor. It includes a JavaScript / bookmarklet editor for the demo or an explicitly verified website. It is not an unrestricted web proxy. Do not use it to bypass school or family restrictions.

## Deploy on Render (free)
1. Extract the ZIP and upload all files to the root of a GitHub repository. Keep `Dockerfile` and `requirements.txt` beside `app.py`.
2. Go to the Render dashboard, select New > Web Service, connect the repository, and select Docker runtime and Free instance type. Leave Docker command and root directory at defaults if the files are at the repository root.
3. Under Environment, add `LAB_PASSWORD` with a unique random value of at least 12 characters. Never commit this password to GitHub. Optional: set Health Check Path to `/health`.
4. Deploy. Open the assigned `onrender.com` address, enter your lab password, and select the built-in demo. Click Open, then pick a preset, enter cosmetic CSS, or paste trusted JavaScript / a bookmarklet and click Execute JavaScript. Reopen the page to undo JavaScript changes. Use Refresh view to capture later page changes.
5. Free instances can sleep and Chromium may exceed the 512 MB memory limit. There is one browser session shared by authenticated users, intended for one tester. Do not share the lab password. No sign-ins or sensitive data in the preview. Render's live deployment is not verified by the author.

## Optional: test a website you own
The external site must explicitly opt in. Set `APPROVED_URL` to an HTTPS page you control, and `SITE_VERIFICATION_TOKEN` to a random string of 16+ characters. Publish that exact string as plain text at `https://YOUR-DOMAIN/.well-known/bookmarklet-lab.txt`, without redirects. Redeploy and choose Verified website. Enter a URL on that same verified HTTPS origin in the new URL box, or leave it empty to use APPROVED_URL. Only that origin can be fetched, only GET/HEAD, with no redirects, credentials, third-party resources, service workers or WebSockets. Private IPs are rejected. Dynamic sites relying on other origins, cookies, authentication, or writes will not work. The site can also forbid injected CSS via its own policy. Blooket and other third-party websites cannot be loaded without the website owner's opt-in. This is a development tool, not hardened for public or untrusted workloads.

## Local development
`pip install -r requirements.txt`; `python -m playwright install chromium`; set `LAB_PASSWORD`; run `uvicorn app:app --port 10000`. If using a system Chromium executable, set `CHROMIUM_PATH` to its path. Open localhost port 10000.

CSS properties are restricted to cosmetic styles. JavaScript is evaluated inside the isolated test page, not in the server or viewer. Scripts cannot make normal external network requests; a 5-second evaluation timeout closes the test browser. Only run trusted code, and never use this service for logins or secrets. This is not a hardened arbitrary-code sandbox. The website may block evaluation via its own security policy. The preview is a screenshot, not streaming video.
