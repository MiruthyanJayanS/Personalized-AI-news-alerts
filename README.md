# AI News Alerts

A personal filter for AI, ML, deep learning, data science and security news.
It checks ~20 sources every 10 minutes, asks Claude to score each new item against
your profile (hype and drama get scored down), and:

- **emails you instantly** when something scores 8+/10 (major release, exploited CVE in
  common tooling, breakthrough paper),
- sends **one daily digest** with everything that scored 6+, plus new arXiv papers and
  journal articles filtered to your topics,
- keeps a browsable **archive page** at `archive/index.html`.

Runs free on GitHub Actions. No server to manage.

## How it works

| Piece | File |
|---|---|
| Your interests, thresholds, feed list | `config.yaml` |
| Fetch RSS, Hacker News, HF Daily Papers, CISA KEV | `newsbot/sources.py` |
| Claude scoring (falls back to keywords if no key) | `newsbot/scoring.py` |
| De-duplication + seen-items state | `newsbot/state.py`, `state/state.json` |
| Email (Gmail SMTP) | `newsbot/mailer.py` |
| Every-10-min alert run / daily digest run | `.github/workflows/*.yml` |

## Setup (about 10 minutes)

1. **Gmail App Password**: turn on 2-Step Verification on the Google account that will send
   the mail, then create an App Password at https://myaccount.google.com/apppasswords.
2. **Anthropic API key**: https://console.anthropic.com/ -> API keys.
3. In the GitHub repo: Settings -> Secrets and variables -> Actions -> New repository secret:
   - `ANTHROPIC_API_KEY`
   - `SMTP_USER` (the Gmail address that sends)
   - `SMTP_PASSWORD` (the 16-character App Password)
   - `MAIL_TO` (where alerts go; can be the same address)
4. Actions tab -> enable workflows -> run **news-alerts** once by hand.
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

- GitHub's scheduler can delay runs by several minutes when busy, so "instant" means
  roughly 10-20 minutes after the source publishes.
- Some labs (e.g. Anthropic, Meta AI) publish no RSS feed; Hacker News usually catches their
  big announcements.
