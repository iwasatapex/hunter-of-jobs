# Hunter of Jobs: a simple guide

## What it is

Hunter of Jobs is a helper that looks for jobs for you, every day.

It:

1. **Finds jobs.** It reads the LinkedIn and Indeed job-alert emails in your Gmail, plus the job pages of a
   few companies (Groww, Databricks, Okta, Druva, CRED, Meesho, Paytm, Zeta).
2. **Throws out the ones that don't fit.** It checks each job title and location against
   your list: Data Analyst, Business Analyst, BI, MIS and so on, in Delhi NCR or remote.
   Jobs with "Senior", "Manager", "Intern" and similar words in the title are skipped.
3. **Gets the full job description.** It looks for the same job on the company's own job
   board, and for LinkedIn jobs it can read the job's public LinkedIn page, without logging
   in. Indeed doesn't let programs read its job pages, so an Indeed job that isn't on a
   company board waits as "Need the job description" for you to paste.
4. **Scores each job** from 0 to 100 against your resume.
5. **Writes a custom resume and a short email** for every job that scores 70 or more.
   It only reorders and rewrites what's already on your real resume. It never invents
   jobs, dates, skills or numbers, and a second check removes anything it can't back up.
6. **Sends the email for you**, but only when the job posting gives an email address to
   apply to. Most LinkedIn jobs don't, so for those it saves the custom resume as a PDF
   and you apply yourself.
7. **Fills the application form for you** when the job is on Greenhouse or Lever. It opens
   the real form in your browser, types your details and attaches the resume, then leaves
   the captcha and the Submit button to you. It never guesses an answer: anything it doesn't
   know stays blank and is listed for you to fill.

All the AI runs on your own laptop (through Ollama), so it's free and private.

## Setting it up (only once)

You only do this on a new laptop, or if you're setting it up for someone else. On this
laptop it's already done.

### What you need

- A Linux laptop with about **25 GB of free disk space** and **16 GB of RAM or more**
  (the AI model is big).
- A **Gmail account** with **2-Step Verification** turned on.
- **LinkedIn and/or Indeed job alerts** sent to that Gmail address (step 6).

### Step 1: Install Python and Ollama

Python is usually already installed. Check by typing `python3 --version`.

Ollama is the program that runs the AI on your laptop. Install it with:

```
curl -fsSL https://ollama.com/install.sh | sh
```

### Step 2: Download the AI models

```
ollama pull ornith:35b
ollama pull hf.co/XHToken/Spark-X2.6-4B-GGUF:Q8_0
```

The first one does all the real work (about 21 GB, so it takes a while). The second one
is a small backup. If Ollama can't find `ornith:35b`, download another model of a
similar size, then choose it later with **m** in the menu.

### Step 3: Download the project

Open a terminal in the folder where you want it, then type:

```
git clone https://github.com/iwasatapex/hunter-of-jobs.git
cd hunter-of-jobs
```

Make the `jobagent` command work from any folder:

```
mkdir -p ~/.local/bin
ln -sf "$PWD/jobagent" ~/.local/bin/jobagent
```

The first time you run `jobagent`, it sets up everything else it needs by itself. This takes
a minute.

**Using conda?** You can use one of your conda environments instead. Install the packages into
it with `conda activate myenv` and then `pip install -r requirements.txt`. Then, in step 5, also
add this line to `.env` (with your environment's name):

```
JOBAGENT_PYTHON=~/miniconda3/envs/myenv/bin/python
```

### Step 4: Create your settings files

```
cp config.example.yaml config.yaml
cp .env.example .env
```

### Step 5: Connect Gmail

Hunter of Jobs needs an **app password**: a special 16-letter password just for this tool.
Your normal Gmail password won't work.

1. Go to your Google Account → **Security** → **2-Step Verification** → **App passwords**.
2. Create one (call it "Hunter of Jobs") and copy the 16 letters.
3. Open the `.env` file and fill in:
   ```
   GMAIL_ADDRESS=you@gmail.com
   GMAIL_APP_PASSWORD=abcdabcdabcdabcd
   ```
   Leave out the spaces. You can leave `ANTHROPIC_API_KEY` empty. It's only for using
   Claude instead of the free local AI.
4. In Gmail settings → **Forwarding and POP/IMAP**, make sure **IMAP is on**.

### Step 6: Turn on LinkedIn and Indeed job alerts

On LinkedIn, search for a job you want (for example "Data Analyst"), switch on
**Set alert**, and choose to get it **by email, daily**. Do this for each kind of job you
want. Hunter of Jobs reads these emails.

On Indeed, search for the same jobs, then click **Get new jobs for this search by email**
(or **Job alerts** in your profile). Use the same Gmail address. To turn Indeed off, set
`sources.indeed_alerts.enabled: false` in `config.yaml`.

### Step 7: Add your resume

```
jobagent init-resume ~/Documents/resume.pdf
```

Use the real path to your resume PDF. Then **open `data/base_resume.json` and check it.**
Every custom resume is built from this file, so fix any mistakes now: names, dates,
numbers, spelling.

### Step 8: Tell it what you're looking for

Open `config.yaml` (or press **7** in the menu, then **8**) and change:

- **`name`:** your name, used to sign emails.
- **`target_titles`:** the job titles you want.
- **`locations`:** the cities you'd work in. Add "Remote" if you'd work remotely.
- **`exclude_title_words`:** words that mean "not for me", like "Senior" or "Intern".
- **`greenhouse` / `lever`:** companies to check directly. The name comes from their careers
  page, for example `job-boards.greenhouse.io/stripe` → `stripe`.
- **`fetch_pages`:** set this to `true` to read job descriptions from LinkedIn's public
  pages. LinkedIn's rules don't allow this kind of automatic reading, so it's your choice.
  Without it, many LinkedIn jobs end up as "Need the job description" and you paste
  the descriptions yourself.

### Step 9: Test it

```
jobagent check-email
jobagent run --dry-run
```

The first command checks that Gmail works. The second does a full run without sending
anything. Then open `jobagent`, press **3**, and look at what it made.

### Step 10: Turn on the 9:00 automatic run (optional)

Paste all of this into the terminal at once. It works in both fish and bash.

```
mkdir -p ~/.config/systemd/user

printf '%s' "[Unit]
Description=Hunter of Jobs

[Service]
Type=oneshot
WorkingDirectory=$PWD
ExecStart=$PWD/jobagent run --send
TimeoutStartSec=3h
Nice=10
" > ~/.config/systemd/user/job-agent.service

printf '%s' '[Unit]
Description=Run Hunter of Jobs every morning

[Timer]
OnCalendar=*-*-* 09:00
Persistent=true
RandomizedDelaySec=10min

[Install]
WantedBy=timers.target
' > ~/.config/systemd/user/job-agent.timer

systemctl --user daemon-reload
systemctl --user enable --now job-agent.timer
```

Run it from inside the `hunter-of-jobs` folder, because it uses that folder's location. The
`--send` part means it **sends emails without asking you**. If you'd rather check
everything first, change `run --send` to `run`, and send with **4** in the menu yourself.

To make it also run while you're logged out, type `loginctl enable-linger`.

## What happens on its own

Every morning at **9:00** the laptop runs Hunter of Jobs by itself, if it's switched on. If it
was off at 9:00, the run happens the next time it's on. It does steps 1 to 6 above for up
to 3 jobs, then stops. A run takes about 5 to 15 minutes.

You don't need to start anything.

## What you do

Once a day, open a terminal and type:

```
jobagent
```

A menu opens. At the top, a box shows what's waiting for you. The line starting with **→**
tells you what to do next. Usually that's **a** (Apply now):

1. Press **a**. It goes through your tailored jobs one by one, best match first.
2. On Greenhouse or Lever it opens the real application form in a browser and fills in your
   name, email, phone, location, links and resume. It lists anything it couldn't answer and
   tells you if a captcha appears. Check the answers, answer the leftover questions, solve
   the captcha, and click **Submit** yourself.
3. On other sites (most LinkedIn jobs) it opens the job page and shows your custom resume in
   the file manager, ready to drag into the upload box. The cover-letter text is copied to
   your clipboard.
4. Back in the terminal, press **y** if you applied, **s** to skip the job for good, **n** to
   decide later, or **q** to stop.

To leave the menu, press **q**. To stop anything that's running, press **Ctrl+C**. It goes
back to the menu, and finished work is never lost.

## The menu

Type the number or letter, then press **Enter**.

| Key | What it does |
|---|---|
| **1** | Find new jobs and make custom resumes now (doesn't send) |
| **2** | Make custom resumes for jobs already found, without searching again |
| **3** | Review: open resumes and job links, mark jobs applied or skipped, paste a missing job description |
| **4** | Send the emails that are ready (it asks you first) |
| **5** | Add a job yourself: paste any job description from anywhere |
| **6** | Check that Gmail works (only reads, sends nothing) |
| **7** | Settings: how many jobs per run, lowest score to apply for, emails per day, and so on |
| **8** | Open the folder with your custom resumes |
| **9** | Find, make resumes **and send** in one go (asks once before starting) |
| **a** | Apply now: fills the Greenhouse/Lever form in your browser (you click Submit), or opens other sites with your resume ready |
| **m** | Choose which AI model to use |
| **q** | Quit |

## What the job labels mean

| Label | Meaning |
|---|---|
| Ready to email | Resume and email are done, and the job has an email address. It will be sent. |
| Apply yourself | Resume is done, but you apply on the website (usually LinkedIn). |
| Need the job description | It couldn't read the full description yet. It tries again tomorrow, or you can paste it with **3**. |
| Waiting to be scored | Found, not checked yet. |
| Poor fit | Scored below 70. Under **3** you can still choose "tailor anyway". |
| Filtered | The title or location didn't match your list. |
| Sent / You applied | Done. |
| Errors | Something went wrong. Under **3** you can retry. |

## Where things are

- **Your custom resumes:** the `output` folder, one folder per day (or press **8** in the menu)
- **Your settings:** `config.yaml` (or press **7** in the menu)
- **Your real resume:** `data/base_resume.json`. Every custom resume is built from this,
  so keep it correct.
- **Gmail login:** the `.env` file. Don't share this file.

## Handy commands

Type these in a terminal.

| Command | What it does |
|---|---|
| `jobagent` | Open the menu |
| `jobagent run --dry-run` | Do a full run but send nothing |
| `jobagent apply --dry-run` | Show what the form-filler would type, without opening a browser |
| `jobagent list` | List all jobs and their labels |
| `journalctl --user -u job-agent -n 100` | See what this morning's automatic run did |
| `systemctl --user start job-agent` | Do the automatic run right now |
| `systemctl --user disable --now job-agent.timer` | Turn the 9:00 automatic run off |
| `systemctl --user enable --now job-agent.timer` | Turn it back on |

## If something goes wrong

- **It's very slow.** The AI model (ornith) needs about 21 GB of memory. Games like Dota,
  or lots of browser tabs, make it up to 10 times slower. Close them, or let the 9:00
  run handle it.
- **"LinkedIn stopped answering" (HTTP 429).** LinkedIn limits how many job pages it shows
  in a row. This is normal. The rest are fetched on the next runs, or you can paste them
  yourself with **3**.
- **"Can't reach Ollama".** The AI program isn't running. Start it with
  `sudo systemctl start ollama`.
- **Gmail errors.** Press **6** to test it. If login fails, make a new Google app password
  and put it in `.env`.
- **Commands from a guide give "fish: Expected a string".** Your terminal uses fish, and
  some commands are written for bash. Type `bash` first, then paste the commands.

## What it will never do

- Log in to your LinkedIn account, or use Easy Apply.
- Click Submit on an application for you. It fills the form and you make the final click.
- Make up experience, jobs, dates, skills or numbers.
- Email the same company inbox twice.
- Send more than 10 emails a day (you can change this with **7**).

## One thing to keep an eye on

The checker that removes made-up claims is good, but not perfect. Sometimes a sentence
makes your experience sound a little bigger than it is. Read the first few emails it sends
(in your Gmail **Sent** folder) and the resumes before you apply. If something is off, fix
it in the PDF, or tell whoever maintains the tool so the checker can be tightened.
