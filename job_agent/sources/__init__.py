from ..config import Config
from ..models import Job
from . import ats, indeed_alerts, linkedin_alerts
from .. import ui


def fetch_all(cfg: Config, log=None) -> list[Job]:
    log = log or ui.step
    jobs: list[Job] = []
    for board in cfg.get("sources.greenhouse", []) or []:
        try:
            found = ats.greenhouse_jobs(board)
            log(f"  greenhouse/{board}: {len(found)} postings")
            jobs += found
        except Exception as e:  # one bad board shouldn't stop the run
            log(f"  greenhouse/{board}: FAILED ({e})")
    for site in cfg.get("sources.lever", []) or []:
        try:
            found = ats.lever_jobs(site)
            log(f"  lever/{site}: {len(found)} postings")
            jobs += found
        except Exception as e:
            log(f"  lever/{site}: FAILED ({e})")
    if cfg.get("sources.linkedin_alerts.enabled", False):
        try:
            found = linkedin_alerts.fetch(cfg, log=log)
            log(f"  linkedin alerts: {len(found)} jobs")
            jobs += found
        except Exception as e:
            log(f"  linkedin alerts: FAILED ({e})")
    if cfg.get("sources.indeed_alerts.enabled", False):
        try:
            found = indeed_alerts.fetch(cfg, log=log)
            log(f"  indeed alerts: {len(found)} jobs")
            jobs += found
        except Exception as e:
            log(f"  indeed alerts: FAILED ({e})")
    return jobs
