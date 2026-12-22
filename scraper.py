import argparse
import hashlib
import math
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from time import sleep

from programs import collect_programs

import requests
from bs4 import BeautifulSoup


SOURCE_URL = (
    "https://raw.githubusercontent.com/"
    "SimplifyJobs/Summer2027-Internships/dev/README.md"
)

SEEN_FILE = Path("opportunities.json")
MAX_ALERTS = 5


# Strong evidence that the opportunity targets underclassmen.
STRONG_EARLY_TALENT = [
    "freshman",
    "freshmen",
    "first year",
    "first-year",
    "sophomore",
    "sophomores",
    "second year",
    "second-year",
    "underclassman",
    "underclassmen",
]

# Programs that MAY be designed for early talent.
POSSIBLE_EARLY_TALENT = [
    "early talent",
    "early identification",
    "early insights",
    "early insight",
    "discovery program",
    "explore program",
    "student program",
    "university program",
    "emerging talent",
]


ROLE_CATEGORIES = {
    "Software Engineering": [
        "software engineer",
        "software engineering",
        "software developer",
        "swe",
        "full stack",
        "fullstack",
        "backend",
        "frontend",
        "web developer",
        "mobile engineer",
    ],

    "AI / Machine Learning": [
        "machine learning",
        "ml engineer",
        "artificial intelligence",
        "ai engineer",
        "computer vision",
        "deep learning",
    ],

    "Data": [
        "data engineer",
        "data scientist",
        "data science",
        "analytics engineer",
    ],

    "Cybersecurity": [
        "security engineer",
        "cybersecurity",
        "cyber security",
        "information security",
        "security analyst",
    ],

    "Cloud / Infrastructure": [
        "cloud engineer",
        "platform engineer",
        "devops",
        "site reliability",
        "infrastructure engineer",
    ],

    "Systems / Firmware": [
        "firmware",
        "embedded",
        "systems software",
        "kernel",
        "operating systems",
    ],

    "Quant / Trading": [
        "quantitative",
        "quant developer",
        "quant trader",
        "trading",
    ],
}


def get_readme():
    response = requests.get(SOURCE_URL, timeout=30)
    response.raise_for_status()
    return response.text


def parse_jobs(readme):
    jobs = []

    soup = BeautifulSoup(readme, "html.parser")

    previous_company = None

    for row in soup.find_all("tr"):
        columns = row.find_all("td")

        if len(columns) < 4:
            continue

        company = columns[0].get_text(" ", strip=True)
        role = columns[1].get_text(" ", strip=True)
        location = columns[2].get_text(", ", strip=True)

        # Simplify uses ↳ when multiple roles belong to the same company.
        if company == "↳":
            company = previous_company
        else:
            previous_company = company

        links = columns[3].find_all("a", href=True)

        if not links:
            continue

        link = links[0]["href"]

        jobs.append({
            "company": company or "Unknown Company",
            "role": role,
            "location": location,
            "link": link,
        })

    return jobs


def get_category(job):
    role = job["role"].lower()

    for category, keywords in ROLE_CATEGORIES.items():
        if any(keyword in role for keyword in keywords):
            return category

    return "General Early Talent"


NAMED_PROGRAMS = (
    "expedition ey", "explore microsoft", "microsoft explore", "discovery internship",
    "possibilities series", "emerging leaders series", "early insights",
    "futurefocus", "student immersion program",
)


def classify_early_talent(job):
    if "program_key" in job:
        return "official", "Employer program watchlist"
    text = f"{job['company']} {job['role']}".lower()

    for name in NAMED_PROGRAMS:
        if re.search(rf"\b{re.escape(name)}\b", text):
            return "possible", name
    for keyword in STRONG_EARLY_TALENT:
        if keyword in text:
            return "strong", keyword

    for keyword in POSSIBLE_EARLY_TALENT:
        if keyword in text:
            return "possible", keyword

    return None, None


def job_id(job):
    # Remove tracking parameters before hashing.
    clean_link = job.get("program_key") or job["link"].split("?")[0].rstrip("/")

    return hashlib.sha256(
        clean_link.encode("utf-8")
    ).hexdigest()


def load_state():
    if not SEEN_FILE.exists():
        return set(), {}
    with SEEN_FILE.open() as file:
        values = json.load(file)
    if isinstance(values, list):
        values = {"sent": values, "pending": {}}
    sent, pending = values["sent"], values["pending"]
    if not isinstance(sent, list) or not all(isinstance(v, str) for v in sent) or not isinstance(pending, dict):
        raise ValueError("Invalid delivery state in opportunities.json")
    return set(sent), {key: item for key, item in pending.items() if key not in sent}


def load_seen():
    return load_state()[0]


def save_state(seen, pending):
    temporary = SEEN_FILE.with_suffix(".tmp")
    with temporary.open("w") as file:
        # Pending insertion order is delivery order across runs.
        json.dump({"sent": sorted(seen), "pending": pending}, file, indent=2)
        file.write("\n")
    temporary.replace(SEEN_FILE)


def send_discord(job, confidence, matched_keyword):
    webhook = os.getenv("DISCORD_WEBHOOK_URL")
    if not webhook:
        raise RuntimeError("DISCORD_WEBHOOK_URL is not set.")

    category = get_category(job)

    if confidence == "strong":
        confidence_text = "Freshman / Sophomore Targeted"
    elif confidence == "official":
        confidence_text = "Employer program listing"
    else:
        confidence_text = "Possible Early Talent"

    payload = {
        "allowed_mentions": {"parse": []},
        "embeds": [
            {
                "title": "New Early Talent Opportunity",
                "description": (
                    f"**{confidence_text}**\n"
                    f"{category}\n\n"
                    f"**{job['role']}**"
                ),
                "url": job["link"],
                "fields": [
                    {
                        "name": "Company",
                        "value": job["company"],
                        "inline": True,
                    },
                    {
                        "name": "Location",
                        "value": job["location"] or "See listing",
                        "inline": True,
                    },
                    {
                        "name": "Detected From",
                        "value": matched_keyword,
                        "inline": True,
                    },
                    {
                        "name": "Application",
                        "value": f"[Apply Here]({job['link']})",
                        "inline": False,
                    },
                ],
                "footer": {
                    "text": (
                        "Always verify class-year eligibility "
                        "in the application."
                    )
                },
            }
        ]
    }

    for attempt in range(3):
        try:
            response = requests.post(
                webhook, json=payload, params={"wait": "true"},
                timeout=30, allow_redirects=False,
            )
        except requests.RequestException:
            raise RuntimeError("Discord delivery could not be confirmed.") from None
        if response.status_code == 200:
            try:
                receipt = response.json()
            except ValueError:
                raise RuntimeError("Discord returned no valid message receipt.") from None
            if isinstance(receipt, dict) and receipt.get("id"):
                return
            raise RuntimeError("Discord returned no message ID.")
        if response.status_code != 429 or attempt == 2:
            raise RuntimeError(f"Discord returned HTTP {response.status_code}.")
        try:
            delay = float(response.headers["Retry-After"])
        except (KeyError, ValueError, TypeError):
            raise RuntimeError("Discord supplied no usable retry delay.") from None
        if not math.isfinite(delay) or not 0 <= delay <= 30:
            raise RuntimeError("Discord asked to retry in a later run.")
        sleep(max(0.25, delay))


def normalized_title(job):
    return re.sub(r"[^a-z0-9]+", " ", f"{job['company']} {job['role']}".lower()).strip()


def matches_for(jobs, programs):
    matches = {}
    for job in programs:
        confidence, keyword = classify_early_talent(job)
        matches[job_id(job)] = (job, confidence, keyword)
    for job in jobs:
        confidence, keyword = classify_early_talent(job)
        if confidence and not any(
            normalized_title(program).rstrip(" 0123456789") in normalized_title(job)
            for program in programs
        ):
            matches.setdefault(job_id(job), (job, confidence, keyword))
    return matches


def main(dry_run=False):
    print("Checking early-talent listings and employer program pages...")
    current = datetime.now(timezone.utc)
    year = current.year + (current.month >= 9)
    programs = collect_programs(year)
    try:
        jobs = parse_jobs(get_readme())
        if len(jobs) < 50:
            print(f"WARNING: Only parsed {len(jobs)} Simplify listings; skipping that source.")
            jobs = []
    except requests.RequestException:
        print("WARNING: Could not read SimplifyJobs; continuing with employer pages.")
        jobs = []
    matches = matches_for(jobs, programs)
    seen, pending = load_state()
    for key, item in matches.items():
        if key not in seen:
            pending[key] = item
    print(f"Parsed {len(jobs)} Simplify listings; verified {len(programs)} employer programs; {len(pending)} pending.")
    if dry_run:
        for _, (job, confidence, _) in list(pending.items())[:MAX_ALERTS]:
            print(f"Preview [{confidence}]: {job['company']} | {job['role']} | {job['link']}")
        print("Dry run: no Discord messages or changes.")
        return
    if not pending:
        return
    save_state(seen, pending)
    for key, (job, confidence, keyword) in list(pending.items())[:MAX_ALERTS]:
        send_discord(job, confidence, keyword)
        seen.add(key)
        del pending[key]
        save_state(seen, pending)
        print(f"Sent: {job['company']} | {job['role']}")
    print(f"{len(pending)} remain pending.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    main(parser.parse_args().dry_run)
