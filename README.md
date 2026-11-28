# Hunter of Jobs

Finds relevant jobs, tailors your resume to each one with a local AI model (or Claude), and
emails applications where the posting asks for applications by email.

**New here? Read [GUIDE.md](GUIDE.md)** for a plain-language explanation and step-by-step setup.

```
LinkedIn alert emails (Gmail) ─┐
Indeed alert emails (Gmail) ───┤
Greenhouse boards ─────────────┼─> filter -> score (LLM) -> tailor (LLM) -> verify -> PDF
Lever boards ──────────────────┘                                                   │
                                 posting gives an apply email? ── yes -> send (daily cap)
                                                                 └─ no  -> "manual": PDF + apply link
```

## What it does not do, and why

- **It never logs into LinkedIn**, never uses your account, and never uses Easy Apply. It
  reads the job-alert emails LinkedIn already sends you, then looks up the full posting on
  the company's public Greenhouse/Lever board.
- **It never loads indeed.com either.** It reads Indeed's job-alert emails
  (`donotreply@jobalert.indeed.com`) and looks each job up on the company's Greenhouse/Lever
  board. Indeed's job pages refuse anything that isn't a real browser, so there is no page
  fetch: an Indeed job no board has goes to `needs_description` and you paste it from the menu.
- **Optional: public LinkedIn job pages.** With `sources.linkedin_alerts.fetch_pages: true`,
  jobs that aren't on a company board get their description from the job's public,
  logged-out LinkedIn page: one page every 4 seconds, up to `max_pages_per_run`. LinkedIn's
  User Agreement doesn't allow automated access, so this is off by default and is your call.
  LinkedIn often blocks it; when it does, the run stops asking and the remaining jobs wait
  for the next run, or for you to paste them from the menu. The page's title and company
  replace the ones read from the email, which fixes titles the model misread.
- **It only auto-sends by email**, and only to an address that appears word-for-word in the
  posting as the place to send applications. Most postings use web forms. Those end up in
  `manual` with the tailored PDF and the link, so you can apply in about 30 seconds.
- **It does not submit web forms for you.** Greenhouse and Lever both put a bot check on
  their public application forms (invisible reCAPTCHA / hCaptcha), so a scripted submit is
  blocked or thrown out. Instead, `jobagent apply` opens the real form in a visible browser,
  fills every field your resume already proves, attaches the tailored PDF, and leaves the
  captcha and the final Submit click to you. Nothing is guessed: an answer that isn't on your
  resume or in `applying.profile` stays blank and is listed for you.
- **It never invents experience.** Employers, titles, dates and education are copied from
  your base resume in code. Skills must already be on it. New numbers are rejected. A second
  model pass then checks every claim. A job that fails the checks is marked `error` and is
  never sent.

## Setup

```bash
git clone https://github.com/iwasatapex/hunter-of-jobs.git && cd hunter-of-jobs
# either: let ./jobagent create .venv on first run, or install into a Python you already use
#   (e.g. a conda env) and set JOBAGENT_PYTHON=/path/to/that/python in .env:
#   /path/to/that/python -m pip install -r requirements.txt
cp config.example.yaml config.yaml   # set your target titles, locations, boards
cp .env.example .env                 # API key + Gmail app password
```

**Gmail app password:** Google Account → Security → 2-Step Verification (must be on) →
App passwords → create one → paste the 16 characters into `.env`. It is used for IMAP
(reading alerts) and SMTP (sending).

**LinkedIn alerts:** on LinkedIn, search your target role, switch on "Set alert", and choose
email delivery (daily). Turn on IMAP in Gmail settings → Forwarding and POP/IMAP.

**Indeed alerts:** on Indeed, search your target role and turn on "Get new jobs for this
search by email", sent to the same Gmail. `sources.indeed_alerts.enabled` turns this on or off.

**Job boards:** add companies you like to `sources.greenhouse` / `sources.lever` in
`config.yaml`. The name comes from their careers URL, for example
`job-boards.greenhouse.io/stripe` → `stripe`.

**Prefilled applying:** `jobagent apply` needs Playwright plus Chromium (or Chrome). `./jobagent`
installs the Python package with the rest; if it can't find a browser, run
`playwright install chromium` or install Chromium from your package manager. Fill in
`applying.profile` in `config.yaml` with the answers you're happy to give to common questions
(work authorization, notice period, salary expectation…). Anything you leave empty is left
blank on the form, never guessed. Set `applying.autofill: false` to turn this off.

## Use

One command:

```bash
jobagent
```

It opens a menu. Type a number and press Enter:

| # | What it does |
|---|---|
| 1 | **Find new jobs and tailor resumes.** Reads LinkedIn and Indeed alerts and job boards, filters by keywords (free), then scores and tailors up to *Jobs per run* jobs. |
| 2 | **Score jobs already found.** Same, without fetching. Use it to work through a backlog. |
| 3 | **Review results.** Open each tailored resume or job link, read the email, mark "I applied", skip a job, retry errors, "tailor anyway" a job the model scored low, or paste the description for a LinkedIn job that had no public posting. |
| 4 | **Send ready applications.** Shows the list and asks before sending anything. Respects the daily limit. |
| 5 | **Add a job by hand.** Paste any job description (LinkedIn, Naukri, a company site) and tailor for it. |
| 6 | **Check Gmail connection.** Reads only, sends nothing. |
| 7 | **Settings.** Dry run or auto-send, jobs per run, live view, minimum score, daily limit, attachments, model. Saved to `config.yaml` with its comments kept. |
| 8 | **Open resumes folder.** |
| 9 | **Find, tailor and send.** Does option 1, then emails every job that ends up ready, including ones left from earlier runs. It asks once before it starts, works even in dry-run mode, and keeps to the daily limit. |
| a | **Apply now (prefilled).** Walks through every tailored job you apply to yourself, best score first. On Greenhouse/Lever it opens the form in a visible browser, fills what your resume proves, attaches the PDF, and leaves the captcha and Submit to you. On other sites it opens the page, shows the PDF in the file manager and copies the cover letter. Then it asks applied / skip / later / stop. |
| m | **Switch model.** Pick any model installed in Ollama, or Claude. Same as Settings → Model. |

Ctrl+C during any run stops it and returns to the menu. Finished work is always kept.

`jobagent` lives in this folder and is linked from `~/.local/bin/jobagent`, so it works from
any directory. Remove that link to uninstall the command.

### First-time setup

```bash
jobagent init-resume ~/Documents/resume.pdf   # then CHECK data/base_resume.json
```

### Subcommands (for scripts and timers)

```bash
jobagent run [--dry-run|--send] [--limit N] [--live] [--no-fetch]
jobagent apply [job-id] [--dry-run]      # prefill a Greenhouse/Lever form in your browser
jobagent list [--status ready manual …] [-v]
jobagent send | skip <job-id> | check-email
jobagent add --company "Acme" --title "Data Analyst" --url https://… < description.txt
```

Statuses: `new` (waiting), `filtered` (keyword filter), `needs_description` (LinkedIn/Indeed job
with no public posting), `duplicate`, `low_match`, `error`, `manual` (tailored, apply on the
website), `ready` (email prepared), `sent`, `applied` (you applied yourself), `skipped_by_user`.

## Run it daily (systemd user timer)

```bash
mkdir -p ~/.config/systemd/user
cat > ~/.config/systemd/user/job-agent.service <<EOF
[Service]
Type=oneshot
WorkingDirectory=$PWD
ExecStart=$PWD/jobagent run
EOF
cat > ~/.config/systemd/user/job-agent.timer <<EOF
[Timer]
OnCalendar=*-*-* 09:00
Persistent=true
[Install]
WantedBy=timers.target
EOF
systemctl --user daemon-reload && systemctl --user enable --now job-agent.timer
journalctl --user -u job-agent -n 100     # see the last run
```

## Cost

Runs on local models through Ollama by default, so it costs nothing: `llm.model` scores,
tailors and fact-checks, and `llm.email_model` is only a backup for alert emails in an
unfamiliar layout. Set `llm.provider: openrouter` (with `OPENROUTER_API_KEY` in `.env`) to send
scoring, tailoring and fact-checking to the cloud. By default `llm.openrouter_model` is
`openrouter/free`, which lets OpenRouter pick a free model for each request (50 requests a day,
about 12-15 jobs). A busy model is retried twice;
when the daily limit or credit runs out, the rest of the run uses `llm.model` locally, and alert
emails are always read locally. Set `llm.provider: claude` to use `claude-opus-5-5` instead (needs
`ANTHROPIC_API_KEY`). With Claude, jobs dropped by the keyword prefilter cost nothing. Scoring a job
is one short call. Tailoring is two or three calls (tailor, verify, maybe one retry), only
for jobs above `min_score`. The base resume is cached across calls. Keep the prefilter tight
(`target_titles`, `exclude_title_words`, `locations`) so tokens go to jobs that matter.

## Tests

```bash
python -m pip install pytest && python -m pytest -q   # with the same Python that runs the tool
```

## License

MIT. See [LICENSE](LICENSE).
