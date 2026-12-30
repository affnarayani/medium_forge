import os
import re
import sys
import time
import subprocess
from pathlib import Path
from datetime import datetime, timezone, timedelta

import yaml

PROJECT_ROOT = Path(__file__).resolve().parent
WORKFLOWS_DIR = PROJECT_ROOT / ".github" / "workflowsx"
VENV_PYTHON = PROJECT_ROOT / ".venv" / "Scripts" / "python.exe"

# IST = UTC+5:30 (no DST). Fixed offset avoids tzdata dependency on Windows.
IST = timezone(timedelta(hours=5, minutes=30))

GREEN = "\033[92m"
RED = "\033[91m"
RESET = "\033[0m"

SKIP_KEYWORDS = ("retry", "clear")


def log(msg, color=None):
    if color:
        print(f"{color}{msg}{RESET}")
    else:
        print(msg)


def name_to_script(name):
    cleaned = re.sub(r'^\d+[A-Z]?\.\s*', '', name.strip())
    return cleaned.lower().replace(' ', '_') + '.py'


def cron_field_matches(field, value, min_val, max_val):
    for part in field.split(','):
        part = part.strip()
        if not part:
            continue
        if '/' in part:
            range_part, step_str = part.split('/', 1)
            step = int(step_str)
            if range_part == '*':
                start, end = min_val, max_val
            elif '-' in range_part:
                s, e = range_part.split('-', 1)
                start, end = int(s), int(e)
            else:
                start = end = int(range_part)
            if start <= value <= end and (value - start) % step == 0:
                return True
        elif '-' in part:
            s, e = part.split('-', 1)
            if int(s) <= value <= int(e):
                return True
        elif part == '*':
            return True
        else:
            if int(part) == value:
                return True
    return False


def cron_matches(cron_expr, dt):
    parts = cron_expr.strip().split()
    if len(parts) != 5:
        return False
    minute, hour, dom, month, dow = parts
    now_minute = dt.minute
    now_hour = dt.hour
    now_dom = dt.day
    now_month = dt.month
    # cron dow: 0/7=Sun, 1=Mon ... 6=Sat ; python weekday: 0=Mon ... 6=Sun
    now_dow = (dt.weekday() + 1) % 7
    return (
        cron_field_matches(minute, now_minute, 0, 59)
        and cron_field_matches(hour, now_hour, 0, 23)
        and cron_field_matches(dom, now_dom, 1, 31)
        and cron_field_matches(month, now_month, 1, 12)
        and cron_field_matches(dow, now_dow, 0, 7)
    )


def load_jobs():
    jobs = []
    if not WORKFLOWS_DIR.exists():
        return jobs
    yml_files = sorted(WORKFLOWS_DIR.glob("*.yml")) + sorted(WORKFLOWS_DIR.glob("*.yaml"))
    for yml_file in yml_files:
        try:
            with open(yml_file, 'r', encoding='utf-8') as f:
                data = yaml.safe_load(f) or {}
        except Exception as e:
            log(f"[WARN] Could not parse {yml_file.name}: {e}", RED)
            continue
        name = data.get('name', yml_file.stem)
        lower_name = name.lower()
        if any(k in lower_name for k in SKIP_KEYWORDS):
            continue
        schedule = data.get('on')
        if schedule is None:
            schedule = data.get(True)
        if not isinstance(schedule, dict):
            schedule = {}
        cron_expr = None
        if isinstance(schedule, dict):
            sched_list = schedule.get('schedule')
            if isinstance(sched_list, list) and sched_list:
                cron_expr = sched_list[0].get('cron')
        script = name_to_script(name)
        jobs.append({
            'name': name,
            'file': yml_file.name,
            'cron': cron_expr,
            'script': script,
        })
    jobs.sort(key=lambda j: j['name'])
    return jobs


def run_script(script_name):
    script_path = PROJECT_ROOT / script_name
    if not script_path.exists():
        log(f"[ERROR] Script not found: {script_name}", RED)
        return False
    log(f"[RUN] {script_name}")
    try:
        result = subprocess.run(
            [str(VENV_PYTHON), script_name],
            cwd=str(PROJECT_ROOT),
            capture_output=True,
            text=True,
        )
        if result.stdout:
            print(result.stdout, end='')
        if result.stderr:
            print(result.stderr, end='')
        if result.returncode == 0:
            log(f"[SUCCESS] {script_name}", GREEN)
            return True
        else:
            log(f"[FAILURE] {script_name} (exit code {result.returncode})", RED)
            return False
    except Exception as e:
        log(f"[ERROR] Failed to run {script_name}: {e}", RED)
        return False


def run_chain(triggered_job, jobs):
    try:
        idx = jobs.index(triggered_job)
    except ValueError:
        return
    for job in jobs[idx:]:
        log(f"[STEP] Running {job['name']} -> {job['script']}")
        success = run_script(job['script'])
        if not success:
            log(f"[CHAIN STOPPED] {job['name']} failed. Chain halted.", RED)
            return
        log(f"[CHAIN CONTINUE] {job['name']} succeeded.", GREEN)


def main():
    log("Pipeline started. Monitoring .github/workflowsx every 60 seconds (IST). Press Ctrl+C to stop.")
    last_run = {}
    while True:
        try:
            now_ist = datetime.now(IST)
            minute_key = now_ist.strftime("%Y-%m-%d %H:%M")
            jobs = load_jobs()
            for job in jobs:
                if not job['cron']:
                    continue
                if cron_matches(job['cron'], now_ist):
                    if last_run.get(job['name']) == minute_key:
                        continue
                    log(f"[MATCH] Cron matched for {job['name']} ({job['cron']}) at {now_ist}")
                    run_chain(job, jobs)
                    last_run[job['name']] = minute_key
            time.sleep(60)
        except KeyboardInterrupt:
            log("Pipeline stopped by user.")
            break
        except Exception as e:
            log(f"[ERROR] Loop error: {e}", RED)


if __name__ == "__main__":
    main()
