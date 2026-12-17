# AI News Alerts

A personal filter for AI, ML, deep learning, data science and security news.
It checks ~20 sources 3 times a day (8 AM, 2 PM, 8 PM IST), asks Claude to score each new item against
your profile (hype and drama get scored down), and:

- **emails you instantly** when something scores 8+/10 (major release, exploited CVE in
  common tooling, breakthrough paper),
- sends **one daily digest** with everything that scored 6+, plus new arXiv papers and
  journal articles filtered to your topics,
- publishes **AI Radar**, an installable web app (GitHub Pages) with every kept item,
  filters, search, read/unread, saved items and desktop notifications while it's open.

Runs free on GitHub Actions + GitHub Pages. No server to manage.

## How it works

| Piece | File |
|---|---|
| Your interests, thresholds, feed list | `config.yaml` |
| Fetch RSS, Hacker News, HF Daily Papers, CISA KEV | `newsbot/sources.py` |
| Claude scoring (falls back to keywords if no key) | `newsbot/scoring.py` |
| De-duplication + seen-items state | `newsbot/state.py`, `state/state.json` |
| Email (Gmail SMTP) | `newsbot/mailer.py` |
| Every-10-min alert run / daily digest run | `.github/workflows/*.yml` |
| Web app (reads `items.json` / `status.json`) | `docs/` |

## Setup (about 10 minutes)

### 1. Pick how Claude scores the news (one of these)

**A. Your Claude subscription (Pro / Max) - no API key.** On your own computer:

```bash
npm install -g @anthropic-ai/claude-code   # or see https://code.claude.com/docs/en/setup
claude setup-token
```

It opens a browser sign-in and prints a token valid for one year. Save it as the
`CLAUDE_CODE_OAUTH_TOKEN` secret (step 3). Usage counts against your plan's limits.
The model is set by `scoring.subscription_model` in `config.yaml` (default `sonnet`).

**B. An Anthropic API key** from https://platform.claude.com -> API keys, saved as
`ANTHROPIC_API_KEY`. Pay-as-you-go; model set by `scoring.model`.

With neither, it still runs, using a crude keyword score (no instant alerts).

### 2. Gmail App Password

Turn on 2-Step Verification on the Google account that will send the mail, then create
an App Password at https://myaccount.google.com/apppasswords.

### 3. Add repository secrets

Settings -> Secrets and variables -> Actions -> New repository secret:
- `CLAUDE_CODE_OAUTH_TOKEN` **or** `ANTHROPIC_API_KEY`
- `SMTP_USER` (the Gmail address that sends)
- `SMTP_PASSWORD` (the 16-character App Password)
- `MAIL_TO` (where alerts go; can be the same address)

### 4. Turn on the web app

Settings -> Pages -> Build and deployment -> Source: *Deploy from a branch*,
Branch: `main`, folder `/docs`. The app appears at
`https://<your-user>.github.io/<repo>/`. Open it on your phone and use
"Add to Home Screen" to install it like an app.

### 5. Start it

Actions tab -> enable workflows -> run **news-alerts** once by hand.
   The first run only looks at the last 24 hours and sends no instant alerts, so you
   are not flooded with backlog.

## Tuning

- Too many alerts? Raise `alert_threshold` to 9. Too few? Lower to 7.
- Change the digest time in `.github/workflows/digest.yml` (cron is in UTC).
- Cheaper scoring: set `scoring.model: claude-haiku-5-5`.
- Add any RSS/Atom feed (including `https://github.com/<org>/<repo>/releases.atom`
  for release notes of tools you depend on) to `sources`.

## Run locally

```bash
pip install -r requirements.txt
python -m newsbot.main alert --dry-run    # prints instead of emailing, saves nothing
python -m newsbot.main digest --dry-run
```

## Known limits

- Checks run 3 times a day, so an "alert" arrives at the next check after the news breaks.
  For faster alerts, change the cron in `.github/workflows/alerts.yml`.
- Some labs (e.g. Anthropic, Meta AI) publish no RSS feed; Hacker News usually catches their
  big announcements.
